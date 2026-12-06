#!/usr/bin/env bash
# basestation-admin-wifi against fake nmcli/ping/systemctl/logger: no real network is touched.
#     bash pi/admin-wifi/tests/test_admin_wifi.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd); TOOL="$HERE/../basestation-admin-wifi"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
# Fake world: $T/active = profile on wlan0, $T/eth_ip = eth0 address (empty = none), $T/net = up|down.
cat > "$T/bin/nmcli" <<'F'
#!/usr/bin/env bash
W=$FAKE
echo "nmcli $*" >> "$W/calls"
case "$*" in
  "-t -f NAME,DEVICE con show --active") echo "$(cat "$W/active"):wlan0"; echo "netplan-eth0:eth0" ;;
  "-g IP4.ADDRESS dev show eth0") cat "$W/eth_ip" ;;
  "-g IP4.ADDRESS dev show wlan0") case "$(cat "$W/active")" in BaseStation-Admin) echo 10.42.0.1/24 ;; HomeWiFi_2.4) [ "$(cat "$W/wlan" 2>/dev/null || echo up)" != nodhcp ] && echo 192.168.1.50/24 ;; esac ;;
  "-g IP4.GATEWAY dev show wlan0") [ "$(cat "$W/active")" = HomeWiFi_2.4 ] && echo 192.168.1.1 ;;
  "con up BaseStation-Admin") if [ -f "$W/apbroken" ]; then echo "" > "$W/active"; echo "Error: activation failed" >&2; exit 4; fi
                             echo BaseStation-Admin > "$W/active" ;;
  "con up "*) echo "${*:3}" > "$W/active" ;;
  "con down "*) echo none > "$W/active" ;;
  "con modify "*) echo "$3 $5" >> "$W/autoconnect" ;;
esac
F
cat > "$T/bin/ping" <<'F'
#!/usr/bin/env bash
echo "ping $*" >> "$FAKE/calls"
if [ "$2" = wlan0 ] && [ "$7" = 192.168.1.1 ]; then [ "$(cat "$FAKE/active")" = HomeWiFi_2.4 ] && [ "$(cat "$FAKE/wlan" 2>/dev/null || echo up)" = up ]
elif [ "$2" = wlan0 ]; then [ "$(cat "$FAKE/active")" = HomeWiFi_2.4 ] && [ "$(cat "$FAKE/wlan" 2>/dev/null || echo up)" = up ] && [ "$(cat "$FAKE/wnet")" = up ]
else [ -n "$(cat "$FAKE/eth_ip")" ] && [ "$(cat "$FAKE/net")" = up ]; fi
F
cat > "$T/bin/iw" <<'F'
#!/usr/bin/env bash
n=$(cat "$FAKE/stations" 2>/dev/null || echo 0); i=0
while [ "$i" -lt "$n" ]; do echo "Station aa:bb:cc:dd:ee:0$i (on wlan0)"; i=$((i + 1)); done
F
printf '#!/bin/sh\nexit 0\n' > "$T/bin/systemctl"; printf '#!/bin/sh\nexit 0\n' > "$T/bin/systemd-run"; printf '#!/bin/sh\nexit 0\n' > "$T/bin/logger"
chmod +x "$T/bin/"*
export CLIENT=HomeWiFi_2.4 FAKE=$T BS_TEST=1 MODE_FILE=$T/mode STATE=$T/state APFAIL=$T/apfail PATH="$T/bin:$PATH" PROBES="1.1.1.1"
fails=0
check() { if [ "$2" = "$3" ]; then echo "  ok    $1"; else echo "  FAIL  $1: got '$2', want '$3'"; fails=$((fails + 1)); fi; }
# world <wlan0 profile> <eth0 address> <internet via eth0> [internet via house Wi-Fi, default up]
# $T/wlan: up = joined with an address and the router answers, down = router silent, nodhcp = no address
world() { echo "$1" > "$T/active"; echo "$2" > "$T/eth_ip"; echo "$3" > "$T/net"; echo "${4:-up}" > "$T/wnet"; echo up > "$T/wlan"; echo 0 > "$T/stations"; rm -f "$T/state" "$T/apfail" "$T/apbroken"; export NOW=100000; }
tick() { NOW=$((NOW + 30)); export NOW; run auto; }
run() { bash "$TOOL" "$@" >/dev/null 2>&1; }

echo "auto mode"
world HomeWiFi_2.4 "" down
run auto; run auto
check "no eth0: stays the house client" "$(cat "$T/active")" HomeWiFi_2.4
world HomeWiFi_2.4 192.168.1.10/24 down
run auto; run auto; run auto
check "eth0 address but no internet (Starlink indoors): stays client" "$(cat "$T/active")" HomeWiFi_2.4
world HomeWiFi_2.4 192.168.1.10/24 up
run auto
check "one good check is not enough" "$(cat "$T/active")" HomeWiFi_2.4
run auto
check "two good checks in a row: admin AP" "$(cat "$T/active")" BaseStation-Admin
echo down > "$T/net"
run auto
check "one failed check: AP stays (no flapping)" "$(cat "$T/active")" BaseStation-Admin
echo up > "$T/net"; run auto; echo down > "$T/net"; run auto
check "the count restarts after a good check" "$(cat "$T/active")" BaseStation-Admin
run auto
check "two failed checks in a row: back to the client" "$(cat "$T/active")" HomeWiFi_2.4
echo "" > "$T/eth_ip"; echo up > "$T/net"; rm -f "$T/state"; run auto; run auto
check "cable pulled: client even if other probes would answer" "$(cat "$T/active")" HomeWiFi_2.4

