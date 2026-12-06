#!/usr/bin/env bash
# Stage the BaseStation payload into a Raspberry Pi OS Lite image, then write it to an SD card.
#   bash pi/flash-sd.sh <raspios-...-lite.img.xz> <diskN>
#   STAGE_ONLY=1 bash pi/flash-sd.sh <image.img.xz> -     stage and check, never touch a card
# Restore the old node on first boot (same LXMF address, settings, tunnel, Wi-Fi):
#   RESTORE_ARCHIVE=backups/basestation-...tar.zst.age RESTORE_KEY=keys/basestation-backup.agekey bash pi/flash-sd.sh ...
# Other knobs: MESHER_WHEEL=<path> (default: newest ../mesher/dist/mesher_rns-*.whl next to this repo),
#   MESHPI_TGZ=<path> (default: ../meshpi/dist/meshpi-latest.tar.gz next to this repo).
# Secrets and settings come from keys/pi-secrets.env (copy keys/pi-secrets.env.example) and keys/nomad.key.
# Everything except the final dd runs unprivileged; dd asks for your sudo password.
# THE TARGET DISK IS WIPED. The card's boot partition then holds secrets until provision.sh shreds them.
set -euo pipefail
IMG_XZ=${1:?usage: flash-sd.sh <image.img.xz> <diskN>}
DISK=${2:?usage: flash-sd.sh <image.img.xz> <diskN>}
P=$(cd "$(dirname "$0")" && pwd); ROOT=$(dirname "$P"); K=$ROOT/keys
HOSTDIR=$ROOT/host
CC=$(dirname "$ROOT")   # the folder holding the basestation, mesher and meshpi checkouts
WHEEL=${MESHER_WHEEL:-$(ls -t "$CC"/mesher/dist/mesher_rns-*.whl 2>/dev/null | head -1)}
MESHPI_TGZ=${MESHPI_TGZ:-$CC/meshpi/dist/meshpi-latest.tar.gz}
IMG=${IMG_XZ%.xz}

[ -n "$WHEEL" ] && [ -f "$WHEEL" ] || { echo "missing Mesher wheel (build it: cd mesher && python3 -m pip wheel . -w dist --no-deps, or set MESHER_WHEEL)"; exit 1; }
[ -f "$MESHPI_TGZ" ] || { echo "missing MeshPi bundle $MESHPI_TGZ (build it: meshpi tools/publish.sh)"; exit 1; }
[ -f "$K/pi-secrets.env" ] || { echo "missing $K/pi-secrets.env"; exit 1; }
. "$K/pi-secrets.env"
[ -n "${PI_ADMIN_USER:-}" ] && [ -n "${PI_ADMIN_PASSWORD:-}" ] && [ "$PI_ADMIN_PASSWORD" != change-me ] \
  || { echo "set PI_ADMIN_USER and PI_ADMIN_PASSWORD in $K/pi-secrets.env"; exit 1; }
if [ -n "${RESTORE_ARCHIVE:-}" ]; then
  [ -f "$RESTORE_ARCHIVE" ] && [ -f "${RESTORE_KEY:-}" ] || { echo "RESTORE_ARCHIVE needs RESTORE_KEY (keys/basestation-backup.agekey)"; exit 1; }
  if [ -f "$RESTORE_ARCHIVE.sha256" ]; then
    (cd "$(dirname "$RESTORE_ARCHIVE")" && shasum -a 256 -c --quiet "$(basename "$RESTORE_ARCHIVE").sha256") || { echo "restore archive checksum MISMATCH"; exit 1; }
  fi
  # Decrypts in memory only, so a wrong key or a damaged archive stops here, not on the Pi.
  age -d -i "$RESTORE_KEY" "$RESTORE_ARCHIVE" | zstd -dcq | tar -xOf - ./MANIFEST.txt | grep -E '^(created|lxmf_address|mesher_rns)=' \
    || { echo "cannot open $RESTORE_ARCHIVE with $RESTORE_KEY"; exit 1; }
else
  [ -f "$K/nomad.key" ] || { echo "missing $K/nomad.key (make one: python3 host/rnodeconf_basestation.py --basestation-gen-key keys/nomad.key)"; exit 1; }
  [ -n "${MESHER_API_KEY:-}" ] && [ "$MESHER_API_KEY" != change-me ] || { echo "set MESHER_API_KEY in $K/pi-secrets.env"; exit 1; }
  [ "${CONSOLE_PASSWORD:-}" != change-me ] && [ "${ADMIN_WIFI_PSK:-}" != change-me ] \
    || { echo "replace change-me for CONSOLE_PASSWORD and ADMIN_WIFI_PSK in $K/pi-secrets.env (or leave them empty)"; exit 1; }
  echo "NOTE: no RESTORE_ARCHIVE: the card becomes a NEW node (new LXMF address). Field replacement? Set RESTORE_ARCHIVE."
fi

