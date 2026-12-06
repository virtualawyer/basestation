#!/usr/bin/env python3
"""BaseStation Console: a tablet-first control panel for the Pi, no CLI needed.

One file, Python standard library only, runs as root under systemd. Serves
the static UI from ./web and a JSON API under /api/. Everything that touches
the system goes through run(): tests swap it for a fake.

Security model: one shared password (hashed in the config file), a session
cookie (HttpOnly, SameSite=Strict), and every state-changing request must
carry the X-Console header, which a cross-site form cannot add. Arguments
to system commands are validated and passed as argv, never through a shell.
"""
import hashlib
import hmac
import http.cookies
import http.server
import json
import math
import os
import re
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

CONFIG_PATH = os.environ.get("CONSOLE_CONFIG", "/etc/basestation/console.json")
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
VERSION = "0.12.0"

DEFAULTS = {
    "host": "0.0.0.0",
    "port": 8766,
    "password_sha256": "",      # hex sha256 of salt + password
    "salt": "",
    "session_hours": 24,
    "mesher_url": "http://127.0.0.1:8777",
    "mesher_env": "/etc/mesher/mesher.env",
    "mesher_identity": "/var/lib/mesher/identity",   # Reticulum identity behind the LXMF address
    "rnode_device": "/dev/rnode0",
    "rnsd_unit": "rnsd.service",
    "rnc": ["/opt/mesher/venv/bin/python", "/opt/basestation/host/rnodeconf_basestation.py"],
    "media_root": "/srv/media",
    "local_root": "/srv/local",        # SD-card lifeboat: maps, essential books, emergency manuals
    "node_json": "/opt/meshpi/state/maps/viewer/node.json",   # the node's own position, read by the map
    "position_every": 10,
    "peers_json": "/opt/meshpi/state/maps/viewer/peers.json",   # peers with a position, read by the map's Peers layer
    "peers_every": 30,
    "peers_max_age_hours": 168,                                    # positions older than a week stay off the map
    "beacon_names": {"0001": "Node001", "0002": "Node002"},        # BaseStation beacon node id -> name on the map
    "meshpi_src": "/opt/meshpi-src",
    "units": ["rnsd", "mesher", "basestation-receiver", "gpsd", "chrony", "docker",
              "homelab-dashboard", "smbd", "avahi-daemon", "cockpit.socket", "NetworkManager", "bluetooth",
              "cloudflared", "basestation-uplink.timer", "basestation-backup.timer"],
    "containers": ["kiwix", "kavita", "caddy", "mesh-api"],
    "links": [
        {"key": "map", "label": "Map", "icon": "map", "url": "/maps/"},
        {"key": "manuals", "label": "Manuals", "icon": "wiki", "url": "/manuals/"},
        {"key": "mesh", "label": "Mesh", "icon": "mesh", "url": ":8777/"},
        {"key": "wiki", "label": "Wiki", "icon": "wiki", "url": ":8080/"},
        {"key": "books", "label": "Books", "icon": "books", "url": ":5000/"},
        {"key": "launcher", "label": "Launcher", "icon": "grid", "url": ":8765/"},
        {"key": "cockpit", "label": "Cockpit", "icon": "terminal", "url": "https://{host}:9090/"},
    ],
    # Every door into this node, for the Network page: probed on localhost, shown with the LAN address.
    "endpoints": [
        {"key": "console", "label": "Command Center", "port": 80, "url": "http://{host}/"},
        {"key": "map", "label": "Map", "port": 80, "url": "http://{host}/maps/"},
        {"key": "manuals", "label": "Manuals", "port": 80, "url": "http://{host}/manuals/"},
        {"key": "mesh", "label": "Mesher dashboard", "port": 8777, "url": "http://{host}:8777/"},
        {"key": "wiki", "label": "Wiki (Kiwix)", "port": 8080, "url": "http://{host}:8080/"},
        {"key": "books", "label": "Books (Kavita)", "port": 5000, "url": "http://{host}:5000/"},
        {"key": "launcher", "label": "Launcher", "port": 8765, "url": "http://{host}:8765/"},
        {"key": "cockpit", "label": "Cockpit", "port": 9090, "url": "https://{host}:9090/"},
        {"key": "files", "label": "Files (SMB)", "port": 445, "url": "smb://{host}/Media"},
        {"key": "ssh", "label": "SSH", "port": 22, "url": ""},
        {"key": "rns", "label": "Reticulum TCP entry", "port": 4242, "url": "tcp://{host}:4242"},
    ],
    "rns_tcp_port": 4242,
    "tracks_root": "/srv/media/Tracks",        # recorded tracks (.kml + .json); in the SMB share so they can be copied off
    "pins_file": "/var/lib/basestation/pins.json",   # saved map pins; /var/lib/basestation is in the weekly backup
    "track_min_m": 10,                         # a new track point after moving this far...
    "track_keep_s": 300,                       # ...or after this long standing still
    "route_name": "BaseStation",               # destination name in the route links
    "uplink_state": "/srv/local/uplink/state.json",  # written by basestation-uplink (internet-window job)
    "weather_root": "/srv/local/weather",      # runs written by basestation-weather; served read-only at /weather/
    "weather_unit": "basestation-weather.service",
    "weather_slots": ["05:30", "11:30", "17:30"],
}

CONFIG = dict(DEFAULTS)
CONFIG_FILE = CONFIG_PATH    # where a password change is written (tests point it elsewhere)
SESSIONS = {}          # token -> expiry
SESSIONS_LOCK = threading.Lock()
JOBS = {}              # id -> {"lines": [...], "done": bool, "ok": bool, "result": {...}}
JOBS_LOCK = threading.Lock()

SSID_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,32}$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
UNIT_RE = re.compile(r"^[a-zA-Z0-9@._-]{1,64}$")
DEV_RE = re.compile(r"^/dev/(sd[a-z][0-9]?|nvme[0-9]n[0-9]p[0-9]|mmcblk[0-9]p[0-9])$")
# What the console will put in a QR: an LXMF address (lxma://<hash> for Sideband, bare hash
# for Ratspeak and the rest) or one of this node's own http/smb links (tile codes for phones).
QR_RE = re.compile(r"^(((lxma|lxmf)://)?[0-9a-f]{32}|RSCP1:[A-Za-z0-9_\-]{0,56}:[0-9a-f]{32}:[0-9a-f]{32}:[A-Za-z0-9_\-]{86}|(https?|smb|tcp)://[A-Za-z0-9.\-]+(:[0-9]{2,5})?(/[A-Za-z0-9._~/#%\-]*)?)$")
RATSPEAK_CACHE = {}
QR_CACHE = {}


# ---------------------------------------------------------------- plumbing --

def load_config(path=CONFIG_PATH):
    cfg = dict(DEFAULTS)
    try:
        with open(path) as fh:
            cfg.update(json.load(fh))
    except FileNotFoundError:
        pass
    return cfg


