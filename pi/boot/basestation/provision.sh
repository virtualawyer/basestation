#!/usr/bin/env bash
# BaseStation Pi provisioning: turns a fresh Raspberry Pi OS Lite (trixie) card into today's
# BaseStation. Run ON THE PI as root after the first boot (cloud-init starts it once by itself):
#     sudo bash /boot/firmware/basestation/provision.sh
# Idempotent: safe to run again. Needs internet (apt, PyPI, Docker images, Cloudflare repo).
# Steps, each skipped when its payload folder is absent:
#   1 packages + the mesher user + venv (rns/lxmf/Mesher 0.6.0 wheel, versions from requirements-lock.txt)
#   2 host tools, default configs (only where missing), units, udev rules
#   3 MeshPi standalone (meshpi-*.tar.gz: Caddy, Kiwix, Kavita, maps viewer, Samba, dashboard, gpsd/chrony)
#   4 restore: restore/*.tar.zst.age + restore/backup.agekey -> the old node's identity and settings
#   5 rnsd + Mesher up, then console, weather, !location, roll call/SOS/geofences, NomadNet pages, TAK,
#     uplink job, guest welcome page, mesh-api (stopped), admin Wi-Fi tool + guard + auto switch, hardening
#     (lasting log, watchdog), cloudflared, backup tools
#   6 secrets shredded from the boot partition, every service started, LXMF address printed
# Log: /var/log/basestation-provision.log. MAPS=0 skips the offline map download (about 1 GB).
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
LOG=/var/log/basestation-provision.log
die() { echo "provision: $*" >&2; exit 1; }
warn() { echo "provision: WARNING: $*" >&2; WARNINGS="${WARNINGS:-}\n  - $*"; }
[ "$(id -u)" = 0 ] || die "run with sudo"
exec > >(tee -a "$LOG") 2>&1
echo "== BaseStation provision $(date -u +%FT%TZ) from $SRC"

