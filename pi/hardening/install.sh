#!/usr/bin/env bash
# BaseStation Pi hardening: lasting (capped) system log + hardware watchdog + 5-minute heartbeat line.
# Run: sudo bash install.sh
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
rm -f /etc/systemd/journald.conf.d/90-basestation-journal.conf
install -d /etc/systemd/journald.conf.d /etc/systemd/system.conf.d /var/log/journal
install -m 0644 "$SRC/zz-basestation-journal.conf" /etc/systemd/journald.conf.d/
install -m 0644 "$SRC/90-basestation-watchdog.conf" /etc/systemd/system.conf.d/
systemd-tmpfiles --create --prefix /var/log/journal
systemctl restart systemd-journald
journalctl --flush
systemctl daemon-reexec
# Heartbeat: one journal line every 5 min (gateway ping, Wi-Fi/Ethernet, signal, temperature, throttling,
# memory, load). After a hang:  journalctl -b -1 -t basestation-heartbeat
install -m 0755 "$SRC/basestation-heartbeat" /usr/local/sbin/basestation-heartbeat
install -m 0644 "$SRC/basestation-heartbeat.service" "$SRC/basestation-heartbeat.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now basestation-heartbeat.timer
systemctl start basestation-heartbeat.service
echo "journal: $(journalctl --header 2>/dev/null | grep -m1 'File path' || true)"
echo "watchdog: $(systemctl show -p RuntimeWatchdogUSec --value)"
echo "heartbeat: $(journalctl -t basestation-heartbeat -n 1 --no-pager -o cat)"
