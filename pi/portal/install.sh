#!/usr/bin/env bash
# Install or refresh the guest welcome page (the captive portal's splash) on the Pi:
#     sudo bash install.sh
# Renders welcome.html with this node's LXMF and pages addresses into
# /srv/local/manuals/welcome/index.html, which the console serves with no login at
#     http://<pi>/manuals/welcome/index.html
# BaseStation900 sends new guests there through openNDS (opennds-setup.sh, run on the router).
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
read -r LXMF PAGES < <(python3 - <<'PY'
import json, urllib.request
key = next((l.split("=", 1)[1].strip() for l in open("/etc/mesher/mesher.env") if l.startswith("MESHER_API_KEY=")), "")
def get(path):
    try:
        req = urllib.request.Request("http://127.0.0.1:8777/api/v1" + path, headers={"Authorization": "Bearer " + key})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except Exception:
        return {}
import time
for _ in range(30):                          # Mesher may be restarting after an extension install
    if get("/status").get("lxmf_address"):
        break
    time.sleep(2)
print(get("/status").get("lxmf_address") or "(Mesher not answering)", get("/ext/pages/status").get("address") or "(pages not running)")
PY
)
install -d -m 0755 /srv/local/manuals/welcome
sed -e "s/@LXMF@/$LXMF/g" -e "s/@PAGES@/$PAGES/g" -e "s/@BUILT@/$(date +%Y-%m-%d)/" "$SRC/welcome.html" > /srv/local/manuals/welcome/index.html
chmod 0644 /srv/local/manuals/welcome/index.html
echo "welcome page: http://$(hostname).local/manuals/welcome/index.html (LXMF $LXMF, pages $PAGES)"
