#!/usr/bin/env bash
# Install or update the BaseStation Console on the Pi. Run as root from the
# console folder (the one holding console.py):
#     sudo bash install.sh [--password 'secret']
# Idempotent. Makes the console the front door on port 80 (Caddy) and keeps
# the MeshPi launcher on :8765. Re-running the MeshPi installer re-renders
# the Caddyfile; run this again afterwards.
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
DEST=/opt/basestation-console
CFG=/etc/basestation/console.json
UNIT=/etc/systemd/system/basestation-console.service
CADDY=/opt/meshpi/state/caddy/Caddyfile
PASSWORD=""
while [ $# -gt 0 ]; do
  case $1 in
    --password) PASSWORD=${2:?}; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }

install -d -m 0755 "$DEST" "$DEST/web" /etc/basestation
install -m 0755 "$SRC/console.py" "$DEST/console.py"
install -m 0644 "$SRC"/web/* "$DEST/web/"

if [ -n "$PASSWORD" ]; then
  printf '%s\n' "$PASSWORD" | python3 "$DEST/console.py" set-password
elif ! python3 -c "import json,sys; sys.exit(0 if json.load(open('$CFG')).get('password_sha256') else 1)" 2>/dev/null; then
  echo "no password set yet: sudo python3 $DEST/console.py set-password  (then rerun)" >&2
  exit 1
fi

cat >"$UNIT" <<'EOF'
[Unit]
Description=BaseStation Console (tablet control panel)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
# Root: it drives nmcli, bluetoothctl, systemctl, docker and the MeshPi installer.
User=root
WorkingDirectory=/opt/basestation-console
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 /opt/basestation-console/console.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now basestation-console.service
systemctl restart basestation-console.service

# Front door: the bare host name and the :80 fallback go to the console (8766);
# the launcher keeps its own name-less port.
if [ -f "$CADDY" ] && grep -q '127.0.0.1:8765' "$CADDY"; then
  cp -a "$CADDY" "$CADDY.pre-console"
  sed -i 's|reverse_proxy 127.0.0.1:8765|reverse_proxy 127.0.0.1:8766|g' "$CADDY"
  docker restart caddy >/dev/null 2>&1 || true
  echo "Caddy: port 80 now serves the console"
fi
# The manuals (and the client kit) live on the SD card at /srv/local/manuals and are
# served by the console with no login. MeshPi's Caddyfile has its own /manuals/ route
# to a folder this node does not use; drop that block so /manuals/ reaches the console.
if [ -f "$CADDY" ] && grep -q 'root \* /srv/manuals' "$CADDY"; then
  cp -a "$CADDY" "$CADDY.pre-manuals"
  python3 - "$CADDY" <<'PY'
import re, sys
p = sys.argv[1]; s = open(p).read()
s2 = re.sub(r"\n\thandle_path /manuals/\* \{\n\t\troot \* /srv/manuals\n\t\tfile_server browse\n\t\}", "", s)
open(p, "w").write(s2); print("Caddy: removed", s.count("/srv/manuals"), "manuals block(s); /manuals/ now reaches the console")
PY
  docker restart caddy >/dev/null 2>&1 || true
fi

# The client kit (device guides + flowcharts) ships with the console; it lives with the manuals.
if [ -d "$SRC/../docs/clients/out" ]; then
  install -d -m 2775 /srv/local/manuals/clients
  install -m 0644 "$SRC"/../docs/clients/out/* /srv/local/manuals/clients/
  echo "client kit: /srv/local/manuals/clients/ ($(ls "$SRC"/../docs/clients/out | wc -l) files)"
fi

sleep 2
systemctl --no-pager is-active basestation-console.service
echo "BaseStation Console: http://$(hostname).local/  (direct: http://$(hostname -I | awk '{print $1}'):8766/)"
