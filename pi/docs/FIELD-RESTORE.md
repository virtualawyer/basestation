# BaseStation field restore

How to bring the BaseStation Pi back after a dead SD card, a dead board, or a bad change, with the **same mesh identity** (your node's LXMF address; set `BASESTATION_LXMF=<hash>` on your computer so the tools can check it) and the same settings. Tools live in `pi/backup/`; the short form is also on the backup stick as `RESTORE.txt`.

## What protects the node

| Layer | What | Where | How fresh |
|---|---|---|---|
| Encrypted state archive | `basestation-<host>-<UTC>.tar.zst.age`: Reticulum + LXMF identities, `mesher.db` (online SQLite copy), Mesher `config.toml` + `extensions/` + `.reticulum/` + `lxmf/`, `nomad.key`, `/etc/mesher/mesher.env`, `/etc/basestation/` (console password hash, backup config), `/etc/cloudflared/` + `/root/.cloudflared/cert.pem` (tunnel, if used), NetworkManager profiles (house Wi-Fi, BaseStation-Admin) + the netplan-eth0 file, SSH host keys, `/var/lib/basestation` (beacons.csv/.gpx), `/srv/media/Tracks`, `/srv/local/manuals`, the dashboard password file, units, udev rules, helper tools, gpsd/chrony/Caddy/Samba configs, and a manifest (versions, LXMF address, pip freeze, package list, enabled units). About 0.5 MB. | Pi `/var/backups/basestation/` (newest 4), your computer's `backups/` (newest 8, `pull-backup.sh`), a USB stick labelled **BSBACKUP** (newest 8, written whenever the stick is plugged in, and by the weekly run if it is in) | weekly (Sunday 03:30, or at the next boot if missed) + on demand |
| Recovery key | age private key: the ONLY thing that opens an archive. The Pi holds just the public key (`/etc/basestation/backup-recipient.txt`). | `keys/basestation-backup.agekey` on your computer. **Also make an offline copy** (print it, or a password manager entry): one line starting `AGE-SECRET-KEY-1`. | made once |
| Spare SD card | A full clone of the running card (OS, Docker images, maps, everything) | go-bag, labelled with its date | refresh monthly and after big changes |
| Rebuild from scratch | `pi/flash-sd.sh` + `provision.sh` (blank Pi OS card becomes a BaseStation, optionally restoring the archive) | your computer | needs internet at first boot |

Not in the archive (on purpose): maps (about 1 GB; on the clone, or `sudo meshpi-maps` with internet), weather runs (the job refills them), Docker images, Kavita's admin account, the Samba password, Bluetooth bonds, logs, `/srv/media` content.

## Grab list (go-bag)

- Spare SD card (clone), and a blank spare card for path C.
- The BSBACKUP stick (archives + `basestation-restore` + `RESTORE.txt`).
- The recovery key: paper copy or password manager.
- A USB SD-card reader, an Ethernet cable, the Pi's PSU; ideally a spare Pi 4.
- A laptop with ssh and a checkout of this repo (with `keys/` filled in); a spare Heltec V4 board.

## Pick the path

| Situation | Path |
|---|---|
| SD card dead or corrupt, Pi board fine | **A** spare card, then the newest archive on top |
| Pi board dead | **B** spare Pi + spare card (or the old card if it is fine) |
| No spare card | **C** new card from your computer with `flash-sd.sh` + restore (needs internet) |
| Pi runs but its state is broken (bad config, lost database) | **D** restore the archive in place |
| RNode board dead or bricked | **E** reflash / spare board |

Never run two cards with the same identity at once (the clone *is* the node: same LXMF address, same tunnel credentials, same SSH host keys).

### A. Spare card (fastest, offline)

1. Power off, swap in the spare card, power on. A clone made as an image grows its root partition to the card on first boot (`basestation-expand-root.service`, once).
2. Wait 2 minutes. `ssh -o HostKeyAlias=basestation.local <admin>@<pi ip>` (or `basestation.local`). Same host key as before.
3. The clone is as old as its label. Bring it up to date with the newest archive (path D), from the stick:
   ```
   sudo mkdir -p /mnt/bs && sudo mount -L BSBACKUP /mnt/bs
   A=$(ls -t /mnt/bs/basestation-backups/*.age | head -1); echo "$A"
   nano /tmp/k && chmod 600 /tmp/k        # paste AGE-SECRET-KEY-1... (or scp keys/basestation-backup.agekey over)
   sudo basestation-restore --dry-run -i /tmp/k "$A"
   sudo basestation-restore -i /tmp/k "$A"
   shred -u /tmp/k; sudo umount /mnt/bs; sudo reboot
   ```
   or from your computer: `scp backups/<newest>.age keys/basestation-backup.agekey <admin>@<pi>:/tmp/` and the same two commands.
4. Check (section "Verify").

### B. Spare Pi board

As A (with the spare card, or the old card if it still boots), then:
- The new board has **new MAC addresses**, so DHCP reservations no longer match: move the Pi's reservation on your router (and on the HaLow router, if you use one) to the new wlan0/eth0 MAC (`ip link` on the Pi shows both). Until then the Pi gets other addresses: find it with `basestation.local` or the router's client list. TCP clients (`tcp://<ip>:4242`) and the console QR codes follow the IP.
- Bluetooth bonds belong to the old adapter: re-pair the RNode from the console (Bluetooth page, PIN from the board's screen) if the BLE interface is used.
- The USB GPS and the RNode keep their names (`/dev/gps0`, `/dev/rnode0`, udev rules by USB id).

### C. New card from your computer (no spare card; needs internet at the Pi)

```
STAGE_ONLY=1 bash pi/flash-sd.sh <raspios-trixie-arm64-lite.img.xz> diskN     # dry run first if unsure
RESTORE_ARCHIVE=backups/<newest>.tar.zst.age RESTORE_KEY=keys/basestation-backup.agekey bash pi/flash-sd.sh <image.img.xz> diskN
```
(`diskutil list` for diskN on macOS; the image comes from downloads.raspberrypi.com with its `.sha256` next to it.) `flash-sd.sh` opens the archive with the key first, so a wrong key stops before the card is written. Card in the Pi, **Ethernet with internet**, RNode + GPS on USB, power. cloud-init runs `provision.sh` (10-30 min: apt, PyPI, Docker images, maps): packages, the venv with the versions in `requirements-lock.txt` plus the Mesher wheel, host tools, units, MeshPi standalone (`--standalone --no-audiobooks --media-on-sd --no-rtc --gps`), **then the restore** (identity, database, console password, tunnel, Wi-Fi), then console, weather, `!location`, admin Wi-Fi tool + guard, cloudflared (if configured), backup tools, then it shreds the key and secrets from the boot partition and starts everything. It prints the LXMF address at the end; it must match the old node. If first boot had no network: `bash pi/provision-remote.sh` (safe to repeat). Log: `/var/log/basestation-provision.log`.

Without `RESTORE_ARCHIVE` the card becomes a **new** node (new LXMF address, empty database): only for a deliberate fresh start.

By hand afterwards (not automated): `sudo smbpasswd -a <admin>` (file share password); Kavita admin account on first visit; the house Wi-Fi if no archive was restored (`nmcli dev wifi connect ...`); DHCP reservations (path B); a reboot so NetworkManager and sshd pick up restored profiles and host keys.

### D. Restore in place (running Pi)

```
sudo basestation-restore --dry-run -i /tmp/k <archive>     # checks + plan, changes nothing
sudo basestation-restore -i /tmp/k <archive>               # type RESTORE
```
What it does, in order: verifies the archive's `.sha256`, decrypts, checks every file against the archive's `SHA256SUMS`, computes the LXMF address from the archived identity and **stops unless it matches the expected address** (`--expect <hash>`; the default is `BASESTATION_LXMF` if set, else `manifest`, i.e. the address recorded in the archive itself), prints the plan; then stops cloudflared, console, weather, receiver, Mesher, rnsd; saves what is there now to `/var/backups/basestation/pre-restore-<stamp>.tgz` (undo: `sudo tar -xzf <that file> -C /`); replaces `/var/lib/mesher` and `/var/lib/basestation` wholesale (a fresh install's identity and WAL files must not survive) and overlays the rest; restores unit files, udev rules and tools only where missing (`--system all` to overwrite, `none` to skip; a netplan file is skipped when another one already configures eth0); fixes owners by name (a new Pi's `mesher` uid may differ); starts rnsd, Mesher, receiver, console, cloudflared; asks the running Mesher (`/api/v1/status`) for its address and fails if it differs. Exit 3 = files restored but Mesher's API did not answer in 90 s.

### E. RNode boards

Firmware: build it from `firmware/` (`make firmware-heltec32_v4_basestation`), or use a release build you keep with its `SHA256SUMS`. Full procedure: `docs/BUILD-FLASH-ROLLBACK.md`.

From your computer (or from the Pi with `sudo systemctl stop rnsd` first, copying `firmware/Release/esptool/esptool.py`, `partition_hashes` and the firmware files over and using the Mesher venv's python, which has pyserial):
```
alias rnc='python3 basestation/host/rnodeconf_basestation.py'      # on the Pi: the rnc alias already exists
rnc <port> --eeprom-backup                                     # first, if the board still answers
make -C basestation/firmware upload-heltec32_v4_basestation PORT=<port>
rnc <port> --basestation-key basestation/keys/nomad.key        # beacon key (GROUP destination)
rnc <port> --basestation-node-id 0x0001                        # one id per board: 0x0001, 0x0002, ...
rnc <port> --basestation-gps on                                # board resets
rnc <port> -N                                                  # the Pi's radio MUST be host-controlled (TNC-mode trap)
rnc <port> --basestation-status ; rnc <port> -i                # "Device mode: Normal (host-controlled)"
```
Gotchas: check the USB serial before flashing (it is easy to mix boards up); on macOS a board may need `RNODE_LINES_LOW=1`; Ratspeak must be quit while another program holds the port; if the upload does not start, hold PRG, tap RST, release PRG. A board meant to beacon on its own needs TNC mode with the network radio settings (915 MHz / 250 kHz / SF9 / CR5 by default). Board Wi-Fi settings are in EEPROM and survive an app-only flash; a blank board needs them set again (`rnc <port> --wifi AP --ssid <ssid> --psk <psk> --ip <ip>`).

## Verify

```
ssh <admin>@<pi> 'systemctl is-active rnsd mesher basestation-receiver basestation-console'
ssh <admin>@<pi> 'sudo -u mesher /opt/mesher/venv/bin/rnstatus --config /var/lib/mesher/.reticulum'   # RNode up, LAN, TCP 4242
curl -s -H "Authorization: Bearer $MESHER_API_KEY" http://<pi>:8777/api/v1/status   # "lxmf_address" must be your node's address
```
Console `http://<pi>/` (same password as before: the hash is restored), Mesher dashboard `:8777`, your Cloudflare tunnel hostname if you use one, a `!ping` from a phone, a beacon in `/var/lib/basestation/beacons.csv`. Then take a fresh backup: `sudo basestation-backup`.

## How clients re-add the node

- **Identity restored (paths A-D):** nothing to do. Sideband and Ratspeak keep the contact; Mesher announces on start (and every 30 min), and the first message triggers a path request. Peers, groups (weather), message history and propagation storage come back with `mesher.db` and `lxmf/`. If a phone shows the node as unreachable, wait for the announce or send `!ping`.
- **IP changed (new board, path B):** TCP clients re-point to `tcp://<new ip>:4242` (or fix the reservations); phones without mDNS rescan the console QR codes (they encode the Pi's current IP).
- **New identity (path C without an archive):** every client must re-add the node from the console's Radio page (Sideband: `lxma://` QR; Ratspeak: the RSCP1 contact-card QR) and the beacon map, groups and history start empty. Avoid this: it is what the archive is for.

## Taking the backups

- On the Pi: `sudo basestation-backup` (also `--list`, `--no-usb`); weekly by `basestation-backup.timer`; status in `/var/backups/basestation/last.json`. Config: `/etc/basestation/backup.conf` (KEEP, USB_LABEL, USB_KEEP).
- Backup stick: any USB stick, FAT32 or exFAT, **labelled BSBACKUP** (erasing and renaming it wipes the stick). Plugging it into the Pi starts a backup that lands on it (udev rule `99-basestation-backup.rules`); it also gets `basestation-restore`, `basestation-clone-image` and `RESTORE.txt`. The archives on it are encrypted; keep the key OFF the stick.
- To your computer: `bash pi/backup/pull-backup.sh [--run]` copies the newest archive into `backups/`, verifies the transfer and then the whole archive with the private key, in memory only (every file's sha256, identity present, LXMF address if `BASESTATION_LXMF` is set), and keeps the newest 8.
- Install or update the tools on the Pi: copy `pi/backup/` over and `sudo bash install.sh [--run]`.

## Spare SD card (clone)

`basestation-clone-image` copies the running card while the node keeps working: same MBR disk id (so `cmdline.txt` and `fstab` PARTUUIDs match), FAT32 `bootfs` at the original offset, ext4 `rootfs`, rsync of both filesystems, then a consistency pass with rnsd/Mesher/receiver stopped for about 10 s (database and identities), `e2fsck` of the result. It leaves `/srv/local/weather` out (`--with-weather` keeps it). Equivalent to RonR's image-backup, with nothing to download.

Two ways, both writing a card:

1. **Straight onto a card on the Pi** (simplest): put the spare card in a USB reader on the Pi, `lsblk` to find it (e.g. `/dev/sda`; never `mmcblk0`), then
   `sudo basestation-clone-image --device /dev/sda` and type the device name to confirm. Root fills the whole card.
2. **Image file, written from your computer:**
   ```
   ssh <admin>@<pi> 'sudo basestation-clone-image --zstd --yes'      # ~9 GB scratch on the Pi's SD, ~4 GB .img.zst
   ssh <admin>@<pi> 'sudo cat /var/backups/basestation/clone/basestation-clone-<date>.img.zst' > basestation-clone-<date>.img.zst
   ssh <admin>@<pi> 'sudo cat /var/backups/basestation/clone/basestation-clone-<date>.img.zst.sha256' > basestation-clone-<date>.img.zst.sha256
   bash pi/backup/write-spare-card.sh basestation-clone-<date>.img.zst diskN    # refuses internal disks, asks for the disk name
   ssh <admin>@<pi> 'sudo rm /var/backups/basestation/clone/*'                  # the image holds every key in the clear
   ```
   An image's root partition is just big enough; the clone grows it to the card on its first boot.

Label the card with the date, keep it in the go-bag, treat it like the Pi itself (every key on it is in the clear). Refresh it monthly or after big changes; between refreshes the weekly archive covers the state (path A step 3).

## Drill (no live Pi touched)

`bash pi/backup/tests/run-in-docker.sh` runs the tests in a Debian trixie arm64 container (the Pi's userland): backup of a fake node (online SQLite copy of uncheckpointed WAL writes, excludes, manifest, retention), restore dry run (changes nothing), restore into a scratch root and over a fake fresh install (identity, WAL removal, overlay vs replace, `--system` modes, netplan skip, snapshot), restore to `/` itself, wrong key / wrong address / damaged / tampered archives (nothing touched), owners by name after a uid change, service stop/start order with a fake Mesher API, and the clone image (disk id, partition layout, contents, expand unit, fsck). With `REAL_ARCHIVE=backups/<newest>.age REAL_KEY=$PWD/keys/basestation-backup.agekey BASESTATION_LXMF=<hash>` it also restores your real archive and checks the address and the database.