def run(cmd, timeout=20, stdin=None):
    """Run argv, return (rc, stdout, stderr). Never raises for a bad exit."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=stdin)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"


def read_text(path, default=""):
    try:
        with open(path) as fh:
            return fh.read()
    except OSError:
        return default


def hash_password(salt, password):
    return hashlib.sha256((salt + password).encode()).hexdigest()


def check_password(password):
    want = CONFIG.get("password_sha256") or ""
    if not want:
        return False
    return hmac.compare_digest(hash_password(CONFIG.get("salt", ""), password), want)


def change_password(current, new):
    """Replace the shared password: the current one must match, the new one is 8+ characters.
    Every session is dropped afterwards, so each device signs in again."""
    if not check_password(current or ""):
        return 403, {"error": "current password is wrong"}
    new = new or ""
    if len(new) < 8:
        return 400, {"error": "new password must be at least 8 characters"}
    if new == current:
        return 400, {"error": "that is the current password"}
    set_password(CONFIG_FILE, new)
    fresh = load_config(CONFIG_FILE)
    CONFIG["salt"], CONFIG["password_sha256"] = fresh["salt"], fresh["password_sha256"]
    with SESSIONS_LOCK:
        SESSIONS.clear()
    return 200, {"ok": True, "signed_out": True}


def new_session():
    token = secrets.token_urlsafe(32)
    with SESSIONS_LOCK:
        SESSIONS[token] = time.time() + float(CONFIG.get("session_hours", 24)) * 3600
    return token


def valid_session(token):
    if not token:
        return False
    now = time.time()
    with SESSIONS_LOCK:
        for t, exp in list(SESSIONS.items()):
            if exp < now:
                del SESSIONS[t]
        return token in SESSIONS


def job_start(fn, *args):
    jid = secrets.token_hex(6)
    with JOBS_LOCK:
        JOBS[jid] = {"lines": [], "done": False, "ok": False, "result": None, "started": time.time(), "input": None, "waiting": ""}

    def emit(line):
        with JOBS_LOCK:
            JOBS[jid]["lines"].append(str(line))

    def worker():
        try:
            result = fn(emit, jid, *args) if getattr(fn, "wants_job_id", False) else fn(emit, *args)
            with JOBS_LOCK:
                JOBS[jid].update(done=True, ok=True, result=result)
        except Exception as e:  # noqa: BLE001 - the job log is the error channel
            emit(f"error: {e}")
            with JOBS_LOCK:
                JOBS[jid].update(done=True, ok=False)

    threading.Thread(target=worker, daemon=True).start()
    return jid


def job_get(jid):
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if not j:
            return None
        # drop old finished jobs
        for k, v in list(JOBS.items()):
            if v["done"] and time.time() - v["started"] > 3600:
                del JOBS[k]
        return dict(j, id=jid)


# ----------------------------------------------------------------- readers --

def unit_active(unit):
    rc, out, _ = run(["systemctl", "is-active", unit], timeout=5)
    return out.strip() or "unknown"


def host_info():
    rc, out, _ = run(["uptime", "-p"], timeout=5)
    temp = None
    t = read_text("/sys/class/thermal/thermal_zone0/temp").strip()
    if t.isdigit():
        temp = round(int(t) / 1000, 1)
    mem = {}
    for line in read_text("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        if k in ("MemTotal", "MemAvailable"):
            mem[k] = int(v.split()[0]) // 1024
    rc, df, _ = run(["df", "-BM", "--output=size,avail,pcent", "/"], timeout=5)
    disk = {}
    lines = df.strip().splitlines()
    if len(lines) >= 2:
        parts = lines[1].split()
        disk = {"size_mb": int(parts[0].rstrip("M")), "avail_mb": int(parts[1].rstrip("M")), "used_pct": int(parts[2].rstrip("%"))}
    rc, hn, _ = run(["hostname"], timeout=5)
    rc, tz, _ = run(["timedatectl", "show", "-p", "Timezone", "-p", "NTPSynchronized", "--value"], timeout=5)
    tzl = tz.split()
    return {
        "hostname": hn.strip(),
        "uptime": out.strip().replace("up ", ""),
        "temp_c": temp,
        "mem_total_mb": mem.get("MemTotal"),
        "mem_avail_mb": mem.get("MemAvailable"),
        "disk": disk,
        "timezone": tzl[0] if tzl else "",
        "time_synced": (tzl[1] == "yes") if len(tzl) > 1 else None,
        "time": time.strftime("%Y-%m-%d %H:%M"),
        "console_version": VERSION,
    }


def net_info():
    rc, out, _ = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"], timeout=10)
    devices = []
    for line in out.splitlines():
        f = line.split(":")
        if len(f) < 4 or f[1] not in ("ethernet", "wifi"):
            continue
        dev = {"device": f[0], "type": f[1], "state": f[2], "connection": f[3], "ip": ""}
        rc2, ip, _ = run(["ip", "-4", "-o", "addr", "show", "dev", f[0]], timeout=5)
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", ip)
        if m:
            dev["ip"] = m.group(1)
        devices.append(dev)
    rc, wifi, _ = run(["nmcli", "-t", "-f", "WIFI", "g"], timeout=5)
    return {"devices": devices, "wifi_enabled": wifi.strip() == "enabled"}


def port_open(port, host="127.0.0.1"):
    """Is something listening? A local connect, half a second at most."""
    try:
        with socket.create_connection((host, int(port)), timeout=0.5):
            return True
    except OSError:
        return False


def net_link():
    """The uplink: the device carrying the default route, its gateway, and whether the gateway answers."""
    net = net_info()
    rc, out, _ = run(["ip", "-4", "route", "show", "default"], timeout=5)
    m = re.search(r"default via (\d+\.\d+\.\d+\.\d+) dev (\S+)", out)
    gw, dev = (m.group(1), m.group(2)) if m else ("", "")
    link = next((d for d in net["devices"] if d["device"] == dev), None) or \
        next((d for d in net["devices"] if d["state"] == "connected"), None) or {}
    info = {"device": link.get("device", ""), "type": link.get("type", ""), "connection": link.get("connection", ""),
            "ip": link.get("ip", ""), "connected": link.get("state") == "connected", "gateway": gw, "gateway_ok": None,
            "ssid": "", "signal": None, "band": "", "wifi_enabled": net["wifi_enabled"],
            "any_ip": next((d["ip"] for d in net["devices"] if d["ip"]), "")}
    if gw:
        rc, _, _ = run(["ping", "-c", "1", "-W", "1", gw], timeout=5)
        info["gateway_ok"] = rc == 0
    if info["type"] == "wifi":
        for n in wifi_scan(rescan=False).get("networks", []):
            if n.get("in_use"):
                info.update(ssid=n["ssid"], signal=n["signal"], band=n["band"])
                break
    return info


def network_info():
    """The PACE picture: which tiers are up, the mesh entry points and every service door, for the Network page."""
    link = net_link()
    radio = radio_info()
    ifs = radio.get("interfaces") or []
    pick = lambda t: next((i for i in ifs if i.get("type") == t), None)  # noqa: E731
    lora, lan, tcp = pick("RNodeInterface"), pick("AutoInterface"), pick("TCPServerInterface")
    prop = mesher_get("/api/v1/propagation-node/hosted")
    host = link["ip"] or link["any_ip"] or "basestation.local"
    endpoints = [dict(e, url=e["url"].replace("{host}", host), up=port_open(e["port"])) for e in CONFIG["endpoints"]]
    lora_up = bool(lora and lora.get("status") == "up")
    tiers = {
        "P": {"label": "Primary", "via": (link["ssid"] or link["connection"] or "Wi-Fi / ethernet") if link["connected"] else "no uplink",
              "state": "on" if link["connected"] and link["gateway_ok"] else ("warn" if link["connected"] else "off"),
              "detail": ("gateway answers" if link["gateway_ok"] else "gateway silent") if link["connected"] else "not connected"},
        "A": {"label": "Alternate", "via": "HaLow via BaseStation900",
              "state": "on" if lan and lan.get("status") == "up" else "off",
              "detail": f"{(lan or {}).get('peers') or 0} LAN peers, {(tcp or {}).get('clients') or 0} TCP clients" if lan else "LAN discovery off"},
        "C": {"label": "Contingency", "via": "LoRa 915 MHz, 250 kHz, SF9",
              "state": "on" if lora_up else ("warn" if radio["present"] else "off"),
              "detail": (f"noise {lora.get('noise_floor')} dBm, airtime {lora.get('airtime_short')}%" if lora_up
                         else ("RNode present, interface down" if radio["present"] else "no RNode on USB"))},
        "E": {"label": "Emergency", "via": "BaseStation beacon",
              "state": "on" if radio["receiver"] == "active" else "off",
              "detail": f"{len(radio.get('beacons') or [])} beacons logged" if radio["receiver"] == "active" else "beacon logger off"},
    }
    return {"link": link, "tiers": tiers, "lora": lora, "lan": lan, "tcp": tcp, "host": host,
            "propagation": None if "error" in prop else prop,
            "lxmf": (radio.get("mesher_status") or {}).get("lxmf_address") or "",
            "ratspeak_card": radio.get("ratspeak_card") or "",
            "mesh_entry": f"tcp://{host}:{CONFIG['rns_tcp_port']}", "endpoints": endpoints}


def wifi_scan(rescan=True):
    if rescan:
        run(["nmcli", "dev", "wifi", "rescan"], timeout=15)
        time.sleep(4)
    rc, out, err = run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY,FREQ,BSSID", "dev", "wifi", "list"], timeout=15)
    nets = {}
    for line in out.splitlines():
        # BSSID contains escaped colons ("\:"); split on unescaped colons only
        f = re.split(r"(?<!\\):", line)
        if len(f) < 6 or not f[1]:
            continue
        in_use, ssid, signal, sec, freq = f[0] == "*", f[1], int(f[2] or 0), f[3], f[4]
        band = "5 GHz" if freq.startswith("5") else "2.4 GHz"
        cur = nets.get(ssid)
        if cur is None or signal > cur["signal"]:
            nets[ssid] = {"ssid": ssid, "signal": signal, "security": sec or "open", "band": band,
                          "in_use": in_use or (cur["in_use"] if cur else False)}
        elif in_use:
            cur["in_use"] = True
    rc, saved, _ = run(["nmcli", "-t", "-f", "NAME,TYPE", "con", "show"], timeout=5)
    known = {l.split(":")[0] for l in saved.splitlines() if l.endswith(":802-11-wireless")}
    out = sorted(nets.values(), key=lambda n: (-n["in_use"], -n["signal"]))
    for n in out:
        n["saved"] = n["ssid"] in known
    return {"networks": out, "saved": sorted(known), "error": err.strip() if rc else ""}


def wifi_connect(ssid, password):
    if not SSID_RE.match(ssid or ""):
        return {"ok": False, "error": "bad network name"}
    if password and not (8 <= len(password) <= 63):
        return {"ok": False, "error": "Wi-Fi passwords are 8 to 63 characters"}
    run(["nmcli", "con", "delete", ssid], timeout=10)
    cmd = ["nmcli", "con", "add", "type", "wifi", "ifname", "wlan0", "con-name", ssid, "ssid", ssid]
    if password:
        cmd += ["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password]
    rc, out, err = run(cmd, timeout=15)
    if rc:
        return {"ok": False, "error": (err or out).strip()}
    rc, out, err = run(["nmcli", "con", "up", ssid], timeout=45)
    if rc:
        run(["nmcli", "con", "delete", ssid], timeout=10)
        msg = (err or out).strip()
        if "Secrets were required" in msg or "802-11-wireless-security" in msg:
            msg = "wrong password"
        return {"ok": False, "error": msg}
    return {"ok": True, "message": out.strip()}


def wifi_forget(name):
    if not SSID_RE.match(name or ""):
        return {"ok": False, "error": "bad network name"}
    rc, out, err = run(["nmcli", "con", "delete", name], timeout=10)
    return {"ok": rc == 0, "error": err.strip() if rc else ""}


def wifi_radio(on):
    rc, out, err = run(["nmcli", "radio", "wifi", "on" if on else "off"], timeout=10)
    return {"ok": rc == 0, "error": err.strip() if rc else ""}


def bt_info():
    rc, out, _ = run(["bluetoothctl", "show"], timeout=10)
    info = {"powered": "Powered: yes" in out, "pairable": "Pairable: yes" in out, "present": rc == 0 and "Controller" in out}
    rc, devs, _ = run(["bluetoothctl", "devices", "Paired"], timeout=10)
    paired = []
    for line in devs.splitlines():
        parts = line.split(" ", 2)
        if len(parts) >= 3 and parts[0] == "Device":
            mac, name = parts[1], parts[2]
            rc2, di, _ = run(["bluetoothctl", "info", mac], timeout=10)
            paired.append({"mac": mac, "name": name, "connected": "Connected: yes" in di,
                           "trusted": "Trusted: yes" in di, "icon": _bt_icon(di)})
    info["paired"] = paired
    return info


def _bt_icon(info_text):
    m = re.search(r"Icon: (\S+)", info_text)
    icon = m.group(1) if m else ""
    if "keyboard" in icon:
        return "keyboard"
    if "phone" in icon:
        return "phone"
    if "audio" in icon or "headset" in icon:
        return "audio"
    return "device"


def bt_scan(seconds=12):
    run(["bluetoothctl", "power", "on"], timeout=10)
    run(["bluetoothctl", "--timeout", str(int(seconds)), "scan", "on"], timeout=seconds + 10)
    rc, devs, _ = run(["bluetoothctl", "devices"], timeout=10)
    found = []
    for line in devs.splitlines():
        parts = line.split(" ", 2)
        if len(parts) < 3 or parts[0] != "Device":
            continue
        mac, name = parts[1], parts[2]
        if re.fullmatch(r"[0-9A-F]{2}(-[0-9A-F]{2}){5}", name):
            continue            # anonymous address, not something to pair with
        rc2, di, _ = run(["bluetoothctl", "info", mac], timeout=10)
        found.append({"mac": mac, "name": name, "paired": "Paired: yes" in di, "icon": _bt_icon(di)})
    return {"devices": found}


def job_wait_input(jid, prompt, timeout=90):
    """Block a job until the UI posts input for it (POST /api/job/<id>/input)."""
    with JOBS_LOCK:
        JOBS[jid]["waiting"] = prompt
        JOBS[jid]["input"] = None
    deadline = time.time() + timeout
    while time.time() < deadline:
        with JOBS_LOCK:
            val = JOBS[jid]["input"]
        if val is not None:
            with JOBS_LOCK:
                JOBS[jid]["waiting"] = ""
                JOBS[jid]["input"] = None
            return val
        time.sleep(0.3)
    with JOBS_LOCK:
        JOBS[jid]["waiting"] = ""
    return None


def bt_pair_job(emit, jid, mac):
    """Drive bluetoothctl interactively. Two directions of passkey:
    - the Pi DISPLAYS one (keyboards): emitted as PASSKEY nnnnnn for the user to type on the device;
    - the device DISPLAYS one (RNodes, phones with a PIN): bluetoothctl asks us to enter it, so the
      job pauses with NEED_PIN and the console shows a field; the answer comes via /api/job/<id>/input."""
    if not MAC_RE.match(mac):
        raise ValueError("bad address")
    emit(f"pairing with {mac}")
    p = subprocess.Popen(["bluetoothctl"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, bufsize=1)
    out_lines = []
    done = threading.Event()

    def reader():
        for line in p.stdout:
            line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line).strip()
            if line:
                out_lines.append(line)
        done.set()

    threading.Thread(target=reader, daemon=True).start()

    def send(s):
        try:
            p.stdin.write(s + "\n")
            p.stdin.flush()
        except (BrokenPipeError, OSError):
            pass

    send("agent KeyboardDisplay")
    send("default-agent")
    send("pairable on")
    send(f"pair {mac}")
    seen = 0
    result = {"paired": False, "passkey": None, "connected": False}
    deadline = time.time() + 75
    while time.time() < deadline:
        time.sleep(0.3)
        while seen < len(out_lines):
            line = out_lines[seen]
            seen += 1
            m = re.search(r"Passkey: (\d{6})", line) or re.search(r"Confirm passkey (\d{6})", line)
            if m and not result["passkey"]:
                result["passkey"] = m.group(1)
                emit(f"PASSKEY {m.group(1)}")
                if "Confirm" in line:
                    send("yes")
            elif "(yes/no)" in line:
                send("yes")
            elif "Enter passkey" in line or "Enter PIN code" in line:
                emit("NEED_PIN")
                pin = job_wait_input(jid, "pin")
                if pin is None:
                    emit("no PIN entered; giving up")
                    send("quit")
                    p.wait(timeout=5)
                    return result
                send(pin)
                emit("PIN sent")
                deadline = time.time() + 60
            elif "Pairing successful" in line:
                result["paired"] = True
                emit("paired")
            elif "Failed to pair" in line or "AuthenticationFailed" in line or "not available" in line:
                emit(line)
                send("quit")
                p.wait(timeout=5)
                return result
        if result["paired"]:
            break
    if result["paired"]:
        send(f"trust {mac}")
        time.sleep(1)
        rc, di, _ = run(["bluetoothctl", "info", mac], timeout=10)
        name = (re.search(r"Name: (.*)", di) or [None, ""])[1].strip()
        if name.startswith("RNode"):
            # Reticulum connects to a bonded RNode itself, and only finds it while it advertises,
            # which a device held open by bluez never does. Release it.
            send(f"disconnect {mac}")
            time.sleep(2)
            result["released"] = True
            emit("bonded and released: rnsd can now use it (enable the ble:// interface)")
        else:
            send(f"connect {mac}")
            time.sleep(4)
            joined = "\n".join(out_lines[seen:])
            result["connected"] = "Connection successful" in joined or "Connected: yes" in joined
            emit("connected" if result["connected"] else "trusted; connect from the device")
    else:
        emit("pairing timed out")
    send("quit")
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()
    return result


bt_pair_job.wants_job_id = True


def bt_simple(action, mac):
    if not MAC_RE.match(mac or "") or action not in ("connect", "disconnect", "remove", "trust"):
        return {"ok": False, "error": "bad request"}
    rc, out, err = run(["bluetoothctl", action, mac], timeout=30)
    ok = rc == 0 and "Failed" not in out
    return {"ok": ok, "error": "" if ok else (out or err).strip()}


def bt_power(on):
    rc, out, err = run(["bluetoothctl", "power", "on" if on else "off"], timeout=10)
    return {"ok": rc == 0, "error": err.strip() if rc else ""}


def gps_info():
    rc, out, _ = run(["gpspipe", "-w", "-n", "24"], timeout=15)
    tpv, sky = None, None
    for line in out.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("class") == "TPV":
            tpv = d
        elif d.get("class") == "SKY":
            sky = d
    fix = {"mode": (tpv or {}).get("mode", 0), "lat": (tpv or {}).get("lat"), "lon": (tpv or {}).get("lon"),
           "alt": (tpv or {}).get("altMSL", (tpv or {}).get("alt")), "speed": (tpv or {}).get("speed"),
           "time": (tpv or {}).get("time"), "sats_used": (sky or {}).get("uSat"), "sats_seen": (sky or {}).get("nSat"),
           "gpsd": unit_active("gpsd"), "chrony": unit_active("chrony")}
    rc, src, _ = run(["chronyc", "-c", "sources"], timeout=5)
    sources = []
    for line in src.splitlines():
        f = line.split(",")
        if len(f) >= 4:
            sources.append({"mode": f[0], "state": f[1], "name": f[2], "stratum": f[3]})
    fix["time_sources"] = sources
    return fix


LAST_FIX = {}


def seed_last_fix():
    """After a restart, start from the weather job's remembered fix (state.json last_fix) so the map
    keeps showing the node until the GPS fixes again."""
    if LAST_FIX:
        return
    try:
        with open(os.path.join(CONFIG["weather_root"], "state.json")) as fh:
            last = json.load(fh).get("last_fix") or {}
    except (OSError, ValueError, AttributeError):
        return
    if all(isinstance(last.get(k), (int, float)) for k in ("lat", "lon", "at")):
        LAST_FIX.update(lat=last["lat"], lon=last["lon"], alt=None, speed=None, track=None, fix_time=None, fixed_at=int(last["at"]))


def position_once():
    """Write the node's own position for the offline map. Keeps the last fix
    (marked stale) while the receiver has none, so the map always shows the node."""
    seed_last_fix()
    g = gps_info_quick()
    now = int(time.time())
    rc, hn, _ = run(["hostname"], timeout=5)
    doc = {"name": hn.strip() or "node", "updated": now, "fix": g["mode"] >= 2, "mode": g["mode"],
           "sats_used": g.get("sats_used"), "sats_seen": g.get("sats_seen")}
    if g["mode"] >= 2 and g.get("lat") is not None:
        LAST_FIX.update(lat=g["lat"], lon=g["lon"], alt=g.get("alt"), speed=g.get("speed"), track=g.get("track"),
                        fix_time=g.get("time"), fixed_at=now)
        track_point(now, g["lat"], g["lon"], g.get("alt"), g.get("speed"))
    if LAST_FIX:
        doc.update(LAST_FIX)
        doc["stale"] = not doc["fix"]
    path = CONFIG["node_json"]
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(doc, fh)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        pass
    return doc


def gps_info_quick():
    rc, out, _ = run(["gpspipe", "-w", "-n", "16"], timeout=12)
    tpv, sky = {}, {}
    for line in out.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("class") == "TPV":
            tpv = d
        elif d.get("class") == "SKY":
            sky = d
    return {"mode": tpv.get("mode", 0), "lat": tpv.get("lat"), "lon": tpv.get("lon"), "alt": tpv.get("altMSL", tpv.get("alt")),
            "speed": tpv.get("speed"), "track": tpv.get("track"), "time": tpv.get("time"),
            "sats_used": sky.get("uSat"), "sats_seen": sky.get("nSat")}


def node_position():
    """The node's own position from node.json (written by position_once), or None."""
    try:
        doc = json.loads(read_text(CONFIG["node_json"]) or "null")
    except ValueError:
        return None
    if isinstance(doc, dict) and isinstance(doc.get("lat"), (int, float)) and isinstance(doc.get("lon"), (int, float)):
        return {"name": doc.get("name"), "lat": doc["lat"], "lon": doc["lon"], "stale": bool(doc.get("stale"))}
    return None


