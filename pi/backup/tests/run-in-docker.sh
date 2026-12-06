#!/usr/bin/env bash
# Run the backup/restore/clone tests in a Debian trixie container (privileged: the clone test needs
# loop devices). From the Mac:  bash pi/backup/tests/run-in-docker.sh [extra unittest args]
# Optional: REAL_ARCHIVE=<archive> REAL_KEY=<key> also restores a real archive into a scratch root.
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd); B=$(dirname "$T")
docker build -q -t basestation-backup-test "$T" >/dev/null
args=(--rm --privileged -e BENCH_CONTAINER=1 -v "$B:/work/backup:ro")
[ -n "${REAL_ARCHIVE:-}" ] && args+=(-v "$(cd "$(dirname "$REAL_ARCHIVE")" && pwd)/$(basename "$REAL_ARCHIVE"):/real/archive.tar.zst.age:ro" -e REAL_ARCHIVE=/real/archive.tar.zst.age)
[ -n "${REAL_KEY:-}" ] && args+=(-v "$REAL_KEY:/real/key:ro" -e REAL_KEY=/real/key)
exec docker run "${args[@]}" basestation-backup-test python3 -m unittest discover -s /work/backup/tests -v "$@"