echo "no internet anywhere: rescue AP"
world HomeWiFi_2.4 "" down up
tick; tick; tick; tick
check "house Wi-Fi with internet, no eth0: client" "$(cat "$T/active")" HomeWiFi_2.4
echo down > "$T/wnet"; tick; tick; tick; tick; tick; tick; tick
check "home internet down but the router answers: stays on the house Wi-Fi (2026-10-29)" "$(cat "$T/active")" HomeWiFi_2.4
echo nodhcp > "$T/wlan"; tick; tick; tick; tick
check "no address from the router, four checks: still client" "$(cat "$T/active")" HomeWiFi_2.4
tick
check "fifth check without an address: admin AP comes on" "$(cat "$T/active")" BaseStation-Admin
echo down > "$T/wlan"
tick; tick; tick
check "stays the AP between retries" "$(cat "$T/active")" BaseStation-Admin
echo 1 > "$T/stations"; NOW=$((NOW + 700)); export NOW; run auto
check "retry skipped while someone is connected to the AP" "$(cat "$T/active")" BaseStation-Admin
echo 0 > "$T/stations"; tick
check "retry after 10 min with nobody connected: tries the house Wi-Fi" "$(cat "$T/active")" HomeWiFi_2.4
tick; tick; tick; tick; tick
check "house Wi-Fi still dead: back to the AP" "$(cat "$T/active")" BaseStation-Admin
echo up > "$T/wnet"; echo up > "$T/wlan"; NOW=$((NOW + 700)); export NOW; run auto; tick; tick; tick; tick; tick
check "house Wi-Fi back: stays on it" "$(cat "$T/active")" HomeWiFi_2.4
echo "" > "$T/active"; echo down > "$T/wnet"; tick; tick; tick; tick; tick
check "wlan0 on nothing for 5 checks: AP" "$(cat "$T/active")" BaseStation-Admin
world BaseStation-Admin 192.168.1.10/24 up up
tick; tick
check "field: Starlink uplink keeps the AP" "$(cat "$T/active")" BaseStation-Admin
echo down > "$T/net"; tick; tick
check "Starlink drops: straight to the house Wi-Fi if it is there" "$(cat "$T/active")" HomeWiFi_2.4

echo "the AP will not start (the 2026-10-29 outage)"
world HomeWiFi_2.4 192.168.1.10/24 up up; touch "$T/apbroken"
tick; tick
check "Starlink up but the AP fails: back on the house Wi-Fi, not on nothing" "$(cat "$T/active")" HomeWiFi_2.4
n1=$(grep -c 'con up BaseStation-Admin' "$T/calls"); tick; tick; n2=$(grep -c 'con up BaseStation-Admin' "$T/calls")
check "the AP is not hammered while it is broken" "$n2" "$n1"
check "still on the house Wi-Fi" "$(cat "$T/active")" HomeWiFi_2.4
rm -f "$T/apbroken"; NOW=$((NOW + 1900)); export NOW; tick; tick
check "after the back-off it tries again and the AP comes up" "$(cat "$T/active")" BaseStation-Admin
world HomeWiFi_2.4 "" down down; echo nodhcp > "$T/wlan"; touch "$T/apbroken"
tick; tick; tick; tick; tick
check "house Wi-Fi unreachable and the AP fails: house Wi-Fi kept" "$(cat "$T/active")" HomeWiFi_2.4
echo "" > "$T/active"; tick; tick; tick; tick; tick
check "wlan0 on nothing and the AP blocked: rejoins the house Wi-Fi" "$(cat "$T/active")" HomeWiFi_2.4
rm -f "$T/apbroken" "$T/apfail"

echo "pinned modes"
world HomeWiFi_2.4 "" down
run mode ap
check "mode ap: AP without any uplink" "$(cat "$T/active")" BaseStation-Admin
check "mode file says ap" "$(cat "$T/mode")" ap
run auto
check "the timer does not undo a pinned ap" "$(cat "$T/active")" BaseStation-Admin
run mode client
check "mode client: back on the house Wi-Fi" "$(cat "$T/active")" HomeWiFi_2.4
echo up > "$T/net"; echo 192.168.1.10/24 > "$T/eth_ip"; run auto; run auto
check "pinned client ignores a good uplink" "$(cat "$T/active")" HomeWiFi_2.4
run mode auto
check "mode auto settles at once (two checks)" "$(cat "$T/active")" BaseStation-Admin
check "auto: the AP never starts by itself at boot" "$(grep -c '^BaseStation-Admin no$' "$T/autoconnect" | tr -d ' ' | sed 's/^[1-9][0-9]*$/yes/')" yes
run off
check "off = mode client" "$(cat "$T/mode")/$(cat "$T/active")" client/HomeWiFi_2.4
check "unknown mode text reads as auto" "$(echo junk > "$T/mode"; bash "$TOOL" status | head -1)" "mode:  auto"
bash "$TOOL" mode bogus >/dev/null 2>&1; check "bad mode is refused" "$?" 2

echo
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