# -- tracks: the node's own path between Start and Stop, saved as KML --------------------------
# The recording lives in <tracks_root>/active.jsonl (a header line, then one [t, lat, lon, alt, speed]
# line per point) so it survives a console restart or a reboot. Stop writes <stamp>_<slug>.kml plus a
# .json summary next to it and removes the active file.

TRACK_LOCK = threading.Lock()
TRACK_NAME_RE = re.compile(r"^[^\x00-\x1f\x7f<>&\"]{1,60}$")
TRACK_FILE_RE = re.compile(r"^[0-9]{8}-[0-9]{4}_[a-z0-9-]{1,40}\.kml$")


def _track_active_path():
    return os.path.join(CONFIG["tracks_root"], "active.jsonl")


def _dist_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371000.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def _track_read():
    """(header, points) of the active recording, or (None, []) when nothing is recording."""
    try:
        with open(_track_active_path()) as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None, []
    try:
        head = json.loads(lines[0])
    except (IndexError, ValueError):
        return None, []
    pts = []
    for line in lines[1:]:
        try:
            p = json.loads(line)
        except ValueError:
            continue      # a half-written last line after a power cut
        if isinstance(p, list) and len(p) >= 3:
            pts.append(p)
    return head, pts


def _track_km(pts):
    return sum(_dist_m(a[1], a[2], b[1], b[2]) for a, b in zip(pts, pts[1:])) / 1000.0


def _tracks_dir():
    root = CONFIG["tracks_root"]
    os.makedirs(root, exist_ok=True)
    try:   # owned like the share it sits in, so the files can be managed over SMB too
        st = os.stat(os.path.dirname(root.rstrip("/")) or "/")
        if os.geteuid() == 0 and os.stat(root).st_uid != st.st_uid:
            os.chown(root, st.st_uid, st.st_gid)
    except OSError:
        pass
    return root


def track_point(t, lat, lon, alt=None, speed=None):
    """Called with every real GPS fix; adds a point while a track is recording."""
    with TRACK_LOCK:
        head, pts = _track_read()
        if head is None:
            return False
        if pts:
            last = pts[-1]
            if _dist_m(last[1], last[2], lat, lon) < float(CONFIG.get("track_min_m", 10)) and t - last[0] < float(CONFIG.get("track_keep_s", 300)):
                return False
        try:
            with open(_track_active_path(), "a") as fh:
                fh.write(json.dumps([int(t), round(lat, 7), round(lon, 7),
                                     None if alt is None else round(alt, 1), None if speed is None else round(speed, 2)]) + "\n")
        except OSError:
            return False
        return True


def track_start(name=""):
    name = (name or "").strip() or time.strftime("Track %Y-%m-%d %H:%M")
    if not TRACK_NAME_RE.match(name):
        return 400, {"ok": False, "error": "name: up to 60 characters, no < > & or quotes"}
    with TRACK_LOCK:
        head, _ = _track_read()
        if head is not None:
            return 409, {"ok": False, "error": f"already recording \"{head.get('name')}\""}
        _tracks_dir()
        with open(_track_active_path(), "w") as fh:
            fh.write(json.dumps({"name": name, "started": int(time.time())}) + "\n")
    fresh = LAST_FIX.get("fixed_at") and time.time() - LAST_FIX["fixed_at"] < 60
    if fresh:   # start from where the node is now instead of waiting for the next fix
        track_point(int(time.time()), LAST_FIX["lat"], LAST_FIX["lon"], LAST_FIX.get("alt"), LAST_FIX.get("speed"))
    return 200, {"ok": True, "name": name}


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def track_kml(name, pts, started, ended):
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    coords = " ".join(f"{p[2]:.7f},{p[1]:.7f},{(p[3] if p[3] is not None else 0):.1f}" for p in pts)
    first, last = pts[0], pts[-1]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2">\n'
        f"<Document>\n<name>{esc(name)}</name>\n"
        f"<description>Recorded by {esc(CONFIG.get('route_name', 'BaseStation'))}: {len(pts)} points, {_track_km(pts):.2f} km, "
        f"{_iso(started)} to {_iso(ended)}</description>\n"
        '<Style id="track"><LineStyle><color>ff3f7a1d</color><width>4</width></LineStyle></Style>\n'
        f"<Placemark>\n<name>{esc(name)}</name>\n<TimeSpan><begin>{_iso(started)}</begin><end>{_iso(ended)}</end></TimeSpan>\n"
        '<styleUrl>#track</styleUrl>\n<LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode>\n'
        f"<coordinates>{coords}</coordinates>\n</LineString>\n</Placemark>\n"
        f"<Placemark><name>Start</name><TimeStamp><when>{_iso(first[0])}</when></TimeStamp>"
        f"<Point><coordinates>{first[2]:.7f},{first[1]:.7f}</coordinates></Point></Placemark>\n"
        f"<Placemark><name>End</name><TimeStamp><when>{_iso(last[0])}</when></TimeStamp>"
        f"<Point><coordinates>{last[2]:.7f},{last[1]:.7f}</coordinates></Point></Placemark>\n"
        "</Document>\n</kml>\n")


def track_stop():
    with TRACK_LOCK:
        head, pts = _track_read()
        if head is None:
            return 409, {"ok": False, "error": "no track is recording"}
        ended = int(time.time())
        name, started = head.get("name") or "Track", int(head.get("started") or ended)
        if len(pts) < 2:
            os.remove(_track_active_path())
            return 200, {"ok": True, "saved": None, "note": "discarded: fewer than 2 GPS points were recorded"}
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "track"
        fname = time.strftime("%Y%m%d-%H%M", time.localtime(started)) + "_" + slug + ".kml"
        root = _tracks_dir()
        n = 2
        while os.path.exists(os.path.join(root, fname)):
            fname = re.sub(r"(-[0-9]+)?\.kml$", f"-{n}.kml", fname)
            n += 1
        info = {"file": fname, "name": name, "started": started, "ended": ended, "points": len(pts), "km": round(_track_km(pts), 2)}
        with open(os.path.join(root, fname), "w") as fh:
            fh.write(track_kml(name, pts, started, ended))
        with open(os.path.join(root, fname[:-4] + ".json"), "w") as fh:
            json.dump(info, fh)
        os.remove(_track_active_path())
    return 200, {"ok": True, "saved": info}


def track_list():
    out = []
    try:
        names = os.listdir(CONFIG["tracks_root"])
    except OSError:
        return out
    for n in names:
        if not TRACK_FILE_RE.match(n):
            continue
        try:
            with open(os.path.join(CONFIG["tracks_root"], n[:-4] + ".json")) as fh:
                info = json.load(fh)
        except (OSError, ValueError):
            info = {"file": n, "name": n[14:-4]}
        info["file"] = n
        out.append(info)
    return sorted(out, key=lambda i: i.get("started") or 0, reverse=True)


