# Build, flash and rollback — Heltec WiFi LoRa 32 V4 (ESP32-S3, SX1262, 915 MHz)

## 1. Toolchain (macOS shown; on Linux install arduino-cli your usual way)

```bash
brew install arduino-cli
cd basestation/firmware
make prep-esp32          # esp32 core 2.0.17 + Adafruit SSD1306/SH110X/ST7789/NeoPixel
```

`python` may not be on PATH on macOS; the BaseStation Makefile targets call
`python3` explicitly. Stock `rnodeconf` comes with `pip install rns`; the
BaseStation options need `host/rnodeconf_basestation.py`.

For the host test suite only: `brew install mbedtls@2` (same Mbed TLS 2.28
API as the ESP32 core; on Linux `libmbedtls-dev` 2.x) and run `sh host/run_tests.sh`.

## 2. Build

```bash
cd basestation/firmware
make firmware-heltec32_v4_basestation     # BaseStation build  (-DBOARD_MODEL=0x3F -DBASESTATION_ENABLED=1)
make firmware-heltec32_v4           # stock build, unchanged target
```

Outputs land in `build/esp32.esp32.esp32s3/`. Keep a copy of a build you
trust (app, bootloader, partition table, boot_app0 and a `SHA256SUMS` file)
as your rollback/field release; the steps below call that folder `$D`.

The stock target from this tree is byte-identical to a pristine checkout
except for the ESP-IDF app-descriptor hash fields (checked during development;
the verification log is not part of this repo).

## 3. Flash the BaseStation build (modified board only)

1. Identify the port: `ls /dev/cu.usbmodem*` (macOS) or `ls /dev/ttyACM*` (Linux).
2. Back up (files go to `~/.config/rnodeconf/`):
   ```bash
   rnodeconf /dev/cu.usbmodem101 --eeprom-backup
   rnodeconf /dev/cu.usbmodem101 --extract
   ```
3. Flash + register the firmware hash + show device info:
   ```bash
   make upload-heltec32_v4_basestation PORT=/dev/cu.usbmodem101
   ```
   This runs `arduino-cli upload` (bootloader, partitions, boot_app0, app;
   the EEPROM partition is untouched), waits, then
   `rnodeconf --firmware-hash <sha256>` and `rnodeconf --info`.

   **Why the hash step is mandatory:** RNode compares the running app
   partition's SHA-256 with a value stored in EEPROM (`Device.h`,
   `VALIDATE_FIRMWARE`). On mismatch it shows "firmware corrupt" and never
   brings the radio up. `--firmware-hash` stores the new value and resets.
4. If the port does not respond to the upload, enter download mode: hold
   PRG (GPIO 0), tap RST, release PRG, retry.

Manual alternative with the core's esptool (same offsets rnodeconf uses):

```bash
ESPTOOL="python3 basestation/firmware/Release/esptool/esptool.py"   # or the core's esptool_py 4.5.1
D=<folder with your saved BaseStation build>
$ESPTOOL --chip esp32s3 --port /dev/cu.usbmodem101 --baud 921600 write_flash -z \
  0x0     $D/RNode_Firmware.ino.bootloader.bin \
  0x8000  $D/RNode_Firmware.ino.partitions.bin \
  0xe000  $D/boot_app0.bin \
  0x10000 $D/RNode_Firmware.ino.bin
rnodeconf /dev/cu.usbmodem101 --firmware-hash $(python3 basestation/firmware/partition_hashes $D/RNode_Firmware.ino.bin)
```

After flashing, the device is still a normal RNode: BaseStation is off
until `--basestation-gps on`.

## 4. Rollback to stock 1.86

Either command re-flashes the official release, writes the matching
firmware hash and leaves EEPROM provisioning and radio config intact:

```bash
rnodeconf /dev/cu.usbmodem101 -u -U --fw-version 1.86      # download official 1.86 and force-install
rnodeconf /dev/cu.usbmodem101 -E -U                     # reinstall the image saved by --extract
```

Optional before rolling back: `--basestation-gps off --basestation-key-clear` so the
BaseStation bytes are cleared (stock firmware ignores them anyway).
Reticulum needs no change either way.

## 5. Versions pinned in this work

| Component | Version |
|---|---|
| RNode firmware base | 1.86 (`d39339f`), the `firmware/` folder of this repo |
| BaseStation | 0.7 (`BASESTATION_FW_VERSION`) |
| ESP32 Arduino core | 2.0.17 (ESP-IDF 4.4.7, Mbed TLS 2.28) |
| Reticulum / rnodeconf | 1.5.4 |
| Board | Heltec WiFi LoRa 32 V4, model code C8, PA build (`heltec32v4pa`) |
