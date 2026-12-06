#!/usr/bin/env bash
# Install or update the BaseStation weather job on the Pi. Run as root from this folder:
#     sudo bash install.sh
# Idempotent. Creates /srv/local/weather (owned by the mesher user, group admin),
# installs the script, towns.json and the units, enables the 10-minute timer, and installs the
# !weather Mesher extension (mesher_ext/weather.py) into Mesher's home, enabled in
# [extensions] enabled. Moves members of the old Spanish "clima" group into "weather".
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
install -d -m 0755 /opt/basestation/weather
install -m 0755 "$SRC/basestation_weather.py" /opt/basestation/weather/basestation_weather.py
# Place names for the digest, built from this node's offline map (tools/build_towns.py).
install -m 0644 "$SRC/towns.json" /opt/basestation/weather/towns.json
install -d -m 2775 -o mesher -g admin /srv/local/weather
install -m 0644 "$SRC/basestation-weather.service" /etc/systemd/system/basestation-weather.service
install -m 0644 "$SRC/basestation-weather.timer" /etc/systemd/system/basestation-weather.timer
# The mesher user must be able to read its own API key for the digest post.
if [ -f /etc/mesher/mesher.env ]; then chgrp mesher /etc/mesher/mesher.env; chmod 640 /etc/mesher/mesher.env; fi
systemctl daemon-reload
systemctl enable --now basestation-weather.timer

# --- !weather in Mesher ------------------------------------------------------
MESHER_HOME=/var/lib/mesher
if [ -x /opt/mesher/venv/bin/python ] && [ -d "$MESHER_HOME" ]; then
  install -d -m 0750 -o mesher -g mesher "$MESHER_HOME/extensions"
  RESTART=0
  cmp -s "$SRC/mesher_ext/weather.py" "$MESHER_HOME/extensions/weather.py" || RESTART=1
  install -m 0644 -o mesher -g mesher "$SRC/mesher_ext/weather.py" "$MESHER_HOME/extensions/weather.py"
  rc=0
  /opt/mesher/venv/bin/python - "$MESHER_HOME" <<'EOF' || rc=$?
import sys
from mesher import config as c
cfg = c.load(sys.argv[1])
enabled = list(cfg.get("extensions.enabled") or [])
if "weather" in enabled:
    print("mesher: weather extension already enabled")
else:
    cfg.data.setdefault("extensions", {})["enabled"] = enabled + ["weather"]
    c.save(cfg)
    print("mesher: weather extension enabled")
    sys.exit(3)
EOF
  case "$rc" in 0) ;; 3) RESTART=1 ;; *) echo "mesher config update failed ($rc)" >&2; exit "$rc" ;; esac
  chown mesher:mesher "$MESHER_HOME/config.toml"
  if [ "$RESTART" = 1 ]; then systemctl restart mesher.service; echo "mesher: restarted"; fi
  # Old group "clima" -> "weather": same members, then drop the old one.
  /opt/mesher/venv/bin/python - <<'EOF'
import json, time, urllib.request, urllib.error
key = next((l.split("=", 1)[1].strip() for l in open("/etc/mesher/mesher.env") if l.startswith("MESHER_API_KEY=")), "")
base = "http://127.0.0.1:8777/api/v1/groups"
def call(method, url, body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None
for _ in range(30):
    try:
        st, _ = call("GET", base)
        if st == 200:
            break
    except OSError:
        pass
    time.sleep(2)
else:
    raise SystemExit("mesher API did not come back")
if call("GET", base + "/weather")[0] == 404:
    call("POST", base, {"id": "weather", "name": "Weather", "description": "Weather digest three times a day from the BaseStation node",
                        "open": True, "post_policy": "admins"})
st, members = call("GET", base + "/clima/members")
if st == 200:
    for m in members or []:
        call("POST", base + "/weather/members", {"hash": m["hash"], "role": m.get("role") or "member"})
    call("DELETE", base + "/clima")
    print(f"mesher: group clima renamed to weather ({len(members or [])} members moved)")
print("mesher: weather group ready")
EOF
fi
systemctl list-timers basestation-weather.timer --no-pager | sed -n '1,2p'
sudo -u mesher WEATHER_ROOT=/srv/local/weather python3 /opt/basestation/weather/basestation_weather.py --check
echo "weather job installed; run now with: sudo systemctl start basestation-weather.service"