def track_status(coords=False):
    with TRACK_LOCK:
        head, pts = _track_read()
    d = {"active": head is not None, "saved": track_list()}
    if head is not None:
        d.update(name=head.get("name"), started=head.get("started"), points=len(pts), km=round(_track_km(pts), 2),
                 last=({"t": pts[-1][0], "lat": pts[-1][1], "lon": pts[-1][2]} if pts else None))
        if coords:
            step = max(1, len(pts) // 2000)      # the map only needs the shape
            keep = pts[::step] + ([pts[-1]] if pts and (len(pts) - 1) % step else [])
            d["coords"] = [[p[2], p[1]] for p in keep]
    return d


def track_delete(fname):
    if not TRACK_FILE_RE.match(fname or ""):
        return 400, {"ok": False, "error": "bad file name"}
    root = CONFIG["tracks_root"]
    if not os.path.isfile(os.path.join(root, fname)):
        return 404, {"ok": False, "error": "no such track"}
    for f in (fname, fname[:-4] + ".json"):
        try:
            os.remove(os.path.join(root, f))
        except OSError:
            pass
    return 200, {"ok": True}


# -- route links: phone apps that take the user from where they are to this node -----------------

GE0_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def ge0_code(lat, lon, zoom=16.0):
    """Organic Maps short-link code (ge0), as in its libs/ge0/url_generator.cpp: one zoom
    character, then 9 characters interleaving 27 bits each of latitude and longitude."""
    bits, nbytes = 30, 9
    maxv = (1 << bits) - 1
    x = (lat + 90.0) / 180.0 * maxv
    lat_i = 0 if x < 0 else (maxv if x > maxv else int(math.floor(x + 0.5)))
    if lon >= 0:                                   # into [-180, 180)
        lon = math.fmod(lon + 180.0, 360.0) - 180.0
    else:
        lon = math.fmod(lon - 180.0, 360.0) + 180.0
        lon = lon if lon < 180.0 else lon - 360.0
    y = (lon + 180.0) / 360.0 * (maxv + 1.0) + 0.5
    lon_i = 0 if (y <= 0 or y >= maxv + 1) else int(y)
    zoom_i = 0 if zoom <= 4 else (63 if zoom >= 19.75 else int((zoom - 4) * 4))
    out, shift = [GE0_ALPHABET[zoom_i]], bits - 3
    for _ in range(nbytes):
        la, lo = lat_i >> shift & 7, lon_i >> shift & 7
        out.append(GE0_ALPHABET[(la >> 2 & 1) << 5 | (lo >> 2 & 1) << 4 | (la >> 1 & 1) << 3 | (lo >> 1 & 1) << 2 | (la & 1) << 1 | (lo & 1)])
        shift -= 3
    return "".join(out)


ROUTE_APPS = ("google", "apple", "organic", "osmand", "geo")


def route_links(lat, lon, name=None):
    name = name or CONFIG.get("route_name") or "BaseStation"
    ll = f"{lat:.6f},{lon:.6f}"
    slug = urllib.parse.quote(name.replace(" ", "_"), safe="")
    return {
        "google": f"https://www.google.com/maps/dir/?api=1&destination={ll}&travelmode=driving",   # routes from the phone's position
        "apple": f"https://maps.apple.com/?daddr={ll}&dirflg=d",                                    # same, Apple Maps
        "organic": f"https://omaps.app/{ge0_code(lat, lon)}/{slug}",                                # opens the point; tap Route
        "osmand": f"https://osmand.net/go?lat={lat:.6f}&lon={lon:.6f}&z=16",                        # opens the point; tap Navigate
        "geo": f"geo:{ll}?q={ll}({urllib.parse.quote(name)})",                                       # Android: any installed map app
    }


# -- saved pins: named, emoji-labelled places on the map, with notes and route links -------------

PIN_EMOJI = ["📍", "🏠", "⛺", "💧", "🔥", "⛽", "🏥", "🚗", "🅿️", "🌉", "⚠️", "🎯", "📦", "🍽️", "⛰️", "🌊", "🌴", "🐄", "🚧", "📡"]
PINS_LOCK = threading.Lock()
PIN_ID_RE = re.compile(r"^[0-9a-f]{8}$")


def _pins_load():
    try:
        with open(CONFIG["pins_file"], encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        doc = {}
    pins = [p for p in doc.get("pins") or [] if isinstance(p, dict) and PIN_ID_RE.match(str(p.get("id", "")))]
    emoji = [e for e in doc.get("emoji") or [] if isinstance(e, str) and 0 < len(e) <= 16] or list(PIN_EMOJI)
    return {"pins": pins, "emoji": emoji}


def _pins_save(doc):
    path = CONFIG["pins_file"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def pins_info():
    doc = _pins_load()
    for p in doc["pins"]:
        p["links"] = route_links(p["lat"], p["lon"], p["name"])
    return doc


def pin_save(pin):
    """Create (no id) or update a pin. Returns (status, body)."""
    if not isinstance(pin, dict):
        return 400, {"ok": False, "error": "bad pin"}
    name = str(pin.get("name") or "").strip()[:60]
    emoji = str(pin.get("emoji") or "📍").strip()[:16] or "📍"
    notes = str(pin.get("notes") or "").strip()[:2000]
    try:
        lat, lon = float(pin["lat"]), float(pin["lon"])
    except (KeyError, TypeError, ValueError):
        return 400, {"ok": False, "error": "a pin needs lat and lon numbers"}
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return 400, {"ok": False, "error": "lat/lon out of range"}
    if not name:
        return 400, {"ok": False, "error": "give the pin a name"}
    with PINS_LOCK:
        doc = _pins_load()
        now = int(time.time())
        pid = str(pin.get("id") or "")
        old = next((p for p in doc["pins"] if p["id"] == pid), None)
        if pid and not old:
            return 404, {"ok": False, "error": "no such pin"}
        if not old and len(doc["pins"]) >= 1000:
            return 400, {"ok": False, "error": "1000 pins is the limit"}
        new = {"id": pid or secrets.token_hex(4), "name": name, "emoji": emoji, "lat": round(lat, 6), "lon": round(lon, 6),
               "notes": notes, "created": old["created"] if old else now, "updated": now}
        doc["pins"] = [new if p["id"] == new["id"] else p for p in doc["pins"]] if old else doc["pins"] + [new]
        _pins_save(doc)
    return 200, {"ok": True, "pin": new}


def pin_delete(pid):
    with PINS_LOCK:
        doc = _pins_load()
        keep = [p for p in doc["pins"] if p["id"] != pid]
        if len(keep) == len(doc["pins"]):
            return 404, {"ok": False, "error": "no such pin"}
        doc["pins"] = keep
        _pins_save(doc)
    return 200, {"ok": True}


def pin_palette(emoji):
    if not isinstance(emoji, list):
        return 400, {"ok": False, "error": "emoji must be a list"}
    clean = []
    for e in emoji:
        e = str(e).strip()[:16]
        if e and e not in clean:
            clean.append(e)
    if not clean or len(clean) > 60:
        return 400, {"ok": False, "error": "keep 1 to 60 emoji"}
    with PINS_LOCK:
        doc = _pins_load()
        doc["emoji"] = clean
        _pins_save(doc)
    return 200, {"ok": True, "emoji": clean}


def route_info():
    try:
        doc = json.loads(read_text(CONFIG["node_json"]) or "null")
    except ValueError:
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("lat"), (int, float)) or not isinstance(doc.get("lon"), (int, float)):
        return {"ok": False, "error": "the node has no GPS position yet"}
    at = doc.get("fixed_at") or doc.get("updated") or 0
    return {"ok": True, "name": CONFIG.get("route_name") or "BaseStation", "lat": doc["lat"], "lon": doc["lon"],
            "stale": bool(doc.get("stale")), "age_s": max(0, int(time.time() - at)) if at else None,
            "links": route_links(doc["lat"], doc["lon"])}


TRAFFIC_WINDOWS = (3600, 21600, 86400, 604800)


def traffic_info(window=86400, bucket=None):
    """Mesher's traffic snapshot (nodes, links, channel series, radio events) plus this node's position."""
    window = min(TRAFFIC_WINDOWS, key=lambda w: abs(w - int(window)))
    bucket = int(bucket) if bucket else max(60, window // 120)   # about 120 points per graph
    d = mesher_get(f"/api/v1/traffic?window={window}&bucket={bucket}")
    if "error" in d:
        return {"error": d["error"], "window": window}
    d["self_position"] = node_position()
    return d


def position_loop():
    while True:
        try:
            position_once()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(max(3, int(CONFIG.get("position_every", 10))))


def _rows(doc, key):
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict) and isinstance(doc.get(key), list):
        return doc[key]
    return None


def peers_doc(now=None):
    """Everyone Mesher has a position for: Sideband telemetry (phones) and BaseStation GPS beacons
    (boards, sent only with a fix), each with the time of its last message to the node and when it
    was last heard. Message senders with no position at all go in "unplaced". The map's Peers layer
    draws this file; the browser never sees Mesher's API key."""
    now = now if now is not None else time.time()
    max_age = float(CONFIG.get("peers_max_age_hours", 168)) * 3600
    names = CONFIG.get("beacon_names") or {}
    positions = _rows(mesher_get("/api/v1/positions"), "positions")
    beacons = _rows(mesher_get("/api/v1/beacons"), "beacons")
    # Who has written to the node (any app: Ratspeak, Sideband, MeshChat), and when each peer was last heard.
    msgs = _rows(mesher_get("/api/v1/messages?direction=in&limit=1000"), "messages")
    plist = _rows(mesher_get("/api/v1/peers?limit=1000"), "peers")
    last_msg = {}
    for m in msgs or []:
        peer, t = m.get("peer"), float(m.get("created") or 0)
        if peer and t > last_msg.get(peer, {}).get("at", 0):
            last_msg[peer] = {"at": t, "hops": m.get("hops"), "rssi": m.get("rssi"), "snr": m.get("snr"),
                              "position": m.get("position") if isinstance(m.get("position"), dict) else None}
    info = {p["hash"]: p for p in plist or [] if isinstance(p, dict) and p.get("hash")}

    def seen(peer, *times):
        ts = [float(t) for t in times if isinstance(t, (int, float))]
        ts.append(float((info.get(peer) or {}).get("last_seen") or 0))
        ts.append(float(last_msg.get(peer, {}).get("at") or 0))
        return max(ts) or None

    def name_of(peer, fallback=None):
        i = info.get(peer) or {}
        return i.get("name") or i.get("display_name") or fallback or (peer or "?")[:8]

    peers, errors, placed = [], [], set()
    if positions is None:
        errors.append("positions")
    for p in positions or []:
        if not isinstance(p.get("lat"), (int, float)) or not isinstance(p.get("lon"), (int, float)):
            continue
        at = float(p.get("received") or 0)
        if now - at > max_age:
            continue
        pid = p.get("peer")
        placed.add(pid)
        peers.append({"id": pid, "name": p.get("name") or name_of(pid), "kind": "phone",
                      "lat": p["lat"], "lon": p["lon"], "at": at, "alt_m": p.get("alt_m"), "speed_kmh": p.get("speed_kmh"),
                      "battery": p.get("battery_percent"), "source": p.get("source") or "telemetry",
                      "last_msg": last_msg.get(pid, {}).get("at"), "last_seen": seen(pid, at)})
    # Message senders without a stored position: placed where their last message said they were,
    # otherwise listed as "heard, position unknown" (the map draws those next to the node).
    unplaced = []
    if msgs is None:
        errors.append("messages")
    for pid, lm in last_msg.items():
        if pid in placed or now - lm["at"] > max_age:
            continue
        pos = lm.get("position")
        if pos and isinstance(pos.get("lat"), (int, float)) and isinstance(pos.get("lon"), (int, float)):
            at = float(pos.get("utc") or lm["at"])
            peers.append({"id": pid, "name": name_of(pid), "kind": "phone", "lat": pos["lat"], "lon": pos["lon"], "at": at,
                          "source": "message", "last_msg": lm["at"], "last_seen": seen(pid, at)})
        else:
            unplaced.append({"id": pid, "name": name_of(pid), "last_msg": lm["at"], "last_seen": seen(pid),
                             "hops": lm.get("hops"), "rssi": lm.get("rssi"), "snr": lm.get("snr")})
    unplaced.sort(key=lambda x: -(x["last_msg"] or 0))
    if beacons is None:
        errors.append("beacons")
    for b in beacons or []:
        if not isinstance(b.get("lat"), (int, float)) or not isinstance(b.get("lon"), (int, float)):
            continue
        at = float(b.get("received") or 0)
        if now - at > max_age:
            continue
        nid = str(b.get("node_id") or "")
        peers.append({"id": "beacon:" + nid, "name": names.get(nid) or f"Node {nid}", "kind": "board",
                      "lat": b["lat"], "lon": b["lon"], "at": at, "alt_m": b.get("alt_m"), "speed_kmh": b.get("speed_kmh"),
                      "battery": b.get("battery_percent"), "fix": b.get("fix"), "sats": b.get("sats"), "rssi": b.get("rssi"),
                      "source": "beacon"})
    peers.sort(key=lambda x: -x["at"])
    return {"updated": int(now), "ok": not errors, "errors": errors, "peers": peers, "unplaced": unplaced,
            "node": node_card()}


def node_card():
    """What the map's My node card shows besides the GPS (node.json has that): the mesh identity and
    health from Mesher. All of it is public on the mesh anyway (the address is announced)."""
    st = mesher_get("/api/v1/status")
    if not isinstance(st, dict) or "error" in st:
        return {"ok": False}
    ifs = _rows(mesher_get("/api/v1/interfaces"), "interfaces") or []
    up = [i for i in ifs if isinstance(i, dict) and (i.get("status") == "up" or i.get("online") is True)]
    counts = st.get("counts") if isinstance(st.get("counts"), dict) else {}
    return {"ok": True, "name": st.get("display_name"), "lxmf_address": st.get("lxmf_address"),
            "mesher": st.get("version"), "rns": st.get("rns_version"), "uptime_s": st.get("uptime_seconds"),
            "interfaces_up": len(up), "interfaces": len(ifs),
            "radios": [i.get("name") for i in up if "rnode" in str(i.get("type") or i.get("name") or "").lower()],
            "peers": counts.get("peers"), "propagation": bool(st.get("propagation_host"))}


def peers_once():
    doc = peers_doc()
    path = CONFIG["peers_json"]
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(doc, fh)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        pass
    return doc


def peers_loop():
    while True:
        try:
            peers_once()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(max(10, int(CONFIG.get("peers_every", 30))))


def ratspeak_card(display_name):
    """Ratspeak contact card (its QR scanner accepts nothing else):
    RSCP1:<name b64url>:<lxmf hash>:<identity hash>:<64-byte public key b64url>, built from
    Mesher's Reticulum identity with Mesher's own venv so the hashes are the real ones."""
    key = display_name or "node"
    if key in RATSPEAK_CACHE:
        return RATSPEAK_CACHE[key]
    script = ("import base64, sys, RNS\n"
              "path, name = sys.argv[1], sys.argv[2]\n"
              "ident = RNS.Identity.from_file(path)\n"
              "if ident is None: sys.exit(2)\n"
              "b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip('=')\n"
              "name = name.strip().encode()[:40]\n"
              "lx = RNS.Destination.hash(ident, 'lxmf', 'delivery').hex()\n"
              "print('RSCP1:' + b64(name) + ':' + lx + ':' + ident.hash.hex() + ':' + b64(ident.get_public_key()))\n")
    rc, out, err = run([CONFIG["rnc"][0], "-c", script, CONFIG["mesher_identity"], key], timeout=30)
    card = out.strip()
    if rc or not QR_RE.match(card):
        return ""
    RATSPEAK_CACHE[key] = card
    return card


def own_hosts():
    """Names and addresses that mean this node: the only hosts a tile QR may point at."""
    rc, hn, _ = run(["hostname"], timeout=5)
    hn = hn.strip().lower()
    hosts = {"localhost", "127.0.0.1", hn, hn + ".local"} if hn else {"localhost", "127.0.0.1"}
    rc, ips, _ = run(["hostname", "-I"], timeout=5)
    hosts.update(ip for ip in ips.split() if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip))
    return hosts


def qr_svg(text):
    """QR code as SVG, made by the qrcode package in Mesher's venv (pure Python)."""
    if not text or len(text) > 200 or not QR_RE.match(text):
        return None
    if "://" in text and not text.startswith(("lxma://", "lxmf://")):
        host = text.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0].lower()
        if host not in own_hosts():
            return None
    return make_qr(text)


