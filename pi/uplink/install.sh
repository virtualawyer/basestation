#!/usr/bin/env bash
# Install or update the uplink-window job and switch on Mesher's quake + disaster feeds.
# Run as root from this folder:   sudo bash install.sh
# Idempotent. Job -> /opt/basestation/uplink, timer every 30 min (it only fetches when the internet
# answers). Mesher: usgs_earthquakes + gdacs enabled, posting to the open group "alerts"
# (members join with !join alerts); Mesher restarts only when its config changed.
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
install -d -m 0755 /opt/basestation/uplink /srv/local/uplink
install -m 0755 "$SRC/basestation_uplink.py" /opt/basestation/uplink/basestation_uplink.py
[ -f /etc/basestation/uplink.json ] || { install -d /etc/basestation; echo '{}' > /etc/basestation/uplink.json; }
install -m 0644 "$SRC/basestation-uplink.service" "$SRC/basestation-uplink.timer" /etc/systemd/system/
# First install: the basemap on the card counts as this month's (cut 2026-10-17 from build 20261016),
# so the first pass does not re-download it straight away.
if [ ! -f /srv/local/uplink/state.json ] && [ -f /srv/local/maps/centroamerica.pmtiles ]; then
  python3 - <<'PY'
import json, os
t = os.path.getmtime("/srv/local/maps/centroamerica.pmtiles")
json.dump({"tasks": {"maps": {"ok_at": t, "result": {"build": "20261016", "latest": "20261016", "changed": False}}}},
          open("/srv/local/uplink/state.json", "w"), indent=1)
PY
  chmod 0644 /srv/local/uplink/state.json
fi
systemctl daemon-reload
systemctl enable --now basestation-uplink.timer

rc=0
/opt/mesher/venv/bin/python - /var/lib/mesher <<'PY' || rc=$?
import sys
from mesher import config as c
cfg = c.load(sys.argv[1])
changed = False
for feed, extra in (("usgs_earthquakes", {"min_magnitude": 4.0}), ("gdacs", {})):
    t = cfg.data.setdefault(feed, {})
    want = {"enabled": True, "group": "alerts", **extra}
    for k, v in want.items():
        if t.get(k) != v and not (k == "min_magnitude" and k in t):
            t[k] = v
            changed = True
if changed:
    c.save(cfg)
    print("mesher: usgs_earthquakes + gdacs feeds enabled, group alerts")
    sys.exit(3)
print("mesher: feeds already enabled")
PY
case "$rc" in 0) ;; 3) chown mesher:mesher /var/lib/mesher/config.toml; systemctl restart mesher.service; echo "mesher: restarted" ;;
  *) echo "mesher config update failed ($rc)" >&2; exit "$rc" ;; esac
/opt/mesher/venv/bin/python - <<'PY'
import json, time, urllib.request, urllib.error
key = next((l.split("=", 1)[1].strip() for l in open("/etc/mesher/mesher.env") if l.startswith("MESHER_API_KEY=")), "")
base = "http://127.0.0.1:8777/api/v1/groups"
def call(method, url, body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
for _ in range(45):
    try:
        if call("GET", base) == 200:
            break
    except OSError:
        pass
    time.sleep(2)
else:
    raise SystemExit("mesher API did not come back")
if call("GET", base + "/alerts") == 404:
    call("POST", base, {"id": "alerts", "name": "Alerts", "open": True, "post_policy": "admins",
                        "description": "Quakes (USGS) and disasters (GDACS) near the node, posted when the internet is up"})
print("mesher: group alerts ready (join with !join alerts)")
PY
python3 /opt/basestation/uplink/basestation_uplink.py --check | head -20
echo "uplink job installed: systemctl start basestation-uplink.service runs a pass now"
