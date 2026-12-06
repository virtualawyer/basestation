# Shared by the operator-extension installers (safety, pages, tak): source it, then
#     install_mesher_ext <name> <path/to/name.py>      copies it into Mesher's home and enables it
#     mesher_ext_restart                               restarts Mesher once if anything changed
# Extensions live outside the Mesher repo, in /var/lib/mesher/extensions (see location/ for the pattern).
MESHER_HOME=${MESHER_HOME:-/var/lib/mesher}
MESHER_PY=${MESHER_PY:-/opt/mesher/venv/bin/python}
MESHER_EXT_CHANGED=${MESHER_EXT_CHANGED:-0}

install_mesher_ext() {
  local name=$1 file=$2 rc=0
  [ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; return 1; }
  [ -x "$MESHER_PY" ] && [ -d "$MESHER_HOME" ] || { echo "Mesher is not installed here" >&2; return 1; }
  install -d -m 0750 -o mesher -g mesher "$MESHER_HOME/extensions"
  cmp -s "$file" "$MESHER_HOME/extensions/$name.py" || MESHER_EXT_CHANGED=1
  install -m 0644 -o mesher -g mesher "$file" "$MESHER_HOME/extensions/$name.py"
  "$MESHER_PY" - "$MESHER_HOME" "$name" <<'PY' || rc=$?
import sys
from mesher import config as c
cfg = c.load(sys.argv[1])
name = sys.argv[2]
enabled = list(cfg.get("extensions.enabled") or [])
if name in enabled:
    print(f"mesher: {name} extension already enabled")
else:
    cfg.data.setdefault("extensions", {})["enabled"] = enabled + [name]
    c.save(cfg)
    print(f"mesher: {name} extension enabled")
    sys.exit(3)
PY
  case "$rc" in 0) ;; 3) MESHER_EXT_CHANGED=1 ;; *) echo "mesher config update failed ($rc)" >&2; return "$rc" ;; esac
  chown mesher:mesher "$MESHER_HOME/config.toml"
}

mesher_ext_restart() {
  if [ "$MESHER_EXT_CHANGED" = 1 ]; then systemctl restart mesher.service; echo "mesher: restarted"; MESHER_EXT_CHANGED=0; fi
}