def make_qr(text):
    """Draw any text as a QR SVG. Only for text this program built itself; callers check the rest."""
    if text in QR_CACHE:
        return QR_CACHE[text]
    script = ("import sys, qrcode, qrcode.image.svg as S\n"
              "q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2, image_factory=S.SvgPathImage)\n"
              "q.add_data(sys.stdin.read().strip()); q.make(fit=True)\n"
              "sys.stdout.write(q.make_image().to_string().decode())\n")
    rc, out, err = run([CONFIG["rnc"][0], "-c", script], timeout=20, stdin=text)
    if rc or "<svg" not in out:
        return None
    QR_CACHE[text] = out
    return out


def mesher_key():
    # Mesher was Courier until 2026-10-19: an un-migrated node still has /etc/courier/courier.env.
    for path in (CONFIG["mesher_env"], "/etc/courier/courier.env"):
        for line in read_text(path).splitlines():
            if line.startswith(("MESHER_API_KEY=", "COURIER_API_KEY=")):
                return line.split("=", 1)[1].strip().strip('"')
    return ""


def mesher_get(path):
    key = mesher_key()
    req = urllib.request.Request(CONFIG["mesher_url"] + path, headers={"Authorization": f"Bearer {key}"} if key else {})
    try:
        with urllib.request.urlopen(req, timeout=6) as r:
            return json.load(r)
    except (urllib.error.URLError, ValueError, OSError) as e:
        return {"error": str(e)}


def mesher_post(path, body, method="POST"):
    key = mesher_key()
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(CONFIG["mesher_url"] + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.load(e)
        except ValueError:
            return e.code, {"detail": str(e)}
    except (urllib.error.URLError, ValueError, OSError) as e:
        return 0, {"detail": str(e)}


HASH_RE = re.compile(r"^[0-9a-f]{32}$")


# ------------------------------------------------- safety, uplink, extras --
# Roll call / SOS / geofences live in Mesher's safety extension (pi/safety); TAK, NomadNet pages
# and the Meshtastic/MeshCore bridge are Mesher extensions too; the console only shows and edits.

SAFETY_KEYS = ("rollcall_minutes", "notify_peers", "sms_contacts", "sms_kinds", "cooldown_minutes", "beacon_names", "zones")


def safety_info():
    st = mesher_get("/api/v1/ext/safety/status")
    if "error" in st or "roster" not in st:
        return {"error": st.get("error") or st.get("detail") or "safety extension not loaded", "roster": []}
    peers = mesher_get("/api/v1/peers?limit=200")
    rows = peers if isinstance(peers, list) else (peers or {}).get("peers") or []
    st["peers"] = [{"hash": p.get("hash"), "name": p.get("alias") or p.get("display_name") or (p.get("hash") or "")[:8]}
                   for p in rows if isinstance(p, dict) and p.get("hash")]
    return st


def safety_settings(body):
    """Validate on this side too, then hand the whole settings document to the extension."""
    if not isinstance(body, dict):
        return 400, {"ok": False, "error": "bad settings"}
    out = {k: body[k] for k in SAFETY_KEYS if k in body}
    for k in ("notify_peers",):
        if k in out:
            out[k] = [x.strip().lower() for x in out[k] if isinstance(x, str) and HASH_RE.match(x.strip().lower())]
    if "sms_contacts" in out:
        out["sms_contacts"] = [x.strip() for x in out["sms_contacts"] if isinstance(x, str) and x.strip()][:10]
    if "sms_kinds" in out:
        out["sms_kinds"] = [k for k in out["sms_kinds"] if k in ("sos", "need", "missing", "geofence", "rollcall", "update")]
    st, res = mesher_post("/api/v1/ext/safety/settings", out, method="PUT")
    return (200, {"ok": True, "settings": res}) if st == 200 else (st or 502, {"ok": False, "error": res.get("detail") or "Mesher refused"})


def safety_tile():
    sf = mesher_get("/api/v1/ext/safety/status")
    roster = sf.get("roster") if isinstance(sf, dict) else None
    if roster is None:
        return {"state": "off", "detail": "roll call off"}
    n = {k: sum(1 for r in roster if r["state"] == k) for k in ("sos", "need", "waiting", "ok")}
    state = "bad" if n["sos"] else ("warn" if n["need"] or n["waiting"] else "on")
    return {"state": state, "detail": ", ".join(f"{v} {k}" for k, v in n.items() if v) or "nobody on the roster"}


def meshbridge_info():
    rc, out, _ = run(["docker", "inspect", "-f", "{{.State.Status}}", "mesh-api"], timeout=10)
    return {"installed": os.path.exists("/opt/mesh-api/docker-compose.yml"), "radio": os.path.exists("/dev/meshradio0"),
            "container": out.strip() if rc == 0 else "absent"}


def uplink_info():
    try:
        with open(CONFIG["uplink_state"]) as fh:
            up = json.load(fh)
    except (OSError, ValueError):
        up = {}
    exts = mesher_get("/api/v1/extensions")
    loaded = {e.get("name") for e in (exts if isinstance(exts, list) else (exts or {}).get("extensions") or [])
              if isinstance(e, dict) and e.get("loaded")}
    return {"uplink": up, "tak": mesher_get("/api/v1/ext/tak/contacts") if "tak" in loaded else {"error": "tak not loaded"},
            "pages": mesher_get("/api/v1/ext/pages/status") if "pages" in loaded else {"error": "pages not loaded"},
            "bridge": meshbridge_info(), "extensions": sorted(loaded)}


def messages_info(limit=50):
    """Recent LXMF traffic through Mesher, newest first, with peer names resolved."""
    msgs = mesher_get(f"/api/v1/messages?limit={int(limit)}")
    if not isinstance(msgs, list):
        return {"error": (msgs or {}).get("error", "Mesher not reachable"), "messages": [], "peers": []}
    peers = mesher_get("/api/v1/peers?limit=500")
    peers = peers if isinstance(peers, list) else []
    names = {p.get("hash"): p.get("name") or p.get("display_name") or p.get("hash", "")[:8] for p in peers}
    out = []
    for m in msgs:
        peer = m.get("peer") or ""
        out.append({k: m.get(k) for k in ("id", "direction", "peer", "title", "content", "method", "state", "created", "delivered", "hops", "rssi", "snr", "group_id", "error")}
                   | {"peer_name": names.get(peer) or (f"group {m.get('group_id')}" if m.get("group_id") else peer[:8])})
    now = time.time()
    today_in = sum(1 for m in out if m["direction"] == "in" and (m["created"] or 0) > now - 86400)
    today_out = sum(1 for m in out if m["direction"] == "out" and (m["created"] or 0) > now - 86400)
    return {"messages": out, "peers": [{"hash": p.get("hash"), "name": names[p.get("hash")], "last_seen": p.get("last_seen")} for p in peers],
            "today_in": today_in, "today_out": today_out,
            "last_in": next((m for m in out if m["direction"] == "in"), None)}


def message_send(to, content, title=""):
    to = (to or "").strip().lower().replace("lxma://", "").replace("lxmf://", "")
    if not HASH_RE.match(to):
        return 400, {"error": "recipient must be a 32-character LXMF address"}
    content = (content or "").strip()
    if not content or len(content.encode()) > 1000:
        return 400, {"error": "message must be 1 to 1000 bytes"}
    st, body = mesher_post("/api/v1/messages", {"to": to, "content": content, "title": (title or "")[:128], "method": "auto"})
    if st in (200, 201):
        return 200, {"ok": True, "message": body}
    return (st or 502), {"error": body.get("detail") if isinstance(body, dict) else str(body)}


def radio_info():
    present = os.path.exists(CONFIG["rnode_device"])
    info = {"device": CONFIG["rnode_device"], "present": present, "rnsd": unit_active(CONFIG["rnsd_unit"]),
            "mesher": unit_active("mesher"), "receiver": unit_active("basestation-receiver")}
    st = mesher_get("/api/v1/status")
    if "error" not in st:
        info["mesher_status"] = {k: st.get(k) for k in ("lxmf_address", "display_name", "uptime_seconds", "counts")}
    ifs = mesher_get("/api/v1/interfaces")
    if "error" not in ifs:
        info["interfaces"] = [
            {k: i.get(k) for k in ("name", "type", "status", "rx_bytes", "tx_bytes", "noise_floor",
                                   "airtime_short", "channel_load_short", "battery_percent", "clients")}
            for i in ifs.get("interfaces", []) if not i.get("name", "").endswith("rns/default")
        ]
    if info.get("mesher_status"):
        info["ratspeak_card"] = ratspeak_card(info["mesher_status"].get("display_name") or "node")
    beacons = mesher_get("/api/v1/beacons")
    if isinstance(beacons, list):
        info["beacons"] = beacons[:10]
    return info


def _rnc(args, timeout=60):
    return run(CONFIG["rnc"] + [CONFIG["rnode_device"]] + args, timeout=timeout)


def radio_settings_job(emit, settings):
    """Stop rnsd (the port is exclusive), apply BaseStation settings, start rnsd."""
    if not os.path.exists(CONFIG["rnode_device"]):
        raise ValueError("no RNode on USB")
    args = []
    if "beacon" in settings:
        args += ["--basestation-beacon", "on" if settings["beacon"] else "off"]
    if "gps" in settings:
        args += ["--basestation-gps", "on" if settings["gps"] else "off"]
    if "interval" in settings:
        iv = int(settings["interval"])
        if not 10 <= iv <= 3600:
            raise ValueError("interval must be 10-3600 s")
        args += ["--basestation-interval", str(iv)]
    if settings.get("node_id"):
        nid = str(settings["node_id"]).strip()
        if not re.fullmatch(r"(auto|0x[0-9A-Fa-f]{1,4}|\d{1,5})", nid):
            raise ValueError("node id must be auto, decimal or 0xhex")
        args += ["--basestation-node-id", nid]
    if settings.get("tnc") is not None:
        args += ["-T" if settings["tnc"] else "-N"]
    emit("stopping rnsd (frees the radio)")
    run(["systemctl", "stop", CONFIG["rnsd_unit"]], timeout=30)
    time.sleep(2)
    try:
        result = {}
        if args:
            emit("writing settings: " + " ".join(args))
            rc, out, err = _rnc(args)
            for line in (out + err).splitlines():
                if line.strip():
                    emit(line.strip())
            result["write_ok"] = rc == 0
        emit("reading board configuration")
        rc, out, err = _rnc(["--config"])
        cfg = [l.strip() for l in out.splitlines() if l.strip()]
        result["config"] = cfg
        for line in cfg:
            emit(line)
    finally:
        emit("starting rnsd")
        run(["systemctl", "start", CONFIG["rnsd_unit"]], timeout=60)
    return result


def services_info():
    units = []
    for u in CONFIG["units"]:
        # key=value, not --value: systemd prints properties in its own order, not the order asked for
        rc, out, _ = run(["systemctl", "show", u, "-p", "ActiveState", "-p", "SubState", "-p", "Description"], timeout=5)
        f = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        units.append({"unit": u, "active": f.get("ActiveState") or "unknown", "sub": f.get("SubState", ""),
                      "description": f.get("Description") or u})
    containers = []
    rc, out, _ = run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}\t{{.Status}}"], timeout=15)
    for line in out.splitlines():
        f = line.split("\t")
        if len(f) >= 3 and f[0] in CONFIG["containers"]:
            containers.append({"name": f[0], "state": f[1], "status": f[2]})
    return {"units": units, "containers": containers}


