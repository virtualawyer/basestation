# BaseStation Pi (Raspberry Pi 4 base station)

A Pi 4 running Raspberry Pi OS Lite (64-bit, trixie) as the fixed Reticulum node for the BaseStation beacons:

| Service | What | Where |
|---|---|---|
| `rnsd` | Reticulum shared instance, transport on, AutoInterface on the LAN, TCP server on :4242 (for clients without auto-discovery, e.g. Ratspeak), the RNode on `/dev/rnode0` or over BLE | `/var/lib/mesher/.reticulum/config` |
| `mesher` | Mesher: dashboard + API, BaseStation beacon map, LXMF propagation node | `http://basestation.local:8777/`, config `/var/lib/mesher/config.toml`, API key `/etc/mesher/mesher.env` |
| `basestation-receiver` | `basestation_receiver.py` logging every beacon | `/var/lib/basestation/beacons.csv` + `.gpx` |

All three run as the system user `mesher` (one Reticulum config dir, one venv `/opt/mesher/venv` with rns + lxmf pinned in `boot/basestation/requirements-lock.txt`). Mesher and the receiver are `PartOf=rnsd.service`: stopping or restarting rnsd takes them along. A udev rule (`99-rnode.rules`) names the Heltec V4 `/dev/rnode0`; rnsd retries the port every 5 s by itself, so hot-plugging works.

Login: the admin user and password you set in `keys/pi-secrets.env` (`PI_ADMIN_USER`, `PI_ADMIN_PASSWORD`); add `PI_SSH_PUBKEY` for key-only SSH. Hostname `basestation`, timezone `PI_TIMEZONE` (default UTC), Ethernet (Wi-Fi block commented out in `boot/network-config`).

## Files

- `boot/user-data` + `boot/network-config` -- cloud-init first-boot config (Pi OS trixie no longer reads `custom.toml`): hostname, user, SSH key, Ethernet, and a `runcmd` that runs `provision.sh` once the network is up. `flash-sd.sh` fills the `@PI_...@` placeholders.
- `boot/basestation/` -- provisioning payload copied to the card's boot partition: `provision.sh`, `reticulum.config`, `config.toml` (Mesher), `requirements-lock.txt`, `units/` (rnsd, mesher, receiver, cloudflared, udev). `flash-sd.sh` adds the host tools, the Mesher wheel, the MeshPi bundle, console, weather, `!location`, admin Wi-Fi tool + guard, an optional cloudflared config, backup tools, and either a backup archive + its key (`RESTORE_ARCHIVE`/`RESTORE_KEY`, the field-replacement case) or `nomad.key` + `mesher.env` + `console.env` + `admin-wifi.env` + `admin.env` (a new node); `provision.sh` shreds all of those from the card once installed.
- `flash-sd.sh <image.img.xz> <diskN>` -- verifies the image, stages the payload inside it, writes the card (sudo for dd only, refuses internal disks). `STAGE_ONLY=1` stops before dd. Reads secrets from `../keys/pi-secrets.env` (relative to this folder); the Mesher wheel and MeshPi bundle default to sibling `mesher/` and `meshpi/` checkouts next to this repo (override with `MESHER_WHEEL=` and `MESHPI_TGZ=`).
- `backup/` -- encrypted backup, restore and spare-card clone; runbook `docs/FIELD-RESTORE.md` (section below).
- `provision-remote.sh [host]` -- from your computer: `ssh <admin>@basestation.local sudo bash /boot/firmware/basestation/provision.sh`.

## Bring-up

1. `bash pi/flash-sd.sh <image.img.xz> <diskN>` (card wiped). Use a current Raspberry Pi OS Lite 64-bit (trixie) image. To rebuild an existing node (same LXMF address and settings) add `RESTORE_ARCHIVE=<archive>.tar.zst.age RESTORE_KEY=<path to your backup .agekey>`; without it the card becomes a new node.
2. Card in the Pi, Ethernet with internet, RNode + USB GPS on USB, power. First boot resizes the card, applies user-data and runs `provision.sh` by itself (apt, PyPI, Docker images, then the offline maps if `MAP_BBOX` is set: 10-30 min). Logs: `/var/log/basestation-provision.log`, `/var/log/cloud-init-output.log`.
3. If step 2 did not finish (no internet at first boot, for example): `bash pi/provision-remote.sh`, or on the Pi `sudo bash /boot/firmware/basestation/provision.sh`. Both are safe to repeat. The on-card run is best effort; `provision.sh` waits for DNS, but `provision-remote.sh` is the reliable path.
4. Check: `ssh <admin>@basestation.local basestation-status`, then open `http://basestation.local:8777/` and paste the API key.
5. Field test: walk a beacon board outside; beacons appear on the Mesher map and in `/var/lib/basestation/beacons.csv`.

