"""Serve the console on localhost with every system command faked, for
looking at the UI without a Pi:  python3 pi/console/tests/dev_server.py
Password: console-dev-password
"""
import os
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import console as c  # noqa: E402
import test_console as t  # noqa: E402

c.run = t.fake_run
tmp = tempfile.mkdtemp()
cfg = os.path.join(tmp, "console.json")
c.set_password(cfg, "console-dev-password")
c.CONFIG = c.load_config(cfg)
c.CONFIG.update(node_json=os.path.join(tmp, "node.json"), mesher_url="http://127.0.0.1:1",
                mesher_env=os.path.join(tmp, "none"), rnode_device=os.path.join(tmp, "rnode0"))
# Sample roll call / uplink data so the Roll call and Uplink pages have something to show.
import json as _json, time as _time  # noqa: E401,E402
_now = _time.time()
_SAMPLE = {
    "/api/v1/ext/safety/status": {
        "roster": [{"peer": "aa" * 16, "name": "Mojon Brown", "state": "sos", "note": "flooded road at the bridge", "at": _now - 300, "lat": 10.3418, "lon": -120.7886},
                   {"peer": "bb" * 16, "name": "Ana", "state": "need", "note": "insulin for 2 days", "at": _now - 1800, "lat": None, "lon": None},
                   {"peer": "cc" * 16, "name": "Carlos", "state": "waiting", "note": "", "at": None, "lat": None, "lon": None},
                   {"peer": "dd" * 16, "name": "Diego", "state": "ok", "note": "", "at": _now - 600, "lat": 10.35, "lon": -120.78}],
        "rollcall": {"id": 3, "started": _now - 900, "deadline": _now + 2700, "closed": None},
        "zones": [{"id": "camp", "name": "Camp", "lat": 10.3418, "lon": -120.7886, "radius_m": 500, "watch": ["beacons"], "alert": "exit", "enabled": True,
                   "subjects": [{"subject": "beacon:0001", "name": "Node001", "inside": True, "changed": _now - 4000}]}],
        "notices": [{"id": 9, "at": _now - 300, "kind": "sos", "title": "SOS from Mojon Brown", "text": "flooded road at the bridge @10.34180,-120.78860", "mesh": 2, "sms": 1}],
        "settings": {"rollcall_minutes": 60, "notify_peers": ["dd" * 16], "sms_contacts": ["Owner"], "sms_kinds": ["sos", "missing", "geofence"]},
        "sms_ready": True, "notify_to": [{"peer": "dd" * 16, "name": "Diego"}]},
    "/api/v1/peers?limit=200": [{"hash": "dd" * 16, "display_name": "Diego"}, {"hash": "aa" * 16, "display_name": "Mojon Brown"}],
    "/api/v1/extensions": [{"name": n, "loaded": True} for n in ("safety", "tak", "pages")],
    "/api/v1/ext/tak/contacts": {"contacts": [{"callsign": "RESCUE-1", "lat": 10.33, "lon": -120.80, "received": _now - 90}], "tcp_clients": 1,
                                 "sent": 1240, "multicast": True, "group": "239.2.3.1:6969", "tcp_port": 8087},
    "/api/v1/ext/pages/status": {"address": "5e0f1c2d3b4a59687766554433221100", "served": 17},
}
_real_get = c.mesher_get
c.mesher_get = lambda path: _json.loads(_json.dumps(_SAMPLE[path])) if path in _SAMPLE else _real_get(path)
c.CONFIG["uplink_state"] = os.path.join(tmp, "uplink.json")
with open(c.CONFIG["uplink_state"], "w") as _fh:
    _json.dump({"uplink": {"up": True, "checked": _now - 600, "last_up": _now - 600},
                "tasks": {"system": {"ok_at": _now - 3600, "result": {"os_packages": ["libc6", "openssl"], "pip": {"rns": {"installed": "1.5.7", "latest": "1.5.8"}}}},
                          "kiwix": {"ok_at": _now - 86400, "result": {"checked": 0, "updated": []}},
                          "maps": {"tried_at": _now - 600, "error": "meshpi-maps failed: protomaps build not found"}}}, _fh)

port = int(os.environ.get("PORT", "8799"))
srv = c.Server(("127.0.0.1", port), c.Handler)
print(f"dev console on http://127.0.0.1:{port}/  (password: console-dev-password)", flush=True)
threading.Thread(target=c.position_loop, daemon=True).start()
srv.serve_forever()