def service_action(kind, name, action):
    if action not in ("start", "stop", "restart"):
        return {"ok": False, "error": "bad action"}
    if kind == "unit":
        if name not in CONFIG["units"] or not UNIT_RE.match(name):
            return {"ok": False, "error": "unknown unit"}
        rc, out, err = run(["systemctl", action, name], timeout=90)
    elif kind == "container":
        if name not in CONFIG["containers"]:
            return {"ok": False, "error": "unknown container"}
        rc, out, err = run(["docker", action, name], timeout=90)
    else:
        return {"ok": False, "error": "bad kind"}
    return {"ok": rc == 0, "error": err.strip() if rc else ""}


def unit_log(name, lines=60):
    if name not in CONFIG["units"] and name not in CONFIG["containers"]:
        return {"ok": False, "error": "unknown"}
    if name in CONFIG["containers"]:
        rc, out, err = run(["docker", "logs", "--tail", str(int(lines)), name], timeout=15)
        return {"ok": True, "lines": (out + err).splitlines()[-lines:]}
    rc, out, err = run(["journalctl", "-u", name, "-n", str(int(lines)), "--no-pager", "-o", "short"], timeout=15)
    return {"ok": True, "lines": out.splitlines()}


def storage_info():
    media = CONFIG["media_root"]
    rc, out, _ = run(["findmnt", "-no", "SOURCE,FSTYPE,SIZE,AVAIL,USE%", media], timeout=5)
    mount = None
    if out.strip():
        f = out.split()
        mount = {"source": f[0], "fstype": f[1], "size": f[2], "avail": f[3], "use": f[4]}
    rc, lj, _ = run(["lsblk", "-J", "-p", "-o", "NAME,TYPE,FSTYPE,SIZE,TRAN,MOUNTPOINT,LABEL,MODEL"], timeout=10)
    disks = []
    try:
        for d in json.loads(lj).get("blockdevices", []):
            if d.get("type") != "disk" or d.get("tran") != "usb":
                continue
            parts = [{"name": p["name"], "fstype": p.get("fstype"), "size": p.get("size"), "mountpoint": p.get("mountpoint"),
                      "label": p.get("label")} for p in d.get("children") or []]
            disks.append({"name": d["name"], "size": d.get("size"), "model": (d.get("model") or "").strip(), "partitions": parts})
    except ValueError:
        pass
    usage = {}
    for sub in ("kiwix", "books", "music", "maps"):
        rc, du, _ = run(["du", "-sh", os.path.join(media, sub)], timeout=30)
        usage[sub] = du.split()[0] if du.strip() else "-"
    local = CONFIG["local_root"]
    local_usage = {}
    for sub in ("maps", "books", "manuals"):
        rc, du, _ = run(["du", "-sh", os.path.join(local, sub)], timeout=30)
        local_usage[sub] = du.split()[0] if du.strip() else "-"
    manuals = []
    try:
        for name in sorted(os.listdir(os.path.join(local, "manuals")))[:50]:
            if not name.startswith(".") and name != "README.txt":
                manuals.append(name)
    except OSError:
        pass
    return {"media_root": media, "mounted": mount, "on_sd": mount is None, "usb_disks": disks, "usage": usage,
            "local_root": local, "local_usage": local_usage, "manuals": manuals}


def storage_adopt_job(emit, device):
    """Re-run the MeshPi installer with --media-device DEV: moves nothing by itself."""
    if not DEV_RE.match(device or ""):
        raise ValueError("bad device")
    inst = os.path.join(CONFIG["meshpi_src"], "install.sh")
    if not os.path.exists(inst):
        raise ValueError("MeshPi installer not found")
    rc, hn, _ = run(["hostname"], timeout=5)
    cmd = ["bash", inst, "--standalone", "--hostname", hn.strip(), "--no-audiobooks", "--no-rtc", "--gps", "--media-device", device]
    emit("running: " + " ".join(cmd))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in p.stdout:
        emit(line.rstrip())
    p.wait()
    if p.returncode:
        raise ValueError(f"installer exited {p.returncode}")
    return {"device": device}


def weather_info():
    """What the last weather download left: products, age, digest, forecast; plus timer state."""
    root = CONFIG["weather_root"]
    latest = os.path.join(root, "latest")
    info = {"root": root, "has_data": False, "unit": unit_active(CONFIG["weather_unit"]),
            "timer": unit_active(CONFIG["weather_unit"].replace(".service", ".timer")), "slots": CONFIG["weather_slots"]}
    try:
        with open(os.path.join(root, "state.json")) as fh:
            info["state"] = json.load(fh)
    except (OSError, ValueError):
        info["state"] = {}
    try:
        with open(os.path.join(latest, "weather.json")) as fh:
            summary = json.load(fh)
    except (OSError, ValueError):
        summary = None
    if summary:
        info["has_data"] = True
        info["summary"] = summary
        try:
            t = time.mktime(time.strptime(summary["stamp"], "%Y%m%d-%H%M"))
            info["age_minutes"] = int((time.time() - t) / 60)
        except (ValueError, KeyError):
            info["age_minutes"] = None
        info["stale"] = info["age_minutes"] is None or info["age_minutes"] > 12 * 60
        for name in ("report.txt", "digest.txt", "imn.txt", "nhc.txt"):
            info[name.split(".")[0]] = read_text(os.path.join(latest, name)).strip()
        try:
            with open(os.path.join(latest, "report.json")) as fh:
                info["forecast"] = json.load(fh)
        except (OSError, ValueError):
            info["forecast"] = None
        info["goes"] = os.path.isfile(os.path.join(latest, "goes.jpg"))
        info["files"] = sorted(n for n in os.listdir(latest) if not n.startswith(".")) if os.path.isdir(latest) else []
    rc, out, _ = run(["systemctl", "show", CONFIG["weather_unit"].replace(".service", ".timer"), "-p", "NextElapseUSecRealtime", "--value"], timeout=5)
    info["next_run"] = out.strip()
    return info


def weather_run_job(emit, jid):
    """Start the download now and follow it; the unit does the work as the mesher user."""
    unit = CONFIG["weather_unit"]
    try:  # the job only downloads when a slot is due, unless it finds this file
        with open(os.path.join(CONFIG["weather_root"], "force"), "w") as fh:
            fh.write("console\n")
    except OSError as e:
        emit(f"could not ask for a forced run: {e}")
    rc, out, err = run(["systemctl", "start", "--no-block", unit], timeout=20)
    if rc:
        emit("could not start " + unit + ": " + (err or out).strip())
        return {"ok": False}
    emit("download started")
    seen = 0
    for _ in range(180):
        time.sleep(3)
        rc, log, _ = run(["journalctl", "-u", unit, "--no-pager", "-o", "cat", "-n", "200", "--since", "-15min"], timeout=10)
        lines = log.splitlines()
        for ln in lines[seen:]:
            emit(ln)
        seen = len(lines)
        if unit_active(unit) not in ("activating", "active", "deactivating"):
            break
    info = weather_info()
    ok = bool(info.get("has_data"))
    emit("done" if ok else "no data after the run (uplink down?)")
    return {"ok": ok, "stamp": (info.get("summary") or {}).get("stamp")}


def system_power(action):
    if action not in ("reboot", "poweroff"):
        return {"ok": False, "error": "bad action"}
    threading.Timer(1.5, lambda: run(["systemctl", action], timeout=10)).start()
    return {"ok": True}


def overview():
    net = net_info()
    bt = bt_info()
    gps = gps_info()
    radio = radio_info()
    st = storage_info()
    svc = services_info()
    wifi_dev = next((d for d in net["devices"] if d["type"] == "wifi"), None)
    eth_dev = next((d for d in net["devices"] if d["type"] == "ethernet"), None)
    return {
        "host": host_info(),
        "net": net,
        "tiles": {
            "wifi": {"state": "on" if wifi_dev and wifi_dev["state"] == "connected" else "off",
                     "detail": (wifi_dev or {}).get("connection") or ("off" if not net["wifi_enabled"] else "not connected")},
            "ethernet": {"state": "on" if eth_dev and eth_dev["state"] == "connected" else "off",
                         "detail": (eth_dev or {}).get("ip") or "unplugged"},
            "bluetooth": {"state": "on" if bt["powered"] else "off",
                          "detail": f"{sum(1 for d in bt['paired'] if d['connected'])} connected" if bt["powered"] else "off"},
            "radio": {"state": "on" if radio["present"] and radio["rnsd"] == "active" else ("warn" if radio["rnsd"] == "active" else "off"),
                      "detail": "RNode online" if radio["present"] else "no RNode on USB"},
            "gps": {"state": "on" if gps["mode"] >= 2 else ("warn" if gps["gpsd"] == "active" else "off"),
                    "detail": f"{'3D' if gps['mode'] == 3 else '2D'} fix, {gps.get('sats_used') or 0} sats" if gps["mode"] >= 2
                              else (f"no fix, {gps.get('sats_seen') or 0} sats seen" if gps["gpsd"] == "active" else "gpsd off")},
            "storage": {"state": "on" if not st["on_sd"] else "warn",
                        "detail": "media drive mounted" if not st["on_sd"] else "media on SD card"},
            "services": {"state": "on" if all(u["active"] == "active" for u in svc["units"] if u["unit"] in ("rnsd", "mesher", "docker")) else "warn",
                         "detail": f"{sum(1 for u in svc['units'] if u['active'] == 'active')}/{len(svc['units'])} running"},
            "network": (lambda up: {"state": "on" if len(up) == 4 else ("warn" if up else "off"),
                                    "detail": (" ".join(up) + " up") if up else "no links"})(
                [k for k, ok in (("P", bool(wifi_dev and wifi_dev["state"] == "connected" or eth_dev and eth_dev["state"] == "connected")),
                                 ("A", any(i.get("type") == "AutoInterface" and i.get("status") == "up" for i in radio.get("interfaces") or [])),
                                 ("C", any(i.get("type") == "RNodeInterface" and i.get("status") == "up" for i in radio.get("interfaces") or [])),
                                 ("E", radio["receiver"] == "active")) if ok]),
            "weather": (lambda w: {"state": "off" if not w["has_data"] else ("warn" if w["stale"] else "on"),
                                   "detail": (f"{w['age_minutes'] // 60} h old" if w["has_data"] and w["age_minutes"] is not None and w["age_minutes"] >= 60
                                              else (f"{w['age_minutes']} min old" if w["has_data"] and w["age_minutes"] is not None else "no download yet"))})(weather_info()),
            "messages": (lambda mi: {"state": "off" if mi.get("error") else ("on" if mi["today_in"] or mi["today_out"] else "warn"),
                                     "detail": "Mesher off" if mi.get("error") else f"{mi['today_in']} in, {mi['today_out']} out today"})(messages_info(50)),
            "traffic": (lambda t: {"state": "off" if t.get("error") else ("on" if (t.get("totals") or {}).get("lora_nodes") else "warn"),
                                   "detail": "Mesher off" if t.get("error") else
                                   f"{(t.get('totals') or {}).get('lora_nodes', 0)} on LoRa, {(t.get('totals') or {}).get('nodes', 0)} heard (1 h)"})(
                mesher_get("/api/v1/traffic?window=3600&bucket=900")),
            "safety": safety_tile(),
            "mesh": {"state": "on" if radio["mesher"] == "active" else "off",
                     "detail": f"{(radio.get('mesher_status') or {}).get('counts', {}).get('peers', 0)} peers, "
                               f"{(radio.get('mesher_status') or {}).get('counts', {}).get('beacons', 0)} beacons" if radio.get("mesher_status") else "Mesher off"},
        },
        "links": CONFIG["links"],
        "lxmf": (radio.get("mesher_status") or {}).get("lxmf_address") or "",
        "ratspeak_card": radio.get("ratspeak_card") or "",
    }