`basestation.local` only resolves when your computer is on the same network as the Pi.

## RNode maintenance from the Pi

```
sudo systemctl stop rnsd          # frees the serial port (Mesher + receiver stop too)
rnc /dev/rnode0 --basestation-status  # alias for /opt/mesher/venv/bin/python /opt/basestation/host/rnodeconf_basestation.py
sudo systemctl start rnsd
```

## Remote GUI

- Mesh side: Mesher dashboard `http://basestation.local:8777/` (paste the API key once): Config section edits Mesher's config.toml and the Reticulum config (interfaces) live.
- OS side (optional): `sudo apt install cockpit` gives `https://basestation.local:9090` (services, logs, network, terminal, updates; log in as the admin user). Raspberry Pi Connect would also work but relays through raspberrypi.com, which this build avoids.

## MeshPi layer

The same Pi also runs the MeshPi stack (separate `meshpi` repo, bundle unpacked at `/opt/meshpi-src`) in **standalone** mode: no hub, tunnel, firewall, backup or sync; Audiobookshelf and Jellyfin left out; media on the SD card under `/srv/media` until a removable drive is added.

| Service | Where |
|---|---|
| Dashboard / launcher | `http://basestation.local:8765`; password in `keys/pi-secrets.env` (DASH_PASSWORD) |
| Wiki (Kiwix) | `http://wiki.basestation.local` / `:8080` (sleeps until a .zim lands in `/srv/media/kiwix`) |
| Books (Kavita) | `http://books.basestation.local` / `:5000` (create the admin account on first visit; libraries point at `/books`) |
| Maps (MapLibre + PMTiles) | `http://maps.basestation.local` / `http://<ip>/maps/`; three modes: street, hillshade, topo (contour lines computed in the browser by maplibre-contour from z/x/y terrain tiles that `meshpi-tiles.service` = `pmtiles serve` provides on 127.0.0.1:8081 behind Caddy `t/`); region = the bbox you give `meshpi-maps` (`MAP_BBOX`), in `/srv/local/maps`; `sudo meshpi-maps` refreshes; `tiles/tiles.json` tells the viewer which archives to use |
| Files (Samba, read-only) | `smb://basestation.local/Media`, the admin user, same password as the console |
| OS console (Cockpit) | `https://basestation.local:9090`, the admin user |

Install command: `sudo bash install.sh --standalone --hostname basestation --no-audiobooks --media-on-sd --no-rtc`. With a drive: move `/srv/media/*` onto it (ext4) and re-run with `--media-device /dev/sdXN`; with a DS3231 RTC: re-run without `--no-rtc`; with a MeshPi hub: enrol with `meshpi-hub add-pi basestation --usb` and run the normal `recover.sh` path (tunnel, firewall, backups, sync).

## USB GPS

A u-blox USB receiver (`/dev/ttyACM0`) is pinned to `/dev/gps0` by `/etc/udev/rules.d/98-gps.rules`; `gpsd` serves it on 127.0.0.1:2947 (`gpspipe -w -n 10` for the JSON fix, `cgps` for a live view) and `chrony` (replaces systemd-timesyncd) reads gpsd's shared memory as refclock `GPS`, marked `noselect` until its offset is measured; NTP wins whenever the internet is reachable. Equivalent MeshPi option: `--gps`.

## BaseStation Console

`pi/console/`: a tablet-first control panel so nothing on the node needs the CLI. Python standard library only (`console.py`), runs as root (`basestation-console.service`, port 8766), served as the front door at `http://basestation.local/` through MeshPi's Caddy (install.sh rewrites the two `8765` proxies to `8766`; the MeshPi launcher stays on `:8765`). Password: `CONSOLE_PASSWORD` in `keys/pi-secrets.env` (stored hashed in `/etc/basestation/console.json`; change with `sudo python3 /opt/basestation-console/console.py set-password`, or from Settings, System on the tablet; every session is dropped).

