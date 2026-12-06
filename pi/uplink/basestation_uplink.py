#!/usr/bin/env python3
"""BaseStation uplink-window job: whenever the internet is up (Starlink / house Wi-Fi), do the
fetching that needs it, each task on its own cadence, and tell the node's helpers what is ready.

Runs as root from basestation-uplink.timer (every 30 min). Stdlib only.
    basestation_uplink.py            one pass: gate, then every task that is due
    basestation_uplink.py --check    print state.json and what is due, fetch nothing
    basestation_uplink.py --force T  run task T now if the uplink is up (system, kiwix, maps)

Tasks (alerts and quakes are NOT here: Mesher's own usgs_earthquakes + gdacs extensions poll
continuously and post to the "alerts" group; this job only covers what needs root or big files):
  system  daily    apt-get update + download (never install) pending upgrades; pip versions of
                   rns/lxmf in Mesher's venv against PyPI. Notice when the set of ready updates changes.
  kiwix   weekly   every ZIM in /srv/media/kiwix: if library.kiwix.org has a newer dated release,
                   download it beside the old one, swap, restart the kiwix container.
  maps    monthly  the Protomaps basemap cut again from the newest daily build into a staging
                   folder (terrain reused, it does not change), swapped in, tile server restarted.
State: /srv/local/uplink/state.json (the console and the pages read it).
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

VERSION = "1.0.0"
DEFAULTS = {
    "root": "/srv/local/uplink",
    "gate_urls": ["https://deb.debian.org/debian/", "https://www.cloudflare.com/cdn-cgi/trace"],
    "every": {"system": 86400, "kiwix": 7 * 86400, "maps": 30 * 86400},
    "kiwix_dir": "/srv/media/kiwix",
    "kiwix_catalog": "https://opds.library.kiwix.org/catalog/v2/entries",
    "maps_dir": "/srv/local/maps",
    "maps_builds": "https://build-metadata.protomaps.dev/builds.json",
    "maps_name": "myarea",   # used only when tiles.json does not name the basemap
    "venv_python": "/opt/mesher/venv/bin/python",
    "pypi": "https://pypi.org/pypi",
    "pip_watch": ["rns", "lxmf"],
    "mesher_api": "http://127.0.0.1:8777/api/v1",
    "mesher_env": "/etc/mesher/mesher.env",
    "timeout": 20,
}
UA = f"BaseStation-uplink/{VERSION}"


def log(msg):
    print(f"uplink: {msg}", flush=True)


def http(url, timeout=20, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def uplink_up(cfg) -> bool:
    for url in cfg["gate_urls"]:
        try:
            http(url, timeout=10, method="HEAD")
            return True
        except Exception:  # noqa: BLE001 -- any failure means "try the next one"
            continue
    return False


def load_state(cfg) -> dict:
    try:
        with open(os.path.join(cfg["root"], "state.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"tasks": {}}


def save_state(cfg, st):
    os.makedirs(cfg["root"], exist_ok=True)
    tmp = os.path.join(cfg["root"], "state.json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1)
    os.chmod(tmp, 0o644)
    os.replace(tmp, os.path.join(cfg["root"], "state.json"))


def due(cfg, st, task, now) -> bool:
    last = (st.get("tasks", {}).get(task) or {}).get("ok_at") or 0
    return now - last >= cfg["every"][task]


def run(cmd, timeout=3600):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


# -- notices ---------------------------------------------------------------------------------------

def notice(cfg, title, text, kind="update"):
    """Through the safety extension (mesh to the helpers; SMS only for kinds in sms_kinds)."""
    try:
        key = next((l.split("=", 1)[1].strip() for l in open(cfg["mesher_env"]) if l.startswith("MESHER_API_KEY=")), "")
        http(cfg["mesher_api"] + "/ext/safety/notice", timeout=10, method="POST",
             data=json.dumps({"kind": kind, "title": title, "text": text}).encode(),
             headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"notice not sent ({exc})")
        return False


# -- system ----------------------------------------------------------------------------------------

def pending_upgrades() -> list[str]:
    out = run(["apt-get", "-s", "-q", "upgrade"], 600).stdout
    return sorted(m.group(1) for m in re.finditer(r"^Inst (\S+)", out, re.M))


def pip_outdated(cfg) -> dict:
    found = {}
    for pkg in cfg["pip_watch"]:
        try:
            have = run([cfg["venv_python"], "-c", f"import importlib.metadata as m; print(m.version('{pkg}'))"], 60).stdout.strip()
            latest = json.loads(http(f"{cfg['pypi']}/{pkg}/json", cfg["timeout"]))["info"]["version"]
            if have and latest and have != latest:
                found[pkg] = {"installed": have, "latest": latest}
        except Exception as exc:  # noqa: BLE001
            log(f"pip check {pkg}: {exc}")
    return found


def task_system(cfg, st) -> dict:
    r = run(["apt-get", "update", "-q"], 1800)
    if r.returncode != 0:
        raise RuntimeError("apt-get update failed: " + r.stderr[-300:])
    pkgs = pending_upgrades()
    if pkgs:
        d = run(["apt-get", "-d", "-y", "-q", "upgrade"], 3600)
        if d.returncode != 0:
            raise RuntimeError("apt download failed: " + d.stderr[-300:])
    pip = pip_outdated(cfg)
    result = {"os_packages": pkgs, "pip": pip}
    digest = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]
    prev = (st.get("tasks", {}).get("system") or {}).get("result", {}).get("digest")
    result["digest"] = digest
    if (pkgs or pip) and digest != prev:
        parts = []
        if pkgs:
            parts.append(f"{len(pkgs)} OS package updates downloaded (install: sudo apt-get upgrade)")
        for k, v in pip.items():
            parts.append(f"{k} {v['latest']} out (have {v['installed']})")
        result["noticed"] = notice(cfg, "Updates ready", "; ".join(parts) + ".")
    return result


# -- kiwix -----------------------------------------------------------------------------------------

ZIM = re.compile(r"^(?P<name>.+)_(?P<date>\d{4}-\d{2})\.zim$")


def newest_zim(cfg, stem) -> tuple[str, str, int] | None:
    """(date, url, bytes) of the newest catalog release of a ZIM series, or None.

    A file is <name>_<flavour>_<YYYY-MM>.zim (flavour optional); the catalog's name has no flavour,
    so ask for the stem, then the stem without its last part, and keep links whose stem matches."""
    best = None
    for name in (stem, stem.rsplit("_", 1)[0]):
        xml = http(f"{cfg['kiwix_catalog']}?name={urllib.request.quote(name)}&count=50", cfg["timeout"])
        for link in ET.fromstring(xml).iter("{http://www.w3.org/2005/Atom}link"):
            href = link.get("href") or ""
            if link.get("type") != "application/x-zim" or not href:
                continue
            url = href[:-6] if href.endswith(".meta4") else href
            m = ZIM.match(os.path.basename(url))
            if m and m.group("name") == stem and (best is None or m.group("date") > best[0]):
                best = (m.group("date"), url, int(link.get("length") or 0))
        if best:
            return best
    return None


def download(url, dest, timeout=60):
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        shutil.copyfileobj(r, fh, 1 << 20)
    if total and os.path.getsize(part) != total:
        os.remove(part)
        raise RuntimeError(f"{os.path.basename(dest)}: short download")
    os.replace(part, dest)


def task_kiwix(cfg, st) -> dict:
    updated, checked = [], 0
    for path in sorted(glob.glob(os.path.join(cfg["kiwix_dir"], "*.zim"))):
        m = ZIM.match(os.path.basename(path))
        if not m:
            continue
        checked += 1
        newest = newest_zim(cfg, m.group("name"))
        if not newest or newest[0] <= m.group("date"):
            continue
        need = newest[2]
        if need and shutil.disk_usage(cfg["kiwix_dir"]).free < need + (1 << 30):
            log(f"{os.path.basename(path)}: no room for the {need >> 20} MB update")
            continue
        dest = os.path.join(cfg["kiwix_dir"], os.path.basename(newest[1]))
        download(newest[1], dest, 120)
        os.remove(path)
        updated.append(os.path.basename(dest))
    if updated:
        run(list(cfg.get("restart_kiwix") or ["docker", "restart", "kiwix"]), 120)
        notice(cfg, "Wiki updated", ", ".join(updated))
    return {"checked": checked, "updated": updated}


# -- maps ------------------------------------------------------------------------------------------

def latest_build(cfg) -> str:
    builds = json.loads(http(cfg["maps_builds"], cfg["timeout"]))
    keys = [re.match(r"(\d{8})", str(b.get("key") if isinstance(b, dict) else b)) for b in builds]
    return max(k.group(1) for k in keys if k)


def task_maps(cfg, st) -> dict:
    build = latest_build(cfg)
    have = (st.get("tasks", {}).get("maps") or {}).get("result", {}).get("build") or "20261016"
    if build <= have:
        return {"build": have, "latest": build, "changed": False}
    live = cfg["maps_dir"]
    try:   # re-cut the same region the last meshpi-maps run recorded
        with open(os.path.join(live, "tiles.json")) as fh:
            tj = json.load(fh)
    except (OSError, ValueError):
        tj = {}
    name = str(tj.get("basemap") or "").rsplit(".pmtiles", 1)[0] or cfg["maps_name"]
    stage_root = os.path.join(os.path.dirname(live), ".maps-next")
    stage = os.path.join(stage_root, "maps")
    shutil.rmtree(stage_root, ignore_errors=True)
    os.makedirs(stage)
    terrain = os.path.join(live, f"{name}-terrain.pmtiles")
    if os.path.exists(terrain):
        os.link(terrain, os.path.join(stage, os.path.basename(terrain)))   # kept, not re-downloaded
    env = dict(os.environ, LOCAL_ROOT=stage_root)
    cmd = list(cfg.get("maps_cmd") or ["/usr/local/sbin/meshpi-maps"]) + ["--build", build, "--name", name]
    if tj.get("bbox"):
        cmd += ["--bbox", ",".join(str(v) for v in tj["bbox"])]
    for key in ("region", "maxzoom"):
        if tj.get(key):
            cmd += ["--" + key, str(tj[key])]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=4 * 3600)
    new = os.path.join(stage, f"{name}.pmtiles")
    if r.returncode != 0 or not os.path.exists(new) or os.path.getsize(new) == 0:
        shutil.rmtree(stage_root, ignore_errors=True)
        raise RuntimeError("meshpi-maps failed: " + (r.stderr or r.stdout)[-300:])
    os.replace(new, os.path.join(live, f"{name}.pmtiles"))
    if os.path.exists(os.path.join(stage, "tiles.json")):
        os.replace(os.path.join(stage, "tiles.json"), os.path.join(live, "tiles.json"))
    shutil.rmtree(stage_root, ignore_errors=True)
    run(list(cfg.get("restart_tiles") or ["systemctl", "restart", "meshpi-tiles.service"]), 120)
    notice(cfg, "Offline map updated", f"Protomaps build {build}")
    return {"build": build, "latest": build, "changed": True}


TASKS = {"system": task_system, "kiwix": task_kiwix, "maps": task_maps}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--force", choices=sorted(TASKS))
    ap.add_argument("--config", default=os.environ.get("UPLINK_CONFIG", "/etc/basestation/uplink.json"))
    a = ap.parse_args(argv)
    cfg = dict(DEFAULTS)
    try:
        with open(a.config, encoding="utf-8") as fh:
            cfg.update(json.load(fh))
    except (OSError, ValueError):
        pass
    now = time.time()
    st = load_state(cfg)
    if a.check:
        print(json.dumps({"state": st, "due": [t for t in TASKS if due(cfg, st, t, now)]}, indent=1))
        return 0
    up = uplink_up(cfg)
    st["uplink"] = {"up": up, "checked": now, "last_up": now if up else (st.get("uplink") or {}).get("last_up")}
    if not up:
        log("no uplink: nothing fetched")
        save_state(cfg, st)
        return 0
    for name, fn in TASKS.items():
        if a.force != name and (a.force or not due(cfg, st, name, now)):
            continue
        rec = st.setdefault("tasks", {}).setdefault(name, {})
        rec["tried_at"] = time.time()
        try:
            rec["result"] = fn(cfg, st)
            rec["ok_at"], rec["error"] = time.time(), None
            log(f"{name}: ok {json.dumps(rec['result'])[:200]}")
        except Exception as exc:  # noqa: BLE001 -- one task failing must not stop the others
            rec["error"] = str(exc)[:300]
            log(f"{name}: FAILED {exc}")
        save_state(cfg, st)
    save_state(cfg, st)
    return 0


if __name__ == "__main__":
    sys.exit(main())