# ----------------------------------------------------------------- server --

# -- the Manuals page: big icon tiles, one per document, easy to hit on a phone ------------------

MANUAL_KINDS = {   # kind -> (label, tile colour, icon key)
    "guide": ("Guide", "#1d7a3f", "guide"),
    "folder": ("Folder", "#4f5d52", "folder"),
    "pdf": ("PDF", "#b5452b", "doc"),
    "epub": ("Book", "#a86a06", "book"),
    "text": ("Text", "#0a7f9b", "lines"),
    "page": ("Page", "#1d6a8a", "globe"),
    "image": ("Image", "#6c3fb5", "image"),
    "other": ("File", "#4f5d52", "doc"),
}
MANUAL_ICONS = {   # 24x24 stroke icons, drawn in currentColor
    "guide": '<path d="M2 5.5C4.5 4 8 4 12 6c4-2 7.5-2 10-.5V19c-2.5-1.5-6-1.5-10 .5-4-2-7.5-2-10-.5Z"/><path d="M12 6v13.5"/>',
    "folder": '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2.5h8.5A1.5 1.5 0 0 1 21 9v9.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5Z"/>',
    "doc": '<path d="M6 2.5h8.5L19 7v13.5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-17a1 1 0 0 1 1-1Z"/><path d="M14 2.5V7h5M8.5 12h7M8.5 15.5h7M8.5 19h4"/>',
    "book": '<path d="M5 4.5A2 2 0 0 1 7 2.5h12v16H7a2 2 0 0 0-2 2Z"/><path d="M5 20.5a2 2 0 0 0 2 1h12v-3M9 7h6"/>',
    "lines": '<path d="M4 5h16M4 9.5h16M4 14h16M4 18.5h10"/>',
    "globe": '<circle cx="12" cy="12" r="9.5"/><path d="M2.5 12h19M12 2.5c3 3 3 16 0 19M12 2.5c-3 3-3 16 0 19"/>',
    "image": '<rect x="3" y="4" width="18" height="16" rx="1.5"/><circle cx="8.5" cy="9.5" r="1.8"/><path d="m3.5 18 5.5-5.5 4 4 3-3 4.5 4.5"/>',
}


def _manual_kind(path, name):
    if os.path.isdir(path):
        return "guide" if os.path.isfile(os.path.join(path, "index.html")) else "folder"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return {"pdf": "pdf", "epub": "epub", "txt": "text", "md": "text", "html": "page", "htm": "page",
            "png": "image", "jpg": "image", "jpeg": "image", "svg": "image", "webp": "image"}.get(ext, "other")


def _manual_title(path, name, kind):
    """A readable title: an HTML page's own <title> (up to the first ' · ' or ' | '), else the file name tidied."""
    page = os.path.join(path, "index.html") if kind == "guide" else (path if kind == "page" else None)
    if page:
        try:
            with open(page, encoding="utf-8", errors="replace") as fh:
                m = re.search(r"<title>([^<]{1,120})", fh.read(4096), re.I)
            if m:
                return re.split(r"\s+[·|]\s+", m.group(1).strip())[0]
        except OSError:
            pass
    base = name if os.path.isdir(path) or "." not in name else name.rsplit(".", 1)[0]
    base = re.sub(r"[-_]+", " ", base).strip()
    return base[:1].upper() + base[1:] if base else name


def _human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0