- **Command Center** (home): one tile per capability with a live status badge; a **Ratspeak** tile shows the node's contact-card QR (Mesher answers `!help`, `!ping`, `!status` in the chat); every service tile carries a small QR of its address (the Pi's LAN IP, so phones without mDNS can open it; the Mesh tile encodes the LXMF address): Map, Mesh (Mesher), Radio, Wiki, Books, Files, Wi-Fi, Bluetooth, GPS, Storage, Services, System, Network, Weather, Messages, Roll call, Uplink. Day and night themes (follows the device, toggle under System).
- **Settings** (sidebar): Wi-Fi scan/join/forget/hidden; Radio page shows two QR codes of the node's LXMF address (route `/api/qr.svg`): `lxma://<hash>` for Sideband and a **Ratspeak contact card** (`RSCP1:<name b64url>:<lxmf hash>:<identity hash>:<64-byte public key b64url>`, format from github.com/ratspeak/Ratspeak) built on the Pi from Mesher's identity file; Bluetooth power, scan, pair (passkey/PIN shown on screen), connect, remove; Radio status (RNode, rnsd, Mesher interfaces, last beacons) and the BaseStation board settings (beacon, GPS, interval, node id, TNC/host mode: stops rnsd, writes with rnodeconf_basestation, restarts); GPS fix + chrony sources; Storage (SD usage, media location, USB drives, "Use as media drive"); Services (units + containers start/stop/restart/log); System (reboot, shutdown, password, links to Cockpit, Launcher, Mesher, theme).
- **Network** page (`/api/network`): the four PACE tiers (P uplink with gateway ping, A LAN discovery peers and TCP clients, C LoRa with noise and airtime, E beacon logger), the uplink card, the mesh entry points (TCP entry `tcp://<ip>:4242`, LXMF address, Sideband and Ratspeak QR, hosted propagation node) and every door into the node probed on localhost with Open and QR buttons.
- **The node on the map:** the console writes `/opt/meshpi/state/maps/viewer/node.json` every 10 s from gpsd; the map viewer draws the node as a pulsing marker (amber when the fix is stale) and auto-centres on first load; `/maps/#lat,lon` centres anywhere.
- Security: session cookie (HttpOnly, SameSite=Strict), `X-Console: 1` header required on every POST, every argument validated and passed as argv, static files sandboxed. LAN only; no TLS (Caddy serves plain HTTP; Cockpit is the TLS entry if needed).
- Tests: `python3 -m unittest discover -s pi/console/tests` (every command faked); `python3 pi/console/tests/dev_server.py` serves the UI on localhost with fake data for design work.
- Install/update on the Pi: copy `pi/console/` over and `sudo bash install.sh [--password ...]`. The card payload (`flash-sd.sh`) ships it and `provision.sh` installs it on first boot.

## RNode over Bluetooth LE

RNS drives an RNode over BLE (`port = ble://<name>`) only when the OS already holds a **bond** with it; it refuses unbonded devices. The RNode shows a pairing PIN on its OLED and the Pi must type it, so the console's Bluetooth pairing dialog has a PIN field. Sequence: on the board, BLE on and pairing mode (`rnc <port> --bluetooth-pair` or the board's pairing prompt); console, Bluetooth, Scan, Pair "RNode XXXX", type the PIN from the screen; then set `enabled = Yes` on `[[BaseStation RNode BLE]]` in the Reticulum config (Mesher dashboard, Config, Reticulum, or the file) and restart rnsd. Keep the USB interface and the BLE interface from being enabled together for the same board. `bleak` is installed in the venv. **Gotcha:** a device bluez keeps connected does not advertise, and RNS finds an RNode only by scanning, so after pairing the Pi must `bluetoothctl disconnect` it; the console's pairing job does that automatically for names starting with "RNode".

## Radio settings and Ratspeak

Ratspeak's RNode dialog applies a region/preset (default americas / medium_fast = 250 kHz, SF 9) that overrides the values you type. The node defaults match it: **915 MHz, 250 kHz, SF 9, CR 5** (rnsd config, payload template). Set the BaseStation boards' stored TNC radio config to the same values (`rnc <port> --freq 915000000 --bw 250000 --sf 9 --cr 5`) and any desktop Reticulum config that talks to the node. If you prefer other values, Ratspeak needs preset **Custom**. 915 MHz is for the Americas ISM band: use the frequency that is legal where you operate.

**Interface mode:** the RNode stanza deliberately has no `mode` line. `gateway` does not stop LAN announces being relayed over LoRa, and `access_point` also drops Mesher's and the receiver's own announces (shared-instance clients). Default `full` plus `announce_cap` is the flood guard. Ratspeak desktop must be quit while another program uses the same RNode: it holds the serial port.

## Client kit

