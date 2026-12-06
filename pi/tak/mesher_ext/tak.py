"""Mesher extension: TAK interop. Puts the node, the BaseStation beacons and Sideband positions on
ATAK / iTAK / WinTAK maps as Cursor-on-Target, and takes TAK users' positions back.

Installed by pi/tak/install.sh into Mesher's home (/var/lib/mesher/extensions/tak.py) and enabled in
[extensions] enabled. Two ways in for TAK clients on the node's networks (house Wi-Fi, HaLow):
  - SA multicast 239.2.3.1:6969 (ATAK's default "Mesh SA"): nothing to set up on the phone.
  - a plain TCP CoT stream on port 8087: in ATAK add a server <node ip>:8087, protocol TCP
    (iTAK: the same, no TLS). Use this where multicast does not pass.
What goes out, every [tak] interval_s (default 30) and right after a new fix:
  the node itself (blue, "BaseStation Pi"), each beacon with a fix (Node001...), each Sideband peer
  that shared a location in the last max_age_hours, and an emergency marker (b-a-o-tbl) for every
  roster member whose check-in state is SOS (safety extension).
What comes back: TAK users' own position reports (from either path); they show on
GET /api/v1/ext/tak/contacts, are relayed to the other TCP clients, and go through the safety
extension's geofences as "tak:<callsign>".
Settings ([tak], all optional): multicast (true), group, port, tcp_port (8087, 0 = off),
interfaces (["wlan0", "eth0"]), interval_s, max_age_hours, team ("Cyan"), node_json.
"""
from __future__ import annotations

import datetime as dt
import fcntl
import json
import socket
import struct
import threading
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from mesher.extensions.base import Extension as Base

NODE_JSON = "/opt/meshpi/state/maps/viewer/node.json"
UNKNOWN = "9999999.0"


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def cot(uid: str, cot_type: str, lat: float, lon: float, callsign: str, when: float, stale_s: float,
        remarks: str = "", team: str = "Cyan", role: str = "Team Member", hae=None, speed=None, course=None,
        how: str = "m-g", now: float | None = None) -> bytes:
    now = now or time.time()
    track = ""
    if speed is not None or course is not None:
        track = f'<track speed="{float(speed or 0):.2f}" course="{float(course or 0):.1f}"/>'
    xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<event version="2.0" uid={quoteattr(uid)} type={quoteattr(cot_type)} how="{how}" '
           f'time="{iso(when)}" start="{iso(now)}" stale="{iso(now + stale_s)}">'
           f'<point lat="{lat:.7f}" lon="{lon:.7f}" hae="{UNKNOWN if hae is None else f"{float(hae):.1f}"}" '
           f'ce="{UNKNOWN}" le="{UNKNOWN}"/>'
           f'<detail><contact callsign={quoteattr(callsign)}/><__group name={quoteattr(team)} role={quoteattr(role)}/>'
           f'{track}<remarks>{ET_escape(remarks)}</remarks><precisionlocation altsrc="GPS" geopointsrc="GPS"/></detail></event>')
    return xml.encode("utf-8")


def ET_escape(text: str) -> str:
    return str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def parse_cot(data: bytes) -> dict | None:
    """One CoT event -> {"uid", "type", "lat", "lon", "callsign", "stale"} or None."""
    try:
        ev = ET.fromstring(data.decode("utf-8", "replace").strip())
    except ET.ParseError:
        return None
    if ev.tag != "event":
        return None
    pt = ev.find("point")
    if pt is None:
        return None
    try:
        lat, lon = float(pt.get("lat")), float(pt.get("lon"))
    except (TypeError, ValueError):
        return None
    contact = ev.find("detail/contact")
    return {"uid": ev.get("uid") or "", "type": ev.get("type") or "", "lat": lat, "lon": lon,
            "callsign": (contact.get("callsign") if contact is not None else "") or ev.get("uid") or "",
            "stale": ev.get("stale") or ""}


def split_events(buf: bytes) -> tuple[list[bytes], bytes]:
    """Cut a TCP byte stream into whole <event>...</event> documents; return (events, rest)."""
    out = []
    while True:
        end = buf.find(b"</event>")
        if end < 0:
            return out, buf[-65536:]
        start = buf.rfind(b"<?xml", 0, end)
        if start < 0:
            start = buf.find(b"<event")
        out.append(buf[max(0, start):end + 8])
        buf = buf[end + 8:]


