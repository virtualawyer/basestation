#!/usr/bin/env bash
# Install or update the BaseStation backup tools on the Pi. Run as root from this folder:
#     sudo bash install.sh [--run]
# Idempotent. Installs age + zstd (apt, if missing), basestation-backup / -restore / -clone-image
# into /usr/local/sbin, the weekly timer, the BSBACKUP stick udev rule, the age PUBLIC key
# (backup-recipient.txt; the private key stays on the Mac in keys/) and backup.conf (only if
# missing). --run makes the first archive right away.
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
RUN=0
[ "${1:-}" = --run ] && RUN=1
grep -q '^age1' "$SRC/backup-recipient.txt" || { echo "backup-recipient.txt holds no age public key: put yours there (age-keygen -o keys/basestation-backup.agekey)" >&2; exit 1; }

need=""
for p in age zstd sqlite3 rsync dosfstools; do
  case $p in dosfstools) c=mkfs.vfat ;; *) c=$p ;; esac
  command -v "$c" >/dev/null || [ -x "/usr/sbin/$c" ] || need="$need $p"
done
if [ -n "$need" ]; then
  echo "apt:$need"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends $need
fi

install -m 0755 "$SRC/basestation-backup" /usr/local/sbin/basestation-backup
install -m 0755 "$SRC/basestation-restore" /usr/local/sbin/basestation-restore
install -m 0755 "$SRC/basestation-clone-image" /usr/local/sbin/basestation-clone-image
install -d -m 0755 /usr/local/share/basestation
install -m 0644 "$SRC/RESTORE.txt" /usr/local/share/basestation/RESTORE.txt
install -d -m 0755 /etc/basestation
install -m 0644 "$SRC/backup-recipient.txt" /etc/basestation/backup-recipient.txt
[ -f /etc/basestation/backup.conf ] || install -m 0644 "$SRC/backup.conf" /etc/basestation/backup.conf
install -m 0644 "$SRC/basestation-backup.service" "$SRC/basestation-backup.timer" /etc/systemd/system/
install -m 0644 "$SRC/99-basestation-backup.rules" /etc/udev/rules.d/99-basestation-backup.rules
install -d -m 0700 /var/backups/basestation
systemctl daemon-reload
udevadm control --reload
systemctl enable --now basestation-backup.timer
systemctl list-timers basestation-backup.timer --no-pager | sed -n '1,2p'
echo "recipient: $(cat /etc/basestation/backup-recipient.txt)"
if [ "$RUN" = 1 ]; then systemctl start basestation-backup.service; journalctl -u basestation-backup.service -n 20 --no-pager -o cat; fi
echo "backup tools installed: sudo basestation-backup | sudo basestation-restore --help | sudo basestation-clone-image --help"
