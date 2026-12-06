#!/usr/bin/env bash
# Install or update the safety Mesher extension (check-in roll call, SOS escalation, geofences).
# Run as root from a copy of pi/ (needs ../lib):   sudo bash safety/install.sh
# Idempotent. Writes a default /var/lib/mesher/safety.json only when there is none.
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
. "$SRC/../lib/mesher-ext.sh"
install_mesher_ext safety "$SRC/mesher_ext/safety.py"
if [ ! -f "$MESHER_HOME/safety.json" ]; then
  install -m 0640 -o mesher -g mesher "$SRC/safety.default.json" "$MESHER_HOME/safety.json"
  echo "safety: default settings written to $MESHER_HOME/safety.json"
fi
mesher_ext_restart
echo "safety installed: !ok !need !sos !roster !rollcall; settings $MESHER_HOME/safety.json"
