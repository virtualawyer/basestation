#!/usr/bin/env bash
# From the Mac, once the Pi has booted on the LAN: runs the on-card provisioning over SSH.
set -euo pipefail
HOST=${1:-basestation.local}
. "$(dirname "$0")/../keys/pi-secrets.env"
exec ssh -o StrictHostKeyChecking=accept-new "$PI_ADMIN_USER@$HOST" 'sudo bash /boot/firmware/basestation/provision.sh'
