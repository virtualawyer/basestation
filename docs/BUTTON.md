# Button reference — Heltec WiFi LoRa 32 V4 (PRG button, GPIO 0)

Timings are measured from press to release. Debounce is the stock 25 ms.

## BaseStation off (stock RNode behaviour, unchanged)

| Gesture | Action |
|---|---|
| Any press while the display is blanked | Wake the display only (no other action) |
| Click, under 0.7 s | Toggle Bluetooth (BLE) on/off, saved to EEPROM. Ignored while a BLE host is connected. |
| Hold 0.7 – 5 s | Deep sleep. Wake with another press (board reboots). |
| Hold 5 – 10 s | BLE pairing mode (pairing PIN shown on the OLED) |
| Hold over 10 s | Start the web console (radio stops until reboot) |
| Hold PRG while tapping RST | Bootloader / download mode (hardware, for flashing) |

## BaseStation on

| Gesture | Action |
|---|---|
| Any press while the display is blanked | Wake the display only |
| **Double-click** (two clicks under 0.7 s each, second released within 0.35 s of the first) | **Toggle GPS beaconing** on/off, saved to EEPROM. Display jumps to the BaseStation status page (`BCN 60s` / `BEACON OFF`). LED blinks twice = on, once = off. |
| Single click, under 0.7 s | Toggle Bluetooth, as stock, but delivered 0.35 s after release (the wait for a possible second click) |
| Hold 0.7 – 5 s | Deep sleep, as stock. Also cuts GNSS power; the module cold-starts after wake. Beaconing stops until reboot. |
| Hold 5 – 10 s | BLE pairing mode, as stock |
| Hold over 10 s | Web console, as stock |

Notes

- Beaconing toggled by the button is the same flag as `--basestation-beacon`; either one shows in `--basestation-status` and `--config`.
- A beacon is only transmitted when beaconing is on, a key is stored (or plain mode is explicitly allowed), the radio is up (host connected or TNC mode) and the GNSS has a fresh fix.
- The double-click window (350 ms) and the short-click limit (700 ms) are `BASESTATION_DOUBLE_CLICK_WINDOW_MS` and `BASESTATION_SHORT_CLICK_MAX_MS` in `firmware/Input.h`.