SUMFILE=""
for f in "$IMG_XZ.sha256" "$(dirname "$IMG_XZ")/img.sha256"; do [ -f "$f" ] && { SUMFILE=$f; break; }; done
if [ -n "$SUMFILE" ]; then
  SUM=$(awk 'NR==1{print $1}' "$SUMFILE")
  echo "verifying sha256 of $(basename "$IMG_XZ")"
  [ "$(shasum -a 256 "$IMG_XZ" | awk '{print $1}')" = "$SUM" ] || { echo "sha256 MISMATCH"; exit 1; }
fi
if [ ! -f "$IMG" ]; then echo "decompressing"; xz -dkc -T0 "$IMG_XZ" > "$IMG.part" && mv "$IMG.part" "$IMG"; fi

echo "attaching image"
DEV=$(hdiutil attach -imagekey diskimage-class=CRawDiskImage "$IMG" | awk '/^\/dev\/disk[0-9]+ /{print $1; exit}')
[ -n "$DEV" ] || { echo "hdiutil attach failed"; exit 1; }
trap 'hdiutil detach "$DEV" >/dev/null 2>&1 || true' EXIT
BOOT=""
for i in 1 2 3 4 5 6 7 8 9 10; do
  BOOT=$(diskutil info "${DEV}s1" 2>/dev/null | awk -F': *' '/Mount Point/{print $2}')
  [ -n "$BOOT" ] && break; diskutil mount "${DEV}s1" >/dev/null 2>&1 || true; sleep 1
done
[ -n "$BOOT" ] && [ -f "$BOOT/cmdline.txt" ] || { echo "boot partition not mounted ($DEV)"; exit 1; }
echo "staging payload into $BOOT"
# user-data: fill in the admin user, time zone and (optional) SSH key; no SSH key = password SSH on.
PI_ADMIN_USER=$PI_ADMIN_USER PI_TIMEZONE=${PI_TIMEZONE:-UTC} PI_SSH_PUBKEY=${PI_SSH_PUBKEY:-} python3 - "$P/boot/user-data" "$BOOT/user-data" <<'PY'
import os, sys
s = open(sys.argv[1]).read()
key = os.environ["PI_SSH_PUBKEY"].strip()
if key:
    s = s.replace("@PI_SSH_PUBKEY@", key.replace("\"", ""))
else:
    s = s.replace("  ssh_authorized_keys:\n  - \"@PI_SSH_PUBKEY@\"\n", "").replace("ssh_pwauth: false", "ssh_pwauth: true")
s = s.replace("@PI_ADMIN_USER@", os.environ["PI_ADMIN_USER"]).replace("@PI_TIMEZONE@", os.environ["PI_TIMEZONE"])
assert "@PI_" not in s, "unfilled placeholder in user-data"
open(sys.argv[2], "w").write(s)
PY
cp "$P/boot/network-config" "$BOOT/network-config"
rm -f "$BOOT/custom.toml"
: > "$BOOT/ssh"
B=$BOOT/basestation
rm -rf "$B"; mkdir -p "$B/host" "$B/units"
cp "$P"/boot/basestation/provision.sh "$P"/boot/basestation/config.toml "$P"/boot/basestation/reticulum.config \
   "$P"/boot/basestation/requirements-lock.txt "$B/"
