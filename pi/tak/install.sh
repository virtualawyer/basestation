#!/usr/bin/env bash
# Install or update the tak Mesher extension (CoT to ATAK/iTAK: SA multicast 239.2.3.1:6969 + TCP 8087).
# Run as root from a copy of pi/ (needs ../lib):   sudo bash tak/install.sh
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
. "$SRC/../lib/mesher-ext.sh"
install_mesher_ext tak "$SRC/mesher_ext/tak.py"
mesher_ext_restart
echo "tak installed: ATAK sees the node on Mesh SA (multicast), or add server <node ip>:8087 TCP"
