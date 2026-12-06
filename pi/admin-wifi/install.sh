#!/usr/bin/env bash
# Install or update the admin Wi-Fi switch on the BaseStation Pi. Run from this folder:
#     sudo bash install.sh
# Idempotent. Keeps the current mode (a fresh install starts in auto).
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
install -m 0755 "$SRC/basestation-admin-wifi" /usr/local/sbin/basestation-admin-wifi
install -m 0644 "$SRC/basestation-admin-guard.service" "$SRC/basestation-admin-auto.service" "$SRC/basestation-admin-auto.timer" /etc/systemd/system/
install -m 0755 "$SRC/90-basestation-admin" /etc/NetworkManager/dispatcher.d/90-basestation-admin
install -d -m 0755 /etc/basestation
[ -f /etc/basestation/admin-wifi.mode ] || echo auto > /etc/basestation/admin-wifi.mode
systemctl daemon-reload
systemctl enable --now basestation-admin-guard.service basestation-admin-auto.timer >/dev/null
/usr/local/sbin/basestation-admin-wifi status
