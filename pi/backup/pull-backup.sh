#!/usr/bin/env bash
# From your computer: copy the newest BaseStation backup archive into backups/ beside keys/,
# check it end to end with the private key, keep the newest $KEEP there.
#   bash pi/backup/pull-backup.sh [--run] [--keep N] [--host IP]
#     --run    make a fresh archive on the Pi first (sudo basestation-backup --no-usb)
# The check decrypts in memory only (nothing unencrypted touches the disk): every file's sha256
# against the archive's SHA256SUMS, the Mesher identity present, the manifest's LXMF address.
set -euo pipefail
P=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$P/../.." && pwd)
KEY=$ROOT/keys/basestation-backup.agekey
DEST=$ROOT/backups
HOST=${PI_HOST:-basestation.local}
KEEP=8 RUN=0
EXPECT=${BASESTATION_LXMF:-}   # your node's LXMF address; empty = accept whatever the manifest says
while [ $# -gt 0 ]; do
  case $1 in
    --run) RUN=1 ;;
    --keep) KEEP=${2:?}; shift ;;
    --host) HOST=${2:?}; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
. "$ROOT/keys/pi-secrets.env"
SSH=(ssh -o ConnectTimeout=15 -o HostKeyAlias=basestation.local "${PI_ADMIN_USER:-admin}@$HOST")
[ -f "$KEY" ] || { echo "missing $KEY" >&2; exit 1; }
command -v age >/dev/null && command -v zstd >/dev/null || { echo "brew install age zstd" >&2; exit 1; }
mkdir -p "$DEST"

[ "$RUN" = 1 ] && "${SSH[@]}" 'sudo /usr/local/sbin/basestation-backup --no-usb'
name=$("${SSH[@]}" 'sudo sh -c "ls -1t /var/backups/basestation/basestation-*.tar.zst.age 2>/dev/null | head -1"')
[ -n "$name" ] || { echo "no archive on the Pi yet (run with --run)" >&2; exit 1; }
base=$(basename "$name")
"${SSH[@]}" "sudo cat '$name.sha256'" >"$DEST/$base.sha256"
if [ -f "$DEST/$base" ] && (cd "$DEST" && shasum -a 256 -c --quiet "$base.sha256"); then
  echo "already here: $base"
else
  "${SSH[@]}" "sudo cat '$name'" >"$DEST/$base.part"
  mv "$DEST/$base.part" "$DEST/$base"
  (cd "$DEST" && shasum -a 256 -c --quiet "$base.sha256") || { echo "transfer checksum MISMATCH: $base" >&2; exit 1; }
  echo "pulled: $DEST/$base ($(stat -f %z "$DEST/$base") bytes)"
fi

age -d -i "$KEY" "$DEST/$base" | zstd -dcq | python3 -I -c '
import hashlib, sys, tarfile
expect = sys.argv[1]
sums, manifest, seen, bad = {}, {}, 0, []
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as t:
    for m in t:
        if not m.isfile():
            continue
        data = t.extractfile(m).read()
        name = m.name[2:] if m.name.startswith("./") else m.name
        if name == "SHA256SUMS":
            for line in data.decode().splitlines():
                h, p = line.split("  ", 1)
                sums["root/" + p[2:]] = h
        elif name == "MANIFEST.txt":
            manifest = dict(l.split("=", 1) for l in data.decode().splitlines() if "=" in l)
        elif name.startswith("root/"):
            seen += 1
            if sums.get(name) != hashlib.sha256(data).hexdigest():
                bad.append(name)
            if name == "root/var/lib/mesher/identity" and len(data) != 64:
                bad.append(name + " (not 64 bytes)")
lx, created, ver = (manifest.get(k) for k in ("lxmf_address", "created", "mesher_rns"))
print(f"verified: {seen} files, {len(bad)} bad; created {created}; mesher_rns {ver}; lxmf {lx}")
if bad or seen != len(sums) or "root/var/lib/mesher/identity" not in sums or (expect and lx != expect):
    sys.exit(f"ARCHIVE CHECK FAILED: bad={bad[:5]} files={seen}/{len(sums)} lxmf={lx} expected={expect}")
' "$EXPECT"

ls -1t "$DEST"/basestation-*.tar.zst.age | tail -n +"$((KEEP + 1))" | while read -r f; do rm -f "$f" "$f.sha256"; echo "pruned $(basename "$f")"; done
echo "kept $(ls -1 "$DEST"/basestation-*.tar.zst.age | wc -l | tr -d ' ') archive(s) in $DEST"