`pi/docs/clients/build.py` generates the client kit into `pi/docs/clients/out/`: six self-contained HTML pages (index, Sideband Android, Sideband desktop, Ratspeak, HaLow laptop, HaLow pocket bridge; inline CSS, day/night) and three yes/no flowcharts as inline and standalone SVG (reach the node, which PACE tier, message stuck). Rebuild with `--host <ip> --halow <ssid>` and `BASESTATION_LXMF=<hash>` for your node. `install.sh` copies the kit to `/srv/local/manuals/clients/` and removes MeshPi's Caddy `/manuals/` route so `/manuals/` on port 80 reaches the console.

## Weather download

`pi/weather/basestation_weather.py` (stdlib, runs as `mesher`, unit `basestation-weather.service`, timer `basestation-weather.timer` every half hour; the job itself decides whether the 05:30, 11:30 or 17:30 local slot still needs a run, so a missing uplink retries for free). Configure it in `/etc/basestation/weather.env`: `WEATHER_LAT`, `WEATHER_LON` (fallback when GPS has no fix), `WEATHER_TZ`, optional `WEATHER_BBOX` and `WEATHER_BULLETIN_URL` (a national weather service text page; skipped when empty). Gate: one small Open-Meteo request; no answer = no run, nothing written. Products, each failing on its own: Open-Meteo 3-day forecast for the GPS position, the national bulletin, NHC tropical outlooks in June to November, a GOES-East GeoColor still, and map tiles: NASA GIBS layers (GOES-East GeoColor, infrared, IMERG rain rate, air mass and others) and RainViewer radar, each as an animation loop of up to 6 frames under `/srv/local/weather/<stamp>/tiles/<key>/<frame>/`; six runs kept with a `latest` symlink and `state.json`. Digest: a short line posted to Mesher group **clima** only when the forecast body changed. `tools/build_towns.py` builds `towns.json` (the place names the digest uses) from the node's own offline map. The console serves `/weather/` read-only with no login (the map needs it) and has Weather and Messages pages; the MeshPi map viewer has a **Weather** dropdown with the loop. Tests: `python3 -m unittest discover -s pi/weather/tests`.

## Not done yet / decide for your node

- No firewall on the Pi (home LAN only). Mesher binds 0.0.0.0:8777 behind the API key. MeshPi's nftables ruleset arrives with hub enrolment.
- No RTC by default; time comes from NTP when the LAN has internet, and from the USB GPS via chrony once `noselect` is dropped in `/etc/chrony/conf.d/gps.conf`.
- Propagation node is on (`[propagation] enabled = true`); switch it off in config.toml if the Pi is not meant to store others' LXMF traffic.

## Backup and field restore

`pi/backup/` (installed on the Pi with `sudo bash install.sh`; runbook `pi/docs/FIELD-RESTORE.md`):