def iface_ipv4(name: str) -> str | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        packed = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))   # SIOCGIFADDR
        return socket.inet_ntoa(packed[20:24])
    except OSError:
        return None
    finally:
        s.close()


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, ValueError):
        return {}


class Extension(Base):
    name = "tak"
    description = "TAK interop: node, beacons and Sideband positions to ATAK/iTAK; TAK users back"

    def setup(self, ctx):
        self.ctx = ctx
        g = lambda k, d: d if ctx.cfg.get(f"tak.{k}") is None else ctx.cfg.get(f"tak.{k}")
        self.multicast = bool(g("multicast", True))
        self.group, self.port = str(g("group", "239.2.3.1")), int(g("port", 6969))
        self.tcp_port = int(g("tcp_port", 8087))
        self.ifaces = list(g("interfaces", ["wlan0", "eth0"]))
        self.interval = max(5.0, float(g("interval_s", 30)))
        self.max_age = float(g("max_age_hours", 24)) * 3600
        self.team = str(g("team", "Cyan"))
        self.node_json = str(g("node_json", NODE_JSON))
        self.contacts: dict[str, dict] = {}
        self.clients: list[socket.socket] = []
        self.lock = threading.Lock()
        self.sent = 0
        self._stop = threading.Event()
        self._kick = threading.Event()
        self.server = None
        if self.tcp_port:
            try:
                self.server = socket.create_server(("0.0.0.0", self.tcp_port), reuse_port=False)
                self.server.settimeout(1.0)
                threading.Thread(target=self._accept, name="tak-accept", daemon=True).start()
            except OSError as exc:
                ctx.log(f"tak: TCP port {self.tcp_port} unavailable: {exc}")
        if self.multicast:
            threading.Thread(target=self._listen_multicast, name="tak-mcast-in", daemon=True).start()
        if not ctx.cfg.get("tak.no_worker"):
            threading.Thread(target=self._run, name="tak", daemon=True).start()

    def teardown(self):
        self._stop.set()
        if self.server:
            self.server.close()
        with self.lock:
            for c in self.clients:
                c.close()

    # -- what we publish -------------------------------------------------------------------------

    def _safety(self):
        for loaded in self.ctx.services.get("extensions") or []:
            if getattr(loaded, "name", "") == "safety" and getattr(loaded, "instance", None) is not None:
                return loaded.instance
        return None

    def events(self, now=None) -> list[bytes]:
        now = now or time.time()
        core, store, out = self.ctx.core, self.ctx.store, []
        addr = getattr(core, "lxmf_address", "") or "node"
        node = read_json(self.node_json)
        if isinstance(node.get("lat"), (int, float)) and isinstance(node.get("lon"), (int, float)):
            current = node.get("fix") and not node.get("stale")
            out.append(cot(f"basestation-{addr[:8]}", "a-f-G-U-C-I", node["lat"], node["lon"],
                           getattr(core, "display_name", "BaseStation"), float(node.get("updated") or now), 600,
                           f"BaseStation node. LXMF {addr}." + ("" if current else " Last known fix."),
                           team="Blue", role="HQ", hae=node.get("alt"), now=now))
        names = {}
        safety = self._safety()
        if safety is not None:
            names = safety.conf.get("beacon_names") or {}
        for b in store.latest_beacons():
            if not b.get("fix") or b.get("lat") is None or now - float(b["received"]) > self.max_age:
                continue
            nid = str(b["node_id"])
            batt = f", battery {b['battery_percent']}%" if b.get("battery_percent") not in (None, 255) else ""
            stale = max(600.0, 3 * float(b.get("interval_s") or 60))
            out.append(cot(f"basestation-beacon-{nid}", "a-f-G-U-C", b["lat"], b["lon"], names.get(nid) or f"Node{nid}",
                           float(b.get("utc") or b["received"]), stale, f"BaseStation beacon {nid}{batt}",
                           team=self.team, hae=b.get("alt_m"),
                           speed=(b.get("speed_kmh") or 0) / 3.6, course=b.get("course"), now=now))
        peer_names = store.peer_names()
        for p in store.latest_positions():
            if p.get("lat") is None or now - float(p["received"]) > self.max_age:
                continue
            name = peer_names.get(p["peer"]) or p["peer"][:8]
            out.append(cot(f"lxmf-{p['peer']}", "a-f-G-U-C", p["lat"], p["lon"], name, float(p.get("utc") or p["received"]),
                           3600, f"Sideband peer {p['peer']}", team=self.team, hae=p.get("alt_m"),
                           speed=(p.get("speed_kmh") or 0) / 3.6, course=p.get("bearing"), now=now))
        if safety is not None:
            for r in safety.roster():
                if r["state"] == "sos" and r.get("lat") is not None:
                    out.append(cot(f"{r['peer']}-9-1-1", "b-a-o-tbl", r["lat"], r["lon"], f"SOS {r['name']}",
                                   float(r.get("at") or now), 3600, f"SOS: {r.get('note') or 'no details'}",
                                   how="h-e", team="Red", now=now))
        return out

    # -- transport -------------------------------------------------------------------------------

    def broadcast(self, payloads: list[bytes]) -> int:
        sent = 0
        if self.multicast and payloads:
            addrs = [a for a in (iface_ipv4(i) for i in self.ifaces) if a] or [None]
            for local in addrs:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                try:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                    if local:
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local))
                    for p in payloads:
                        s.sendto(p, (self.group, self.port))
                        sent += 1
                except OSError as exc:
                    self.ctx.log(f"tak: multicast via {local or 'default'} failed: {exc}")
                finally:
                    s.close()
        with self.lock:
            clients = list(self.clients)
        for c in clients:
            try:
                for p in payloads:
                    c.sendall(p)
                    sent += 1
            except OSError:
                self._drop(c)
        self.sent += sent
        return sent

    def _drop(self, c):
        with self.lock:
            if c in self.clients:
                self.clients.remove(c)
        try:
            c.close()
        except OSError:
            pass

    def _accept(self):
        while not self._stop.is_set():
            try:
                c, addr = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            c.settimeout(None)
            with self.lock:
                self.clients.append(c)
            self.ctx.log(f"tak: TCP client {addr[0]} connected ({len(self.clients)})")
            threading.Thread(target=self._read_client, args=(c,), daemon=True).start()
            self._kick.set()

    def _read_client(self, c):
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = c.recv(16384)
            except OSError:
                break
            if not chunk:
                break
            events, buf = split_events(buf + chunk)
            for raw in events:
                if self.inbound(raw):
                    with self.lock:
                        others = [o for o in self.clients if o is not c]
                    for o in others:                      # relay TAK users to each other
                        try:
                            o.sendall(raw)
                        except OSError:
                            self._drop(o)
        self._drop(c)

    def _listen_multicast(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("", self.port))
            for local in [a for a in (iface_ipv4(i) for i in self.ifaces) if a] or ["0.0.0.0"]:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(self.group) + socket.inet_aton(local))
            s.settimeout(1.0)
        except OSError as exc:
            self.ctx.log(f"tak: multicast listen failed: {exc}")
            return
        while not self._stop.is_set():
            try:
                data, _ = s.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            self.inbound(data)
        s.close()

    def inbound(self, raw: bytes) -> bool:
        """A CoT from a TAK user. Our own events (uid basestation-*, lxmf-*) are ignored."""
        ev = parse_cot(raw)
        if ev is None or ev["uid"].startswith(("basestation-", "lxmf-")) or ev["uid"].endswith("-9-1-1") \
                or not ev["type"].startswith("a-") or (ev["lat"] == 0 and ev["lon"] == 0):
            return False
        ev["received"] = time.time()
        with self.lock:
            self.contacts[ev["uid"]] = ev
        safety = self._safety()
        if safety is not None:
            try:
                safety.track(f"tak:{ev['callsign']}", ev["lat"], ev["lon"])
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"tak: geofence check failed: {exc}")
        return True

    # -- loop ------------------------------------------------------------------------------------

    def on_event(self, event):
        if event.get("type") in ("beacon.received", "position.received"):
            self._kick.set()

    def tick(self) -> int:
        cutoff = time.time() - 3600
        with self.lock:
            for uid in [u for u, c in self.contacts.items() if c["received"] < cutoff]:
                del self.contacts[uid]
        return self.broadcast(self.events())

    def _run(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"tak: send failed: {exc}")
            self._kick.wait(self.interval)
            self._kick.clear()
            self._stop.wait(2)            # coalesce bursts of beacons

    def routes(self, router):
        @router.get("/ext/tak/contacts", tags=["tak"])
        def tak_contacts():
            """TAK users heard in the last hour, the TCP clients connected and the CoT count sent."""
            with self.lock:
                contacts = sorted(self.contacts.values(), key=lambda c: -c["received"])
                n = len(self.clients)
            return {"contacts": contacts, "tcp_clients": n, "sent": self.sent, "multicast": self.multicast,
                    "group": f"{self.group}:{self.port}", "tcp_port": self.tcp_port}
