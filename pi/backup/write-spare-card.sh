#!/usr/bin/env bash
# From the Mac: write a BaseStation clone image (from basestation-clone-image) to a spare SD card.
#   bash pi/backup/write-spare-card.sh <basestation-clone-YYYYMMDD.img[.zst]> <diskN>
# THE CARD IS WIPED. Only dd runs as root (it asks for your sudo password). Refuses internal disks.
# Getting the image off the Pi first (about 4 GB compressed, over Wi-Fi):
#   ssh -o HostKeyAlias=basestation.local <admin>@<pi-address> 'sudo basestation-clone-image --zstd --yes'
#   ssh -o HostKeyAlias=basestation.local <admin>@<pi-address> 'sudo cat /var/backups/basestation/clone/<name>.img.zst' > <name>.img.zst
set -euo pipefail
IMG=${1:?usage: write-spare-card.sh <image.img[.zst]> <diskN>}
DISK=${2:?usage: write-spare-card.sh <image.img[.zst]> <diskN>}
DISK=${DISK#/dev/}
[ -f "$IMG" ] || { echo "no such image: $IMG" >&2; exit 1; }
if [ -f "$IMG.sha256" ]; then
  (cd "$(dirname "$IMG")" && shasum -a 256 -c --quiet "$(basename "$IMG").sha256") || { echo "image checksum MISMATCH" >&2; exit 1; }
  echo "image checksum ok"
fi
info=$(diskutil info "/dev/$DISK") || { echo "no disk /dev/$DISK (diskutil list)" >&2; exit 1; }
echo "$info" | grep -E 'Device Node|Disk Size|Device / Media Name|Protocol|Device Location|Removable Media'
echo "$info" | grep -qE 'Device Location: +Internal|Internal: +Yes' && { echo "/dev/$DISK is an INTERNAL disk: refusing" >&2; exit 1; }
echo "$info" | grep -qE 'Whole: +Yes' || { echo "give the whole disk (diskN), not a partition" >&2; exit 1; }
printf 'WRITE %s TO /dev/%s? Everything on the card is lost. Type the disk name (%s): ' "$(basename "$IMG")" "$DISK" "$DISK"
read -r answer; [ "$answer" = "$DISK" ] || { echo "cancelled"; exit 1; }
diskutil unmountDisk force "/dev/$DISK"
case $IMG in
  *.zst) zstd -dcq "$IMG" | sudo dd of="/dev/r$DISK" bs=4m ;;
  *) sudo dd if="$IMG" of="/dev/r$DISK" bs=4m status=progress ;;
esac
sync
diskutil eject "/dev/$DISK"
echo "done: card ejected. Label it 'BaseStation clone $(date +%F)' and keep it in the go-bag."
echo "First boot of the clone grows its root partition to the card by itself (basestation-expand-root)."