CH=/var/lib/mesher
VENV=/opt/mesher/venv
WHEEL=$(ls -t "$SRC"/mesher_rns-*.whl 2>/dev/null | head -1)
[ -n "$WHEEL" ] || die "no mesher_rns-*.whl in $SRC"
RESTORE_ARCHIVE=$(ls -t "$SRC"/restore/*.tar.zst.age 2>/dev/null | head -1 || true)
RESTORE_KEY=$SRC/restore/backup.agekey
if [ -z "$RESTORE_ARCHIVE" ]; then
  if [ ! -f "$SRC/nomad.key" ] && [ ! -f "$CH/nomad.key" ]; then die "nomad.key missing (neither in $SRC nor $CH)"; fi
  if [ ! -f "$SRC/mesher.env" ] && [ ! -f /etc/mesher/mesher.env ]; then die "mesher.env missing"; fi
else
  [ -f "$RESTORE_KEY" ] || die "restore archive staged but no restore/backup.agekey"
fi

echo "-- waiting for DNS (cloud-init can start this before the resolver is ready)"
for i in $(seq 1 60); do getent hosts deb.debian.org >/dev/null 2>&1 && break; sleep 3; done
getent hosts deb.debian.org >/dev/null 2>&1 || echo "WARNING: deb.debian.org still does not resolve; trying anyway"

echo "-- 1. packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q --no-install-recommends python3-venv python3-pip avahi-daemon avahi-utils \
  age zstd sqlite3 rsync dosfstools fdisk cloud-guest-utils curl ca-certificates gnupg
# OS web console: https://<pi>:9090, log in as the admin user
apt-get install -y -q --no-install-recommends cockpit cockpit-system cockpit-networkmanager cockpit-packagekit cockpit-storaged
systemctl enable --now cockpit.socket

echo "-- user mesher"
getent group mesher >/dev/null || groupadd --system mesher
id mesher >/dev/null 2>&1 || useradd --system --home "$CH" --create-home --gid mesher --shell /usr/sbin/nologin mesher
usermod -aG dialout mesher
install -d -o mesher -g mesher -m 0700 "$CH"
install -d -o mesher -g mesher -m 0750 "$CH/.reticulum" /var/lib/basestation
# the admin account may drive rnodeconf directly
ADMIN=$(getent passwd 1000 | cut -d: -f1 || true)
[ -n "$ADMIN" ] && usermod -aG dialout "$ADMIN"
# The admin password comes from keys/pi-secrets.env via the staged admin.env (shredded in step 6).
if [ -f "$SRC/admin.env" ]; then
  AU=$(sed -n 's/^PI_ADMIN_USER=//p' "$SRC/admin.env"); AP=$(sed -n 's/^PI_ADMIN_PASSWORD=//p' "$SRC/admin.env")
  if [ -n "$AU" ] && [ -n "$AP" ] && id "$AU" >/dev/null 2>&1; then
    printf '%s:%s\n' "$AU" "$AP" | chpasswd && echo "   password set for $AU"
  else warn "admin.env present but user/password unusable; set it by hand: sudo passwd <user>"; fi
fi

echo "-- python venv $VENV (Mesher $(basename "$WHEEL"))"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip wheel
LOCK=(); [ -f "$SRC/requirements-lock.txt" ] && LOCK=(-c "$SRC/requirements-lock.txt")
"$VENV/bin/pip" install -q "${LOCK[@]}" "rns==1.5.7" "lxmf==1.2.1" bleak qrcode "$WHEEL"
"$VENV/bin/python" -c 'import RNS, LXMF, mesher, importlib.metadata as m; print("rns", RNS.__version__, "lxmf", LXMF.__version__, "mesher", m.version("mesher-rns"))'

echo "-- 2. BaseStation host tools -> /opt/basestation/host"
install -d /opt/basestation/host
install -m 0644 "$SRC"/host/*.py /opt/basestation/host/

echo "-- configs (only where missing; a restore replaces them)"
if [ -f "$SRC/nomad.key" ]; then install -o mesher -g mesher -m 0600 "$SRC/nomad.key" "$CH/nomad.key"; fi
[ -f "$CH/.reticulum/config" ] || install -o mesher -g mesher -m 0640 "$SRC/reticulum.config" "$CH/.reticulum/config"
[ -f "$CH/config.toml" ] || install -o mesher -g mesher -m 0600 "$SRC/config.toml" "$CH/config.toml"
install -d -o root -g mesher -m 0750 /etc/mesher
if [ -f "$SRC/mesher.env" ]; then install -o root -g mesher -m 0640 "$SRC/mesher.env" /etc/mesher/mesher.env; fi

echo "-- udev + systemd"
install -m 0644 "$SRC/units/99-rnode.rules" /etc/udev/rules.d/99-rnode.rules
udevadm control --reload
udevadm trigger --subsystem-match=tty --action=add || true
install -m 0644 "$SRC"/units/rnsd.service "$SRC"/units/mesher.service "$SRC"/units/basestation-receiver.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable rnsd.service mesher.service basestation-receiver.service
cat > /etc/profile.d/basestation.sh <<'SH'
# BaseStation helpers. Stop the radio owner first: sudo systemctl stop rnsd   (Mesher + receiver stop with it)
alias rnc='/opt/mesher/venv/bin/python /opt/basestation/host/rnodeconf_basestation.py'
alias basestation-status='systemctl --no-pager status rnsd mesher basestation-receiver'
alias basestation-log='journalctl -f -u rnsd -u mesher -u basestation-receiver'
SH

echo "-- 3. MeshPi standalone"
GP=$(ls -t "$SRC"/meshpi-*.tar.gz 2>/dev/null | head -1 || true)
if [ -n "$GP" ]; then
  if [ -f "$SRC/meshpi-SHA256SUMS" ]; then
    (cd "$SRC" && grep " $(basename "$GP")\$" meshpi-SHA256SUMS | sha256sum -c --quiet) || die "$(basename "$GP") does not match meshpi-SHA256SUMS"
  fi
  rm -rf /opt/meshpi-src; install -d /opt/meshpi-src
  tar -xzf "$GP" -C /opt/meshpi-src
  # Standalone (no home hub), media on the SD card, no RTC, --gps (the u-blox receiver on /dev/gps0).
  bash /opt/meshpi-src/install.sh --standalone --hostname "$(hostname)" --no-audiobooks --media-on-sd --no-rtc --gps \
    || warn "MeshPi installer failed (log above); rerun: sudo bash /opt/meshpi-src/install.sh --standalone --hostname $(hostname) --no-audiobooks --media-on-sd --no-rtc --gps"
else
  echo "   no meshpi-*.tar.gz staged: skipped (no Caddy on :80, no maps/books/wiki)"
fi

echo "-- 4. restore"
if [ -n "$RESTORE_ARCHIVE" ]; then
  install -m 0755 "$SRC/backup/basestation-restore" /usr/local/sbin/basestation-restore
  # Units of the steps below are installed by them afterwards, so "missing" only fills gaps.
  /usr/local/sbin/basestation-restore --yes --no-start -i "$RESTORE_KEY" "$RESTORE_ARCHIVE"
  RESTORED=1
else
  echo "   no restore/*.tar.zst.age staged: this card becomes a NEW node (new LXMF address)"
  RESTORED=0
fi

echo "-- 5. services"
systemctl restart rnsd.service
systemctl start mesher.service basestation-receiver.service   # PartOf only follows units already running
for i in $(seq 1 30); do curl -fsS -o /dev/null http://127.0.0.1:8777/ 2>/dev/null && break; sleep 2; done

echo "-- BaseStation Console (port 8766; port 80 through MeshPi's Caddy)"
if [ -d "$SRC/console" ]; then
  CPW=$(sed -n 's/^CONSOLE_PASSWORD=//p' "$SRC/console.env" 2>/dev/null || true)
  if python3 -c "import json,sys; sys.exit(0 if json.load(open('/etc/basestation/console.json')).get('password_sha256') else 1)" 2>/dev/null; then
    bash "$SRC/console/install.sh" || warn "console install failed"          # restored hash: keep the current password
  elif [ -n "$CPW" ]; then
    bash "$SRC/console/install.sh" --password "$CPW" || warn "console install failed"
  else
    warn "no console password (console.env) and none restored: sudo python3 /opt/basestation-console/console.py set-password"
  fi
fi

echo "-- weather job + !weather"
[ -d "$SRC/weather" ] && { bash "$SRC/weather/install.sh" || warn "weather install failed (it needs Mesher up; rerun: sudo bash $SRC/weather/install.sh)"; }
echo "-- !location"
[ -d "$SRC/location" ] && { bash "$SRC/location/install.sh" || warn "!location install failed"; }

echo "-- roll call / SOS / geofences, NomadNet pages over LoRa, TAK (Mesher extensions)"
for x in safety pages tak; do
  [ -d "$SRC/$x" ] && { bash "$SRC/$x/install.sh" || warn "$x install failed (rerun: sudo bash $SRC/$x/install.sh)"; }
done
echo "-- uplink-window job + Mesher's quake and disaster feeds"
[ -d "$SRC/uplink" ] && { bash "$SRC/uplink/install.sh" || warn "uplink install failed"; }
echo "-- guest welcome page (captive portal splash; openNDS itself runs on your router, see portal/opennds-setup.sh)"
[ -d "$SRC/portal" ] && { bash "$SRC/portal/install.sh" || warn "welcome page install failed"; }
echo "-- Meshtastic/MeshCore bridge software (stopped until a radio is attached; MESHBRIDGE=0 skips)"
if [ "${MESHBRIDGE:-1}" = 1 ] && [ -d "$SRC/meshbridge" ]; then bash "$SRC/meshbridge/install.sh" || warn "mesh-api install failed"; fi

echo "-- admin Wi-Fi: profile, tool, guard, automatic switch (mode auto)"
if [ -d "$SRC/admin-wifi" ]; then
  command -v iw >/dev/null || apt-get install -y -q iw || warn "iw not installed (admin AP client count falls back to ip neigh)"
  # The trusted-nodes AP profile (the auto switch decides when it is up). A restore brought it already.
  if ! nmcli -t -f NAME con show | grep -qx BaseStation-Admin && [ -f "$SRC/admin-wifi.env" ]; then
    . "$SRC/admin-wifi.env"
    nmcli con add type wifi ifname wlan0 con-name BaseStation-Admin autoconnect no connection.autoconnect-priority 100 \
      ssid "${ADMIN_WIFI_SSID:-BaseStation-Admin}" 802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 11 \
      wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.psk "$ADMIN_WIFI_PSK" \
      ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method link-local >/dev/null
    echo "   BaseStation-Admin profile created (autoconnect off)"
  fi
  bash "$SRC/admin-wifi/install.sh" || warn "admin Wi-Fi switch install failed"
fi

echo "-- hardening: system log kept across reboots (capped) + hardware watchdog"
[ -d "$SRC/hardening" ] && { bash "$SRC/hardening/install.sh" || warn "hardening install failed"; }

echo "-- cloudflared (tunnel basestation; credentials only come from a restore)"
if [ -f "$SRC/cloudflared/config.yml" ]; then
  if ! command -v cloudflared >/dev/null; then
    install -d -m 0755 /usr/share/keyrings
    { curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare.gpg &&
      echo 'deb [signed-by=/usr/share/keyrings/cloudflare.gpg] https://pkg.cloudflare.com/cloudflared any main' >/etc/apt/sources.list.d/cloudflared.list &&
      apt-get update -q && apt-get install -y -q cloudflared; } || warn "cloudflared install failed (pkg.cloudflare.com unreachable?)"
  fi
  install -d -m 0700 /etc/cloudflared
  [ -f /etc/cloudflared/config.yml ] || install -m 0644 "$SRC/cloudflared/config.yml" /etc/cloudflared/config.yml
  install -m 0644 "$SRC/units/cloudflared.service" /etc/systemd/system/cloudflared.service
  systemctl daemon-reload
  creds=$(sed -n 's/^credentials-file: *//p' /etc/cloudflared/config.yml)
  if [ -n "$creds" ] && [ -f "$creds" ]; then systemctl enable cloudflared.service
  else warn "no tunnel credentials ($creds): the Cloudflare tunnel stays down until you add them (or a restore brings them)"; fi
fi

echo "-- backup tools (weekly encrypted archive, BSBACKUP stick)"
[ -d "$SRC/backup" ] && { bash "$SRC/backup/install.sh" || warn "backup tools install failed"; }

if [ "$RESTORED" = 1 ]; then systemctl daemon-reload; command -v nmcli >/dev/null && nmcli connection reload || true; fi

echo "-- 6. removing secrets from the boot partition"
for f in "$SRC/admin.env" "$SRC/nomad.key" "$SRC/mesher.env" "$SRC/console.env" "$SRC/admin-wifi.env" "$RESTORE_KEY"; do
  [ -f "$f" ] && { shred -u "$f" 2>/dev/null || rm -f "$f"; }
done
rm -rf "$SRC/restore"
sync

echo "-- starting services (rnsd, mesher, receiver, console, cloudflared)"
systemctl restart rnsd.service
systemctl start mesher.service basestation-receiver.service
sleep 5
for u in basestation-console.service cloudflared.service; do
  systemctl cat "$u" >/dev/null 2>&1 && systemctl is-enabled -q "$u" 2>/dev/null && systemctl restart "$u" || true
done
sleep 10
systemctl --no-pager --lines=0 status rnsd mesher basestation-receiver basestation-console cloudflared 2>/dev/null | grep -E '^\S|Active:' || true
ls -l /dev/rnode0 2>/dev/null || echo "NOTE: /dev/rnode0 absent -- plug the RNode in; rnsd retries by itself"
KEY=$(sed -n 's/^MESHER_API_KEY=//p' /etc/mesher/mesher.env)
ADDR=$(curl -fsS -H "Authorization: Bearer $KEY" http://127.0.0.1:8777/api/v1/status 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["lxmf_address"])' 2>/dev/null || echo "?")
echo "== LXMF address: $ADDR$([ "$RESTORED" = 1 ] && echo '  (restored: must match the old node)')"
# Offline maps need a region: MAP_BBOX=W,S,E,N (plus MAP_NAME, MAP_REGION), e.g. from the environment when rerunning this.
if [ "${MAPS:-1}" = 1 ] && [ -x /usr/local/sbin/meshpi-maps ] && [ ! -s /srv/local/maps/tiles.json ]; then
  if [ -n "${MAP_BBOX:-}" ]; then
    echo "-- offline maps for $MAP_BBOX (can be about 1 GB; MAPS=0 skips): meshpi-maps"
    /usr/local/sbin/meshpi-maps || warn "map download failed; rerun later: sudo meshpi-maps --bbox W,S,E,N --name myarea"
  else
    echo "-- offline maps skipped: no region set. With internet: sudo meshpi-maps --bbox W,S,E,N --name myarea --region \"My area\""
  fi
fi
echo "== done. Console: http://$(hostname).local/   Mesher: http://$(hostname).local:8777/"
[ -n "${WARNINGS:-}" ] && printf "== warnings:%b\n" "$WARNINGS"
echo "Still by hand (FIELD-RESTORE.md): sudo smbpasswd -a $ADMIN (file share), Kavita admin account on first visit,"
echo "the house Wi-Fi if it was not restored, and a reboot if Wi-Fi/Ethernet profiles were restored."
