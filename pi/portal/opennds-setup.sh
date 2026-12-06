#!/bin/sh
# Captive portal on your OpenWrt router (written for a HaLow router): openNDS sends every new guest on the HaLow / 2.4 GHz
# bridge to the Pi's welcome page; "Continue" opens the internet for that device (24 h).
# Run ON THE ROUTER as root (ssh root@<router address>, or paste into LuCI > System > Custom Commands):
#     sh opennds-setup.sh            set up / update     sh opennds-setup.sh off   switch it off
# Needs the router online once for opkg. Change PI_IP / PI_MAC / IFACE below if they differ.
# Local traffic is never blocked: guests reach the Pi (console, maps, Reticulum, TAK) before and
# after Continue; the Pi itself and TRUSTED macs bypass the portal.
set -eu
PI_IP=192.168.1.10                # CHANGE: the Pi address on the router LAN (give it a DHCP reservation)
PI_MAC=aa:bb:cc:dd:ee:ff          # CHANGE: the Pi eth0 MAC (ip link show eth0)
IFACE=br-ahwlan                   # CHANGE if needed: the router bridge the guests join (HaLow + 2.4 GHz + Ethernet here)
TRUSTED=""                        # space-separated MACs of admin devices that skip the portal
if [ "${1:-}" = off ]; then
  uci set opennds.@opennds[0].enabled='0'; uci commit opennds; /etc/init.d/opennds stop || true
  echo "openNDS off"; exit 0
fi
command -v opennds >/dev/null 2>&1 || { opkg update && opkg install opennds; }
uci -q delete opennds.@opennds[0].preauthenticated_users || true
uci -q delete opennds.@opennds[0].trustedmac || true
uci set opennds.@opennds[0].enabled='1'
uci set opennds.@opennds[0].gatewayinterface="$IFACE"
uci set opennds.@opennds[0].gatewayname='BaseStation'
uci set opennds.@opennds[0].fasremoteip="$PI_IP"
uci set opennds.@opennds[0].fasport='80'
uci set opennds.@opennds[0].faspath='/manuals/welcome/index.html'
uci set opennds.@opennds[0].fas_secure_enabled='0'
uci set opennds.@opennds[0].sessiontimeout='1440'
uci add_list opennds.@opennds[0].preauthenticated_users="allow tcp port 80 to $PI_IP"
uci add_list opennds.@opennds[0].preauthenticated_users="allow tcp port 8087 to $PI_IP"
uci add_list opennds.@opennds[0].preauthenticated_users="allow tcp port 4242 to $PI_IP"
uci add_list opennds.@opennds[0].preauthenticated_users="allow tcp port 8777 to $PI_IP"
uci add_list opennds.@opennds[0].trustedmac="$PI_MAC"
for m in $TRUSTED; do uci add_list opennds.@opennds[0].trustedmac="$m"; done
uci commit opennds
/etc/init.d/opennds enable
/etc/init.d/opennds restart
sleep 3
ndsctl status 2>/dev/null | head -20 || true
echo "openNDS on $IFACE: new guests land on http://$PI_IP/manuals/welcome/index.html"
