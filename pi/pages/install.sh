#!/usr/bin/env bash
# Install or update the pages Mesher extension (NomadNet pages over LoRa).
# Run as root from a copy of pi/ (needs ../lib):   sudo bash pages/install.sh
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
. "$SRC/../lib/mesher-ext.sh"
install_mesher_ext pages "$SRC/mesher_ext/pages.py"
mesher_ext_restart
echo "pages installed: NomadNet node on Mesher's identity (GET /api/v1/ext/pages/status for its address)"