cp "$P"/boot/basestation/units/* "$B/units/"
cp "$HOSTDIR"/basestation_receiver.py "$HOSTDIR"/basestation_codec.py "$HOSTDIR"/rnodeconf_basestation.py "$B/host/"
cp "$WHEEL" "$B/"
cp "$MESHPI_TGZ" "$B/meshpi-$(tar -xzOf "$MESHPI_TGZ" ./VERSION).tar.gz"
(cd "$B" && shasum -a 256 meshpi-*.tar.gz > meshpi-SHA256SUMS)
# Components (each folder is what its own install.sh expects next to it)
mkdir -p "$B/console/web" "$B/docs/clients/out" "$B/weather/mesher_ext" "$B/location/mesher_ext" "$B/admin-wifi" "$B/cloudflared" "$B/backup" \
         "$B/lib" "$B/safety/mesher_ext" "$B/pages/mesher_ext" "$B/tak/mesher_ext" "$B/uplink" "$B/portal" "$B/meshbridge"
cp "$P"/console/console.py "$P"/console/install.sh "$B/console/"
cp "$P"/console/web/* "$B/console/web/"
cp "$P"/docs/clients/out/* "$B/docs/clients/out/"
cp "$P"/weather/basestation_weather.py "$P"/weather/towns.json "$P"/weather/install.sh \
   "$P"/weather/basestation-weather.service "$P"/weather/basestation-weather.timer "$B/weather/"
cp "$P"/weather/mesher_ext/weather.py "$B/weather/mesher_ext/"
cp "$P"/location/install.sh "$B/location/"; cp "$P"/location/mesher_ext/location.py "$B/location/mesher_ext/"
cp "$P"/admin-wifi/basestation-admin-wifi "$P"/admin-wifi/basestation-admin-guard.service "$P"/admin-wifi/basestation-admin-auto.service \
   "$P"/admin-wifi/basestation-admin-auto.timer "$P"/admin-wifi/90-basestation-admin "$P"/admin-wifi/install.sh "$B/admin-wifi/"
mkdir -p "$B/hardening"; cp "$P"/hardening/* "$B/hardening/"
# Optional remote access: put your own pi/cloudflared/config.yml here (not shipped; tunnel credentials only come from a restore).
[ -f "$P/cloudflared/config.yml" ] && cp "$P"/cloudflared/config.yml "$B/cloudflared/"
cp "$P"/backup/basestation-backup "$P"/backup/basestation-restore "$P"/backup/basestation-clone-image "$P"/backup/install.sh \
   "$P"/backup/basestation-backup.service "$P"/backup/basestation-backup.timer "$P"/backup/99-basestation-backup.rules \
   "$P"/backup/backup.conf "$P"/backup/backup-recipient.txt "$P"/backup/RESTORE.txt "$B/backup/"
cp "$P"/lib/mesher-ext.sh "$B/lib/"
for x in safety pages tak; do cp "$P/$x/install.sh" "$B/$x/"; cp "$P/$x/mesher_ext/$x.py" "$B/$x/mesher_ext/"; done
cp "$P"/safety/safety.default.json "$B/safety/"
cp "$P"/uplink/basestation_uplink.py "$P"/uplink/basestation-uplink.service "$P"/uplink/basestation-uplink.timer "$P"/uplink/install.sh "$B/uplink/"
cp "$P"/portal/welcome.html "$P"/portal/install.sh "$P"/portal/opennds-setup.sh "$B/portal/"
cp "$P"/meshbridge/install.sh "$P"/meshbridge/basestation-meshbridge "$P"/meshbridge/meshbridge_config.py "$P"/meshbridge/docker-compose.yml \
   "$P"/meshbridge/98-meshbridge.rules.in "$P"/meshbridge/99-rnode.rules "$B/meshbridge/"
# Secrets (provision.sh shreds them once installed)
printf 'PI_ADMIN_USER=%s\nPI_ADMIN_PASSWORD=%s\n' "$PI_ADMIN_USER" "$PI_ADMIN_PASSWORD" > "$B/admin.env"
if [ -n "${RESTORE_ARCHIVE:-}" ]; then
  mkdir -p "$B/restore"
  cp "$RESTORE_ARCHIVE" "$B/restore/"
  cp "$RESTORE_KEY" "$B/restore/backup.agekey"
else
  cp "$K/nomad.key" "$B/nomad.key"
  printf 'MESHER_API_KEY=%s\n' "$MESHER_API_KEY" > "$B/mesher.env"
  printf 'CONSOLE_PASSWORD=%s\n' "${CONSOLE_PASSWORD:-}" > "$B/console.env"
  printf 'ADMIN_WIFI_SSID=%s\nADMIN_WIFI_PSK=%s\n' "${ADMIN_WIFI_SSID:-BaseStation-Admin}" "${ADMIN_WIFI_PSK:-}" > "$B/admin-wifi.env"
fi
find "$BOOT" -name '._*' -delete 2>/dev/null || true
bash -n "$B/provision.sh"
for f in "$B"/console/install.sh "$B"/weather/install.sh "$B"/location/install.sh "$B"/backup/install.sh \
         "$B"/safety/install.sh "$B"/pages/install.sh "$B"/tak/install.sh "$B"/uplink/install.sh "$B"/portal/install.sh \
         "$B"/meshbridge/install.sh "$B"/meshbridge/basestation-meshbridge \
         "$B"/backup/basestation-backup "$B"/backup/basestation-restore "$B"/backup/basestation-clone-image; do bash -n "$f"; done
du -sh "$B"; df -h "$BOOT" | tail -1
ls -la "$B" "$B/host"
sync
diskutil unmountDisk "$DEV" >/dev/null
hdiutil detach "$DEV" >/dev/null; trap - EXIT
echo "image staged: $IMG"
[ "${STAGE_ONLY:-}" = 1 ] && { echo "STAGE_ONLY=1: not writing the card. The staged image holds secrets: rm '$IMG' when done."; exit 0; }

echo
diskutil info "/dev/$DISK" | grep -E 'Device Node|Disk Size|Device / Media Name|Protocol|Device Location'
diskutil info "/dev/$DISK" | grep -qE 'Device Location: +Internal' && { echo "/dev/$DISK is INTERNAL: refusing"; exit 1; }
echo "WRITING $IMG TO /dev/r$DISK -- THIS WIPES THE CARD. Ctrl-C within 5 s to abort."
sleep 5
diskutil unmountDisk force "/dev/$DISK"
sudo dd if="$IMG" of="/dev/r$DISK" bs=4m status=progress
sync
diskutil eject "/dev/$DISK"
rm -f "$IMG"   # the staged image holds the card's secrets; the .xz stays for next time
echo "done: card ejected. Put it in the Pi, boot on Ethernet with internet, then: bash pi/provision-remote.sh"
