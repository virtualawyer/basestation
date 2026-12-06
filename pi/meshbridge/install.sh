#!/usr/bin/env bash
# Install the Meshtastic/MeshCore bridge software (mesh-api in a container), stopped.
# Run as root from this folder:   sudo bash install.sh
# Needs the internet once (GitHub tarball, Docker base image, PyPI). Idempotent: an image already
# built for this version is kept. Nothing runs and Mesher is not touched until
#   sudo basestation-meshbridge on --serial <USB serial of the Meshtastic/MeshCore board>
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
TAG=v0.7.5.3-beta
SHA=1cbd0208754441e806355ccd5a97fe6d0583a6fdfcc84c88811ad6d9afea0863
IMAGE=basestation/mesh-api:0.7.5.3
D=/opt/mesh-api
install -d -m 0755 "$D" "$D/config" "$D/logs"
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  tmp=$(mktemp -d)
  curl -fsSL -o "$tmp/src.tgz" "https://codeload.github.com/mr-tbot/mesh-api/tar.gz/refs/tags/$TAG"
  echo "$SHA  $tmp/src.tgz" | sha256sum -c --quiet || { echo "mesh-api $TAG tarball checksum MISMATCH" >&2; rm -rf "$tmp"; exit 1; }
  rm -rf "$D/src"; install -d "$D/src"
  tar -xzf "$tmp/src.tgz" -C "$D/src" --strip-components=1
  rm -rf "$tmp"
  echo "building $IMAGE (several minutes on a Pi 4)"
  docker build -q -t "$IMAGE" "$D/src"
fi
for f in config.json commands_config.json motd.json; do
  [ -f "$D/config/$f" ] || cp "$D/src/$f" "$D/config/$f"
done
python3 "$SRC/meshbridge_config.py" "$D/config/config.json"
install -m 0644 "$SRC/docker-compose.yml" "$D/docker-compose.yml"
install -m 0755 "$SRC/basestation-meshbridge" /usr/local/sbin/basestation-meshbridge
install -m 0755 "$SRC/meshbridge_config.py" "$D/meshbridge_config.py"
install -m 0644 "$SRC/98-meshbridge.rules.in" "$D/98-meshbridge.rules.in"
install -m 0644 "$SRC/99-rnode.rules" "$D/99-rnode.rules"
echo "mesh-api installed (stopped). Attach the board, then: sudo basestation-meshbridge candidates"
