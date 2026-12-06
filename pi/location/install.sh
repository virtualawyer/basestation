#!/usr/bin/env bash
# Install or update the !location Mesher extension on the Pi. Run as root from this folder:
#     sudo bash install.sh
# Idempotent. Copies mesher_ext/location.py into Mesher's home extensions folder, adds
# "location" to [extensions] enabled, and restarts Mesher only when something changed.
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
MESHER_HOME=/var/lib/mesher
[ -x /opt/mesher/venv/bin/python ] && [ -d "$MESHER_HOME" ] || { echo "Mesher is not installed here" >&2; exit 1; }

install -d -m 0750 -o mesher -g mesher "$MESHER_HOME/extensions"
RESTART=0
cmp -s "$SRC/mesher_ext/location.py" "$MESHER_HOME/extensions/location.py" || RESTART=1
install -m 0644 -o mesher -g mesher "$SRC/mesher_ext/location.py" "$MESHER_HOME/extensions/location.py"
rc=0
/opt/mesher/venv/bin/python - "$MESHER_HOME" <<'EOF' || rc=$?
import sys
from mesher import config as c
cfg = c.load(sys.argv[1])
enabled = list(cfg.get("extensions.enabled") or [])
if "location" in enabled:
    print("mesher: location extension already enabled")
else:
    cfg.data.setdefault("extensions", {})["enabled"] = enabled + ["location"]
    c.save(cfg)
    print("mesher: location extension enabled")
    sys.exit(3)
EOF
case "$rc" in 0) ;; 3) RESTART=1 ;; *) echo "mesher config update failed ($rc)" >&2; exit "$rc" ;; esac
chown mesher:mesher "$MESHER_HOME/config.toml"
if [ "$RESTART" = 1 ]; then systemctl restart mesher.service; echo "mesher: restarted"; fi
echo "!location installed"