def manuals_page(root, full):
    """The /manuals/ folder as icon tiles. Names come from files people drop in, so all text is escaped."""
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    rel = os.path.relpath(full, root)
    rel = "" if rel == "." else rel
    try:
        names = sorted(n for n in os.listdir(full) if not n.startswith(".") and n not in ("README.txt", "index.html"))
    except OSError:
        names = []
    entries = []
    for n in names:
        p = os.path.join(full, n)
        kind = _manual_kind(p, n)
        href = urllib.parse.quote(n) + ("/" if os.path.isdir(p) else "")
        try:
            meta = MANUAL_KINDS[kind][0] + ("" if os.path.isdir(p) else " · " + _human_size(os.path.getsize(p)))
        except OSError:
            meta = MANUAL_KINDS[kind][0]
        order = {"guide": 0, "folder": 1}.get(kind, 2)
        entries.append((order, _manual_title(p, n, kind).lower(), kind, _manual_title(p, n, kind), href, meta))
    entries.sort()
    tiles = "".join(
        f'<a class="tile" style="--c:{MANUAL_KINDS[k][1]}" href="{esc(h)}">'
        f'<svg viewBox="0 0 24 24" aria-hidden="true">{MANUAL_ICONS[MANUAL_KINDS[k][2]]}</svg>'
        f'<b>{esc(t)}</b><span>{esc(m)}</span></a>'
        for _, _, k, t, h, m in entries)
    crumbs = '<a href="/manuals/">Manuals</a>' + "".join(
        f' / <a href="/manuals/{esc(urllib.parse.quote("/".join(rel.split(os.sep)[:i + 1])))}/">{esc(part)}</a>'
        for i, part in enumerate(rel.split(os.sep)) if rel)
    readme = '<a href="/manuals/README.txt">How to add documents</a> · ' if not rel and os.path.isfile(os.path.join(root, "README.txt")) else ""
    empty = '<p class="empty">Nothing here yet. Put PDFs, EPUBs, text files or pictures in this folder over the file share.</p>'
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{'Manuals' if not rel else esc(os.path.basename(rel)) + ' · Manuals'}</title><style>"
        "*{box-sizing:border-box}html,body{margin:0;background:#f3eee2;color:#12211a;"
        "font:17px/1.4 -apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}"
        ".top{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-bottom:2px solid #1d7a3f}"
        ".top b{font-size:18px}.top small{display:block;color:#5d6b61;font-size:13px}"
        ".top a{display:inline-flex;align-items:center;min-height:44px;padding:0 14px;border:1px solid #d6cfbd;border-radius:10px;"
        "background:#fbf8f0;color:#12211a;text-decoration:none;font-weight:700;font-size:15px;white-space:nowrap}"
        ".wrap{max-width:980px;margin:0 auto;padding:16px}h1{font-size:28px;margin:6px 0 2px}"
        ".crumbs{color:#5d6b61;font-size:15px;margin:0 0 16px}.crumbs a{color:#0a7f9b}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}"
        ".tile{aspect-ratio:1;display:flex;flex-direction:column;justify-content:flex-end;gap:4px;padding:14px;border-radius:16px;"
        "background:var(--c);color:#fff;text-decoration:none;position:relative;overflow:hidden;"
        "box-shadow:0 1px 2px rgba(0,0,0,.18);transition:transform .08s}"
        ".tile:active{transform:scale(.97)}.tile:focus-visible{outline:3px solid #0a97b7;outline-offset:3px}"
        ".tile svg{position:absolute;top:14px;left:14px;width:44px;height:44px;fill:none;stroke:currentColor;stroke-width:1.6;"
        "stroke-linecap:round;stroke-linejoin:round;opacity:.95}"
        ".tile b{font-size:17px;line-height:1.2;overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}"
        ".tile span{font-size:13px;opacity:.85}"
        ".empty{padding:24px;border:2px dashed #d6cfbd;border-radius:14px;color:#5d6b61}"
        ".foot{margin:22px 0 8px;color:#5d6b61;font-size:14px}.foot a{color:#0a7f9b}"
        "@media(max-width:380px){.grid{gap:10px}.tile{padding:12px}.tile b{font-size:16px}.tile svg{width:38px;height:38px}}"
        "@media(prefers-color-scheme:dark){html,body{background:#000;color:#d9f2dd}.top{border-color:#2ee36a}"
        ".top small,.crumbs,.foot,.empty{color:#8fa596}.top a{background:#0d1410;border-color:#1f2b23;color:#d9f2dd}"
        ".tile{background:#0d1410;color:var(--c);border:1px solid var(--c);box-shadow:none;filter:brightness(1.6) saturate(1.2)}"
        ".tile b{color:#e9f7ea}.crumbs a,.foot a{color:#27e4ff}.empty{border-color:#1f2b23}}"
        "</style></head><body>"
        "<div class=top><span><b>BaseStation</b><small>Manuals on this node · no login, no internet</small></span>"
        "<a href='/'>Command Center</a></div><div class=wrap>"
        f"<h1>{'Manuals' if not rel else esc(os.path.basename(rel))}</h1>"
        f"{'<p class=crumbs>' + crumbs + '</p>' if rel else '<p class=crumbs>Tap a square to open it.</p>'}"
        f"<div class=grid>{tiles}</div>{'' if tiles else empty}"
        f"<p class=foot>{readme}Stored on the SD card at /srv/local/manuals, so they open even with the media drive unplugged.</p>"
        "</div></body></html>")


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "BaseStationConsole/" + VERSION

    def log_message(self, fmt, *args):  # quiet unless asked
        if os.environ.get("CONSOLE_DEBUG"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # helpers
    def _json(self, obj, status=200, headers=()):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send(self, body, ctype, headers=()):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _token(self):
        raw = self.headers.get("Cookie", "")
        try:
            jar = http.cookies.SimpleCookie(raw)
            return jar["sess"].value if "sess" in jar else ""
        except http.cookies.CookieError:
            return ""

    def _authed(self):
        return valid_session(self._token())

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 65536:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def _manuals(self, path):
        """The emergency manuals, readable with no login: they must be reachable
        when everything else is down. Read-only. Folders show as a grid of icon tiles
        (manuals_page); a folder with its own index.html opens that page instead."""
        root = os.path.realpath(os.path.join(CONFIG["local_root"], "manuals"))
        rel = urllib.request.unquote(path[len("/manuals/"):])
        full = os.path.realpath(os.path.join(root, rel))
        if (full == root or full.startswith(root + os.sep)) and os.path.isdir(full):
            if not path.endswith("/"):            # relative links inside need the slash
                self.send_response(301)
                self.send_header("Location", path + "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if full != root and os.path.isfile(os.path.join(full, "index.html")):
                return self._public(root, "/manuals/", path + "index.html", "Emergency manuals")
            body = manuals_page(root, full).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
            return
        return self._public(root, "/manuals/", path, "Emergency manuals")

    def _weather(self, path):
        """The weather downloads (map tiles, GOES still, reports), read-only and public: the map page needs them with no login."""
        return self._public(CONFIG["weather_root"], "/weather/", path, "Weather downloads")

    def _public(self, root, prefix, path, title):
        root = os.path.realpath(root)
        rel = urllib.request.unquote(path[len(prefix):])
        full = os.path.realpath(os.path.join(root, rel))
        if not (full == root or full.startswith(root + os.sep)):
            self.send_error(404)
            return
        if os.path.isdir(full):
            try:
                names = sorted(n for n in os.listdir(full) if not n.startswith("."))
            except OSError:
                names = []
            items = "".join(f'<li><a href="{h}{"/" if os.path.isdir(os.path.join(full, n)) else ""}">{h}</a></li>'
                            for n in names for h in [n.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")])
            body = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                    "<title>Manuals</title><style>body{font:18px -apple-system,system-ui,sans-serif;background:#f3eee2;color:#12211a;margin:0;padding:20px}"
                    "h1{font-size:26px}li{margin:10px 0}a{color:#0a97b7;font-size:20px}</style>"
                    f"<h1>{title}</h1><p>{rel or '/'}</p><ul>{items or '<li>empty</li>'}</ul>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if not os.path.isfile(full):
            self.send_error(404)
            return
        ext = full.rsplit(".", 1)[-1].lower()
        ctype = {"pdf": "application/pdf", "txt": "text/plain; charset=utf-8", "md": "text/plain; charset=utf-8", "html": "text/html; charset=utf-8",
                 "svg": "image/svg+xml", "css": "text/css", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                 "json": "application/json", "epub": "application/epub+zip"}.get(ext, "application/octet-stream")
        size = os.path.getsize(full)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        with open(full, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def _static(self, path):
        if path == "/":
            path = "/index.html"
        if path == "/manuals":
            path = "/manuals/"
        if path.startswith("/manuals/"):
            return self._manuals(path)
        if path == "/weather":
            path = "/weather/"
        if path.startswith("/weather/"):
            return self._weather(path)
        safe = os.path.normpath(path).lstrip("/")
        full = os.path.join(WEB_DIR, safe)
        if not full.startswith(WEB_DIR) or not os.path.isfile(full):
            self.send_error(404)
            return
        ctype = {"html": "text/html; charset=utf-8", "js": "application/javascript", "css": "text/css",
                 "svg": "image/svg+xml", "png": "image/png", "json": "application/json",
                 "webmanifest": "application/manifest+json"}.get(full.rsplit(".", 1)[-1], "application/octet-stream")
        with open(full, "rb") as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    # routes
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if not path.startswith("/api/"):
            return self._static(path)
        if path == "/api/session":
            return self._json({"authed": self._authed(), "version": VERSION, "hostname": host_info()["hostname"] if self._authed() else ""})
        query = {}
        if "?" in self.path:
            for kv in self.path.split("?", 1)[1].split("&"):
                k, _, v = kv.partition("=")
                query[k] = urllib.request.unquote(v)
        # Route links are public like the map itself: anyone who can see the node on the map may route to it.
        if path == "/api/route":
            return self._json(route_info())
        if path == "/api/route/qr.svg":
            info = route_info()
            app = query.get("app", "google")
            svg = make_qr(info["links"][app]) if info.get("ok") and app in ROUTE_APPS else None
            if not svg:
                return self._json({"error": "no position yet, unknown app, or qrcode missing"}, 400)
            return self._send(svg.encode(), "image/svg+xml")
        if not self._authed():
            return self._json({"error": "login required"}, 401)
        try:
            if path == "/api/pins":
                return self._json(pins_info())
            if path == "/api/pins/qr.svg":
                pin = next((p for p in pins_info()["pins"] if p["id"] == query.get("id")), None)
                app = query.get("app", "google")
                svg = make_qr(pin["links"][app]) if pin and app in ROUTE_APPS else None
                if not svg:
                    return self._json({"error": "no such pin or app"}, 400)
                return self._send(svg.encode(), "image/svg+xml")
            if path == "/api/track":
                return self._json(track_status(coords=query.get("coords") == "1"))
            if path == "/api/track/file":
                name = query.get("name", "")
                full = os.path.join(CONFIG["tracks_root"], name)
                if not TRACK_FILE_RE.match(name) or not os.path.isfile(full):
                    return self._json({"error": "no such track"}, 404)
                with open(full, "rb") as fh:
                    data = fh.read()
                return self._send(data, "application/vnd.google-earth.kml+xml",
                                  [("Content-Disposition", f'attachment; filename="{name}"')])
            if path == "/api/overview":
                return self._json(overview())
            if path == "/api/wifi":
                return self._json(wifi_scan(rescan=query.get("rescan", "1") == "1"))
            if path == "/api/bluetooth":
                return self._json(bt_info())
            if path == "/api/bluetooth/scan":
                return self._json(bt_scan())
            if path == "/api/gps":
                g = gps_info()
                g["last_fix"] = dict(LAST_FIX)
                return self._json(g)
            if path == "/api/radio":
                return self._json(radio_info())
            if path == "/api/network":
                return self._json(network_info())
            if path == "/api/weather":
                return self._json(weather_info())
            if path == "/api/messages":
                return self._json(messages_info(int(query.get("limit", "50"))))
            if path == "/api/safety":
                return self._json(safety_info())
            if path == "/api/uplink":
                return self._json(uplink_info())
            if path == "/api/traffic":
                return self._json(traffic_info(int(query.get("window", "86400") or 86400), query.get("bucket") or None))
            if path == "/api/services":
                return self._json(services_info())
            if path == "/api/log":
                return self._json(unit_log(query.get("name", ""), int(query.get("lines", "60"))))
            if path == "/api/storage":
                return self._json(storage_info())
            if path == "/api/qr.svg":
                svg = qr_svg(query.get("text", ""))
                if not svg:
                    return self._json({"error": "cannot make that QR (is qrcode installed in the venv?)"}, 400)
                return self._send(svg.encode(), "image/svg+xml")
            if path.startswith("/api/job/"):
                j = job_get(path.rsplit("/", 1)[1])
                return self._json(j if j else {"error": "no such job"}, 200 if j else 404)
        except Exception as e:  # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if self.headers.get("X-Console") != "1":
            return self._json({"error": "missing X-Console header"}, 403)
        body = self._body()
        if path == "/api/login":
            if check_password(str(body.get("password", ""))):
                token = new_session()
                cookie = f"sess={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={int(float(CONFIG.get('session_hours', 24)) * 3600)}"
                return self._json({"ok": True}, headers=[("Set-Cookie", cookie)])
            time.sleep(1)
            return self._json({"ok": False, "error": "wrong password"}, 401)
        if not self._authed():
            return self._json({"error": "login required"}, 401)
        if path == "/api/logout":
            with SESSIONS_LOCK:
                SESSIONS.pop(self._token(), None)
            return self._json({"ok": True}, headers=[("Set-Cookie", "sess=; Path=/; Max-Age=0")])
        try:
            if path == "/api/wifi/connect":
                return self._json(wifi_connect(str(body.get("ssid", "")), str(body.get("password", ""))))
            if path == "/api/wifi/forget":
                return self._json(wifi_forget(str(body.get("name", ""))))
            if path == "/api/wifi/radio":
                return self._json(wifi_radio(bool(body.get("on"))))
            if path == "/api/bluetooth/power":
                return self._json(bt_power(bool(body.get("on"))))
            if path == "/api/bluetooth/pair":
                mac = str(body.get("mac", ""))
                if not MAC_RE.match(mac):
                    return self._json({"ok": False, "error": "bad address"}, 400)
                return self._json({"ok": True, "job": job_start(bt_pair_job, mac)})
            if path.startswith("/api/job/") and path.endswith("/input"):
                jid = path.split("/")[3]
                val = str(body.get("value", "")).strip()
                if not re.fullmatch(r"[0-9]{4,6}", val):
                    return self._json({"ok": False, "error": "PIN must be 4 to 6 digits"}, 400)
                with JOBS_LOCK:
                    j = JOBS.get(jid)
                    if not j or j["done"] or not j["waiting"]:
                        return self._json({"ok": False, "error": "that job is not waiting for input"}, 400)
                    j["input"] = val
                return self._json({"ok": True})
            if path == "/api/bluetooth/action":
                return self._json(bt_simple(str(body.get("action", "")), str(body.get("mac", ""))))
            if path == "/api/radio/settings":
                settings = body.get("settings") or {}
                if not isinstance(settings, dict):
                    return self._json({"ok": False, "error": "bad settings"}, 400)
                return self._json({"ok": True, "job": job_start(radio_settings_job, settings)})
            if path == "/api/service":
                return self._json(service_action(str(body.get("kind", "")), str(body.get("name", "")), str(body.get("action", ""))))
            if path == "/api/storage/adopt":
                dev = str(body.get("device", ""))
                if not DEV_RE.match(dev):
                    return self._json({"ok": False, "error": "bad device"}, 400)
                return self._json({"ok": True, "job": job_start(storage_adopt_job, dev)})
            if path == "/api/password":
                st, out = change_password(body.get("current"), body.get("new"))
                return self._json(out, st)
            if path == "/api/messages/send":
                st, out = message_send(body.get("to"), body.get("content"), body.get("title", ""))
                return self._json(out, st)
            if path == "/api/pins/save":
                st, out = pin_save(body.get("pin"))
                return self._json(out, st)
            if path == "/api/pins/delete":
                st, out = pin_delete(str(body.get("id", "")))
                return self._json(out, st)
            if path == "/api/pins/palette":
                st, out = pin_palette(body.get("emoji"))
                return self._json(out, st)
            if path == "/api/track/start":
                st, out = track_start(str(body.get("name", "")))
                return self._json(out, st)
            if path == "/api/track/stop":
                st, out = track_stop()
                return self._json(out, st)
            if path == "/api/track/delete":
                st, out = track_delete(str(body.get("file", "")))
                return self._json(out, st)
            if path == "/api/safety/rollcall":
                st, out = mesher_post("/api/v1/ext/safety/rollcall", {"stop": True} if body.get("stop") else
                                      {"minutes": max(5, min(1440, int(body.get("minutes") or 60)))})
                return self._json({"ok": st == 200, **(out if isinstance(out, dict) else {})}, st or 502)
            if path == "/api/safety/settings":
                st, out = safety_settings(body.get("settings"))
                return self._json(out, st)
            if path == "/api/safety/test":
                st, out = mesher_post("/api/v1/ext/safety/test", {"kind": "test"})
                return self._json({"ok": st == 200, **(out if isinstance(out, dict) else {})}, st or 502)
            if path == "/api/uplink/run":   # a pass can take hours (maps): start it and return
                rc, out, err = run(["systemctl", "start", "--no-block", "basestation-uplink.service"], timeout=20)
                return self._json({"ok": rc == 0, "error": (err or out).strip()[:200] if rc else ""})
            if path == "/api/weather/run":
                return self._json({"ok": True, "job": job_start(weather_run_job)})
            if path == "/api/system/power":
                return self._json(system_power(str(body.get("action", ""))))
        except Exception as e:  # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
        return self._json({"error": "not found"}, 404)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def set_password(path, password):
    """Store the password in the settings file. The file holds only overrides: copying the
    defaults into it (as this did up to 0.6.1) froze every default and hid later changes."""
    try:
        with open(path) as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        cfg = {}
    cfg = {k: v for k, v in cfg.items() if k not in DEFAULTS or v != DEFAULTS[k]}
    cfg["salt"] = secrets.token_hex(8)
    cfg["password_sha256"] = hash_password(cfg["salt"], password)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(cfg, fh, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def main(argv):
    global CONFIG
    if len(argv) >= 2 and argv[1] == "set-password":
        pw = argv[2] if len(argv) > 2 else sys.stdin.readline().rstrip("\n")
        if len(pw) < 8:
            sys.exit("password must be at least 8 characters")
        set_password(CONFIG_PATH, pw)
        print(f"password stored in {CONFIG_PATH}")
        return
    CONFIG = load_config()
    if not CONFIG.get("password_sha256"):
        sys.exit(f"no password set: run `{argv[0]} set-password`")
    srv = Server((CONFIG["host"], int(CONFIG["port"])), Handler)
    threading.Thread(target=position_loop, daemon=True).start()
    threading.Thread(target=peers_loop, daemon=True).start()
    print(f"BaseStation Console {VERSION} on http://{CONFIG['host']}:{CONFIG['port']}/", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main(sys.argv)