- `basestation-backup` (root, `basestation-backup.timer` Sunday 03:30, Persistent): one **age**-encrypted archive `basestation-<host>-<UTC>.tar.zst.age` (+ `.sha256`, about 0.5 MB) of the node's irreplaceable state: both Reticulum/LXMF identities, `mesher.db` through SQLite's online backup API, Mesher config + extensions + `.reticulum/` + `lxmf/`, `nomad.key`, `mesher.env`, console password hash, tunnel config + credentials, Wi-Fi/Ethernet profiles, SSH host keys, beacon logs, tracks, manuals, dashboard password file, units, udev rules, helper tools, and a manifest (versions, LXMF address, pip freeze, packages). Kept: newest 4 in `/var/backups/basestation/`, newest 8 on a USB stick labelled **BSBACKUP** (plugging it in starts a backup that lands on it, plus the restore tool and `RESTORE.txt`). Why age, not restic: the Pi only needs the **public** key (`backup/backup-recipient.txt`) to encrypt, so the private key never lives on the Pi (keep `keys/basestation-backup.agekey` on your computer and a second copy elsewhere); one self-contained file per generation, no repository or password on the node, works fully offline; the state is small, so dedup buys nothing.
- `pull-backup.sh` (your computer): newest archive into `backups/`, transfer checksum, then a full in-memory check with the private key (every file's sha256, identity, and the LXMF address when `BASESTATION_LXMF` is set); keeps 8.
- `basestation-restore`: checks first (checksums; the LXMF address computed from the archived identity must match `BASESTATION_LXMF` if set, else the manifest), then stops cloudflared, console, receiver, Mesher, rnsd, snapshots the current state, replaces `/var/lib/mesher` + `/var/lib/basestation`, overlays the rest, units/tools only where missing, owners by name, starts everything again and asks Mesher's API for its address. `--dry-run`, `--root DIR` (scratch tree), `--no-start` (provision.sh uses it).
- `basestation-clone-image`: live clone of the SD card to an image file (minimal, grows on first boot) or straight onto a card in a USB reader (`--device`); `write-spare-card.sh` writes an image from your computer.
- Tests: `bash pi/backup/tests/run-in-docker.sh` (Debian trixie arm64 container; `REAL_ARCHIVE=... REAL_KEY=...` also restores a real archive).

## Community features

What sets this node apart from a library box: it talks, knows where people are, and raises the alarm. Each folder has its own `install.sh` and tests, and `flash-sd.sh` + `provision.sh` install them on a rebuilt card.

| Feature | Folder | How it is used |
|---|---|---|
| **Check-in roll call, SOS, geofences** (Mesher extension `safety`) | `safety/` | Mesh commands `!ok [note]`, `!need <what>`, `!sos [what]`, `!roster`, `!rollcall [min\|stop]`; free-text "sos/mayday/emergency" escalates like `!sos`. Console **Roll call** page: roster board, start/end a roll call, who gets alerts, SMS numbers and kinds, geofences (circle, watches beacons / Sideband peers / TAK users, alert on leave/enter, 10 % hysteresis). Alerts go to the ticked peers over the mesh (default: admins of group `rollcall`), by SMS through Mesher's voip.ms bridge, and to phones via ntfy/apprise. Settings `/var/lib/mesher/safety.json`, state `safety.db` (both in the backup). An alert the phone has not confirmed within `pickup_after_minutes` (default 5), or that failed, is filed in the node's own LXMF propagation store so the phone gets it on its next sync, provided Sideband/Ratspeak use this node as their propagation node. |
| **Pages over LoRa** (NomadNet node, extension `pages`) | `pages/` | Node address derived from Mesher's identity (so it survives a restore): index, weather, roll call board, alerts, node, help, built on request. |
| **TAK** (extension `tak`) | `tak/` | Node, beacons, Sideband positions and SOS markers as CoT on Mesh SA multicast 239.2.3.1:6969 and a TCP stream on :8087 (ATAK: add server `<ip>:8087` TCP); TAK users come back, go through the geofences, show on the Uplink page. Multicast may not cross every Wi-Fi router. |
| **Uplink window** (`basestation-uplink.timer`, every 30 min, root) | `uplink/` | Only when the internet answers: daily `apt-get` download of updates (never installs) + rns/lxmf PyPI check; weekly newer ZIMs for each `/srv/media/kiwix/*.zim`; monthly basemap re-cut from the newest Protomaps build. Quakes (USGS, M4+, 300 km) and disasters (GDACS) come from Mesher's own feeds, posting to the open group `alerts` (`!join alerts`). Console **Uplink** page. |
| **Guest welcome page / captive portal** | `portal/` | Splash at `http://<pi>/manuals/welcome/index.html` (no login): SOS how-to, app guides, node and pages addresses, TAK/RNS doors; with openNDS's `tok` it shows "Continue to the internet". `opennds-setup.sh` runs ON the OpenWrt (HaLow) router (FAS level 0 to the Pi; Pi and trusted MACs bypass); the router firmware must accept `opkg install opennds`. |
| **Meshtastic / MeshCore bridge** | `meshbridge/` | mesh-api (mr-tbot, GPL-3.0, tarball sha256-pinned) built as a local image, web UI on 127.0.0.1:5100 only, stopped by default. With a Meshtastic or MeshCore board on USB: `sudo basestation-meshbridge candidates`, then `sudo basestation-meshbridge on --serial <serial> [--network meshcore]` pins it as `/dev/meshradio0` (and keeps it from becoming `/dev/rnode0`), starts mesh-api and links Mesher group `mesh` with channel 0. |

To finish on your node: tick who gets alerts on the Roll call page; SMS needs Mesher's voip.ms bridge switched on (`docs/sms-bridge.md` in the Mesher repo) and numbers on the Roll call page; run `portal/opennds-setup.sh` on the router; attach a Meshtastic/MeshCore board for the bridge. Shared installer helper: `lib/mesher-ext.sh`.

## Hang diagnostics

`hardening/` installs a persistent journal capped at 64 MB, a hardware watchdog (15 s) and `basestation-heartbeat.timer`: one journal line every 5 min with gateway ping, wlan0/eth0 state and address, Wi-Fi signal, temperature, throttling, free memory and load. After an outage: `journalctl -b -1 -e` and `journalctl -b -1 -t basestation-heartbeat`. A frozen kernel is reset by the watchdog within 15 s, so a boot log that simply stops points at a power loss or an SD stall; a weak Wi-Fi uplink (below about -80 dBm) shows up as association rejects and lost DHCP leases in the heartbeat lines.
