// BaseStation — optional standalone GNSS beacon extension for the RNode firmware.
//
// This file is only compiled when the build passes -DBASESTATION_ENABLED=1
// (Makefile target firmware-heltec32_v4_basestation). Everything in here is
// additionally gated at runtime by the EEPROM byte ADDR_CONF_BASESTATION, so a
// freshly flashed device behaves exactly like a stock RNode until
// BaseStation is switched on with rnodeconf.
//
// Contents:
//   - GNSS module (Heltec L76K) power, UART, probe, NMEA parsing, GPS state
//   - persistent configuration mirror (mode, beacon, interval, node id, key)
//   - beacon scheduler that hands finished Reticulum packets to the stock
//     RNode TX queue (CSMA, airtime limits and radio state all still apply)
//   - passive decoding of beacons received from other BaseStation nodes
//   - GNSS duty-cycling between beacons for long intervals
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.

#ifndef BASESTATION_H
  #define BASESTATION_H

  #if BASESTATION_ENABLED

    #ifndef HAS_BASESTATION_GNSS
      #error "BASESTATION_ENABLED is set, but this board has no BASESTATION GNSS pin definitions (see Boards.h)"
    #endif

    #include <HardwareSerial.h>
    #define BASESTATION_HAVE_MBEDTLS 1
    #include "basestation_codec.h"

    #define BASESTATION_FW_VERSION "0.7"

    // ---------------------------------------------------------------
    // Defaults and limits
    // ---------------------------------------------------------------
    #define BASESTATION_ENABLE_BYTE        0x73      // same convention as CONF_OK_BYTE
    #define BASESTATION_DEFAULT_INTERVAL   60        // seconds
    #define BASESTATION_MIN_INTERVAL       10
    #define BASESTATION_MAX_INTERVAL       3600
    #define BASESTATION_DEFAULT_PAGE_S     4         // OLED page rotation while enabled (stock is 4 s)
    #define BASESTATION_MIN_PAGE_S         1
    #define BASESTATION_MAX_PAGE_S         60
    #define BASESTATION_FIX_STALE_MS       10000     // a fix older than this is never used
    #define BASESTATION_NMEA_MAX           96        // longest NMEA sentence we accept
    #define BASESTATION_UART_READ_BUDGET   64        // bytes drained per loop() pass
    #define BASESTATION_BEACON_RETRY_MS    5000      // re-check interval when a beacon could not be sent
    #define BASESTATION_PEER_STALE_MS      3600000UL // forget a peer after an hour

    // GNSS duty-cycling: only for long intervals, wake this long before the beacon
    #define BASESTATION_DUTY_MIN_INTERVAL  120       // seconds
    #define BASESTATION_DUTY_WAKE_LEAD_MS  30000
    #define BASESTATION_DUTY_MIN_SLEEP_MS  20000

    // GNSS module state machine
    #define BASESTATION_GNSS_OFF           0x00      // BaseStation disabled, module unpowered
    #define BASESTATION_GNSS_PROBING       0x01      // powered, waiting for first sentence
    #define BASESTATION_GNSS_PRESENT       0x02      // sentences arriving
    #define BASESTATION_GNSS_ABSENT        0x03      // nothing heard, module unpowered, retry later
    #define BASESTATION_GNSS_STANDBY       0x04      // duty-cycled between beacons

    #define BASESTATION_PROBE_WARMUP_MS    1200      // L76K needs ~1 s after power before it talks
    #define BASESTATION_PROBE_STEP_MS      3000      // time spent on each wiring/baud combination
    // Auto-detection cycles baud (9600/115200/38400) x UART pin order x WAKE
    // polarity x EN polarity = 24 combinations; the working one is kept.
    #define BASESTATION_PROBE_BAUDS_N      3
    #define BASESTATION_PROBE_COMBOS       (BASESTATION_PROBE_BAUDS_N * 2 * 2 * 2)
    #define BASESTATION_PRESENT_TIMEOUT_MS 20000     // module went silent while running
    #define BASESTATION_CONFIGURE_DELAY_MS 5000      // send PCAS configuration only after stable output

    // Debug: raw UART ring + event log, readable with rnodeconf --basestation-uart
    #define BASESTATION_RING_LEN           240
    #define BASESTATION_EVENTS_MAX         24
    #define BASESTATION_EV_COMBO           0x01   // arg = combo index
    #define BASESTATION_EV_PROBE_SENT      0x02
    #define BASESTATION_EV_FIRST_NMEA      0x03   // arg = combo
    #define BASESTATION_EV_PRESENT         0x04
    #define BASESTATION_EV_CONFIGURED      0x05
    #define BASESTATION_EV_SILENT          0x06   // arg = seconds since last sentence
    #define BASESTATION_EV_ABSENT          0x07   // arg = misses
    #define BASESTATION_EV_L76K            0x08
    #define BASESTATION_EV_STANDBY         0x09
    #define BASESTATION_EV_WAKE            0x0A
    #define BASESTATION_ABSENT_RETRY_MS    60000     // re-probe interval after a miss
    #define BASESTATION_ABSENT_RETRY_MAX   3         // after this many misses retry every 5 min
    #define BASESTATION_ABSENT_RETRY_SLOW  300000

    // Fix classification
    #define BASESTATION_FIX_NONE           0x00
    #define BASESTATION_FIX_2D             0x02
    #define BASESTATION_FIX_3D             0x03

    // Why the last beacon attempt did not go out (status/diagnostics)
    #define BASESTATION_SKIP_NONE          0x00
    #define BASESTATION_SKIP_RADIO_OFF     0x01
    #define BASESTATION_SKIP_NO_FIX        0x02
    #define BASESTATION_SKIP_NO_KEY        0x03
    #define BASESTATION_SKIP_QUEUE_FULL    0x04

    // ---------------------------------------------------------------
    // Persistent configuration mirror (loaded from EEPROM at boot)
    // ---------------------------------------------------------------
    bool     basestation_enabled        = false;
    bool     basestation_beacon_enabled = false;
    bool     basestation_plain_allowed  = false;   // allow unencrypted beacons (diagnostics)
    uint16_t basestation_interval       = BASESTATION_DEFAULT_INTERVAL;
    uint16_t basestation_node_id        = 0xFFFF;  // 0xFFFF = derive from device hash
    uint8_t  basestation_page_s         = BASESTATION_DEFAULT_PAGE_S;
    uint8_t  basestation_key[BASESTATION_KEY_LEN];
    uint8_t  basestation_dest[BASESTATION_DEST_LEN];     // GROUP destination hash derived from the key (host-computed)
    bool     basestation_key_present    = false;   // key AND destination hash stored

    // ---------------------------------------------------------------
    // GPS state
    // ---------------------------------------------------------------
    struct BaseStationGpsState {
      uint8_t  fix;          // BASESTATION_FIX_*
      bool     rmc_valid;    // last RMC status == 'A'
      int32_t  lat_e7;       // degrees * 1e7, north positive
      int32_t  lon_e7;       // degrees * 1e7, east positive
      int32_t  alt_cm;       // metres above MSL * 100
      uint16_t speed_cms;    // cm/s
      uint16_t course_cdeg;  // degrees * 100
      uint8_t  sats;
      uint16_t hdop_x10;
      uint32_t utc_epoch;    // seconds since 1970-01-01, 0 if unknown
      uint8_t  hh, mm, ss;
      uint8_t  day, mon;
      uint16_t year;
      uint32_t last_fix_ms;  // millis() at last valid RMC with fix
      uint32_t last_nmea_ms; // millis() at last checksum-valid sentence
      uint32_t nmea_count;   // checksum-valid sentences seen
      uint32_t rmc_count;
    };
    BaseStationGpsState basestation_gps;

    uint8_t  basestation_gnss_state       = BASESTATION_GNSS_OFF;
    uint32_t basestation_gnss_state_since = 0;
    uint32_t basestation_gnss_last_probe  = 0;
    uint8_t  basestation_gnss_misses      = 0;
    bool     basestation_gnss_probed      = false;
    bool     basestation_gnss_configured  = false;
    bool     basestation_gnss_l76k        = false;   // answered the $PCAS06 probe

    HardwareSerial BaseStationGNSS(1);

    static const uint32_t basestation_probe_bauds[BASESTATION_PROBE_BAUDS_N] = { 9600, 115200, 38400 };
    uint8_t  basestation_probe_combo      = 0;       // current/last combination index
    uint32_t basestation_probe_step_since = 0;
    uint32_t basestation_uart_bytes       = 0;       // raw bytes seen on the GNSS UART since boot
    uint32_t basestation_gnss_baud        = 0;       // detected baud (0 = not detected)
    uint8_t  basestation_gnss_pincfg      = 0;       // bit0 RX/TX swapped, bit1 WAKE active LOW, bit2 EN active HIGH
    bool     basestation_gnss_cfg_known   = false;
    uint32_t basestation_present_since    = 0;

    uint8_t  basestation_uart_ring[BASESTATION_RING_LEN];
    uint16_t basestation_uart_ring_pos    = 0;
    uint16_t basestation_uart_ring_fill   = 0;
    struct BaseStationEvent { uint8_t code; uint8_t arg; uint16_t t_s; };
    BaseStationEvent basestation_events[BASESTATION_EVENTS_MAX];
    uint8_t  basestation_events_n         = 0;
    static void basestation_event(uint8_t code, uint8_t arg) {
      if (basestation_events_n >= BASESTATION_EVENTS_MAX) {              // keep the newest, drop the oldest
        memmove(&basestation_events[0], &basestation_events[1], sizeof(BaseStationEvent) * (BASESTATION_EVENTS_MAX - 1));
        basestation_events_n = BASESTATION_EVENTS_MAX - 1;
      }
      uint32_t t = millis() / 1000; if (t > 0xFFFF) t = 0xFFFF;
      basestation_events[basestation_events_n].code = code; basestation_events[basestation_events_n].arg = arg; basestation_events[basestation_events_n].t_s = (uint16_t)t;
      basestation_events_n++;
    }

    char    basestation_nmea_buf[BASESTATION_NMEA_MAX+1];
    uint8_t basestation_nmea_len = 0;
    bool    basestation_nmea_in_sentence = false;

    // ---------------------------------------------------------------
    // Beacon scheduler state
    // ---------------------------------------------------------------
    uint32_t basestation_next_beacon_ms  = 0;
    uint32_t basestation_last_beacon_ms  = 0;
    uint16_t basestation_beacon_seq      = 0;
    uint32_t basestation_beacons_sent    = 0;
    uint32_t basestation_beacons_skipped = 0;
    uint8_t  basestation_last_skip       = BASESTATION_SKIP_NONE;
    uint8_t  basestation_pkt[BASESTATION_PACKET_MAX];

    // Last beacon heard from another BaseStation node
    basestation_beacon_t basestation_peer;
    bool     basestation_peer_seen       = false;
    uint32_t basestation_peer_rx_ms      = 0;
    int      basestation_peer_rssi       = -292;
    uint32_t basestation_peers_rx        = 0;   // decoded beacons
    uint32_t basestation_peers_bad       = 0;   // our destination, but HMAC/decrypt failed

    #if HAS_DISPLAY
      extern int page_interval;          // Display.h, stock page rotation period in ms
    #endif
    void basestation_apply_page_interval() {
      #if HAS_DISPLAY
        if (basestation_enabled) page_interval = (int)basestation_page_s * 1000;
      #endif
    }

    // Provided by RNode_Firmware.ino (inserts into the stock TX queue)
    bool basestation_queue_packet(const uint8_t* data, uint16_t len);
    // Provided by Device.h (device hash, used for the automatic node id)
    extern uint8_t dev_hash[];
    #if HAS_WIFI
      bool wifi_host_is_connected();
    #endif

    // ---------------------------------------------------------------
    // Small helpers
    // ---------------------------------------------------------------
    static inline void basestation_set_gnss_state(uint8_t s) {
      basestation_gnss_state = s;
      basestation_gnss_state_since = millis();
    }

    bool basestation_fix_valid() {
      if (!basestation_enabled) return false;
      if (basestation_gnss_state != BASESTATION_GNSS_PRESENT) return false;
      if (basestation_gps.fix < BASESTATION_FIX_2D || !basestation_gps.rmc_valid) return false;
      if (basestation_gps.last_fix_ms == 0) return false;
      if (millis() - basestation_gps.last_fix_ms > BASESTATION_FIX_STALE_MS) return false;
      if (basestation_gps.lat_e7 == 0 && basestation_gps.lon_e7 == 0) return false;
      return true;
    }

    // Age of the last valid fix in seconds, 0xFFFF if none.
    uint16_t basestation_fix_age_s() {
      if (basestation_gps.last_fix_ms == 0) return 0xFFFF;
      uint32_t age = (millis() - basestation_gps.last_fix_ms) / 1000;
      return age > 0xFFFE ? 0xFFFF : (uint16_t)age;
    }

    uint16_t basestation_effective_node_id() {
      if (basestation_node_id != 0xFFFF) return basestation_node_id;
      return (uint16_t)dev_hash[14] << 8 | dev_hash[15];
    }

    bool basestation_host_attached() {
      if (cable_state == CABLE_STATE_CONNECTED) return true;
      if (bt_state == BT_STATE_CONNECTED) return true;
      #if HAS_WIFI
        if (wifi_host_is_connected()) return true;
      #endif
      return false;
    }

    // Short text for the display / diagnostics
    const char* basestation_gps_status_str() {
      switch (basestation_gnss_state) {
        case BASESTATION_GNSS_OFF:     return "OFF";
        case BASESTATION_GNSS_PROBING: return "PROBE";
        case BASESTATION_GNSS_ABSENT:  return "NONE";
        case BASESTATION_GNSS_STANDBY: return "SLEEP";
        case BASESTATION_GNSS_PRESENT:
          if (basestation_fix_valid()) return basestation_gps.fix == BASESTATION_FIX_3D ? "FIX3D" : "FIX2D";
          return "NOFIX";
      }
      return "?";
    }

    // ---------------------------------------------------------------
    // GNSS power / UART control
    // ---------------------------------------------------------------
    // Pin levels for the current configuration (default: EN active LOW,
    // WAKE HIGH = awake; both can be flipped by auto-detection).
    static inline int basestation_en_level(bool on)      { return ((basestation_gnss_pincfg & 0x04) ? on : !on) ? HIGH : LOW; }
    static inline int basestation_wake_level(bool awake) { return ((basestation_gnss_pincfg & 0x02) ? !awake : awake) ? HIGH : LOW; }
    static inline int basestation_rx_pin() { return (basestation_gnss_pincfg & 0x01) ? BASESTATION_GNSS_TX : BASESTATION_GNSS_RX; }
    static inline int basestation_tx_pin() { return (basestation_gnss_pincfg & 0x01) ? BASESTATION_GNSS_RX : BASESTATION_GNSS_TX; }

    void basestation_gnss_power(bool on) {
      pinMode(BASESTATION_GNSS_EN,   OUTPUT);
      pinMode(BASESTATION_GNSS_RST,  OUTPUT);
      pinMode(BASESTATION_GNSS_WAKE, OUTPUT);
      digitalWrite(BASESTATION_GNSS_RST, HIGH);                 // not in reset
      digitalWrite(BASESTATION_GNSS_WAKE, basestation_wake_level(on));
      digitalWrite(BASESTATION_GNSS_EN,   basestation_en_level(on));
    }

    // Apply combination c: baud = c % 3, swap = (c/3) & 1, wake-low = (c/6) & 1, en-high = (c/12) & 1
    void basestation_gnss_apply_combo(uint8_t c) {
      basestation_probe_combo = c;
      uint32_t baud = basestation_probe_bauds[c % BASESTATION_PROBE_BAUDS_N];
      uint8_t cfg = 0;
      if ((c / BASESTATION_PROBE_BAUDS_N) & 1)       cfg |= 0x01;
      if ((c / (BASESTATION_PROBE_BAUDS_N * 2)) & 1) cfg |= 0x02;
      if ((c / (BASESTATION_PROBE_BAUDS_N * 4)) & 1) cfg |= 0x04;
      bool power_changed = (cfg & 0x06) != (basestation_gnss_pincfg & 0x06);
      basestation_gnss_pincfg = cfg;
      basestation_gnss_baud = baud;
      BaseStationGNSS.end();
      if (power_changed) { basestation_gnss_power(false); delay(50); }
      basestation_gnss_power(true);
      BaseStationGNSS.begin(baud, SERIAL_8N1, basestation_rx_pin(), basestation_tx_pin());
      basestation_nmea_len = 0; basestation_nmea_in_sentence = false;
      basestation_gnss_probed = false;
      basestation_probe_step_since = millis();
      basestation_event(BASESTATION_EV_COMBO, c);
    }

    // Send "$<body>*CS\r\n" with the NMEA XOR checksum computed here.
    void basestation_gnss_send(const char* body) {
      uint8_t cs = 0;
      for (const char* p = body; *p; p++) cs ^= (uint8_t)*p;
      BaseStationGNSS.print('$');
      BaseStationGNSS.print(body);
      BaseStationGNSS.print('*');
      if (cs < 0x10) BaseStationGNSS.print('0');
      BaseStationGNSS.print(cs, HEX);
      BaseStationGNSS.print("\r\n");
    }

    // L76K (CASIC $PCAS) configuration: 1 Hz, GPS+BDS+GLONASS, only the
    // sentences we parse (GGA, GSA, RMC). Unknown commands are ignored by
    // other modules, so this is harmless on a non-L76K receiver.
    // Constellation is left at the module default (a PCAS04 change restarts
    // the receiver); only the sentence set and rate are configured, and only
    // after the output has been stable for BASESTATION_CONFIGURE_DELAY_MS.
    void basestation_gnss_configure() {
      basestation_gnss_send("PCAS03,1,0,1,0,1,0,0,0,0,0,,,0,0");      // GGA, GSA, RMC
      basestation_gnss_send("PCAS02,1000");                           // 1 Hz
      basestation_gnss_configured = true;
      basestation_event(BASESTATION_EV_CONFIGURED, 0);
    }

    void basestation_gnss_start() {
      memset(&basestation_gps, 0, sizeof(basestation_gps));
      basestation_gnss_configured = false; basestation_gnss_l76k = false;
      // Known-good configuration from a previous detection: use it directly,
      // otherwise start the auto-detection cycle at the documented wiring.
      basestation_gnss_apply_combo(basestation_gnss_cfg_known ? basestation_probe_combo : 0);
      basestation_gnss_last_probe = millis();
      basestation_set_gnss_state(BASESTATION_GNSS_PROBING);
    }

    void basestation_gnss_stop(uint8_t new_state) {
      BaseStationGNSS.end();
      basestation_gnss_power(false);
      basestation_gps.fix = BASESTATION_FIX_NONE; basestation_gps.rmc_valid = false;
      basestation_set_gnss_state(new_state);
      if (new_state == BASESTATION_GNSS_ABSENT) basestation_event(BASESTATION_EV_ABSENT, basestation_gnss_misses);
    }

    // Standby via the L76K STANDBY/WAKE pin. The module keeps its RTC and
    // ephemeris, so re-acquisition after wake is fast. If a module ignores
    // the pin, behaviour simply degrades to always-on.
    void basestation_gnss_standby() {
      digitalWrite(BASESTATION_GNSS_WAKE, basestation_wake_level(false));
      basestation_gps.fix = BASESTATION_FIX_NONE; basestation_gps.rmc_valid = false; basestation_gps.last_fix_ms = 0;
      basestation_set_gnss_state(BASESTATION_GNSS_STANDBY);
      basestation_event(BASESTATION_EV_STANDBY, 0);
    }

    void basestation_gnss_wake() {
      digitalWrite(BASESTATION_GNSS_WAKE, basestation_wake_level(true));
      while (BaseStationGNSS.available()) BaseStationGNSS.read();       // drop anything buffered while asleep
      basestation_nmea_len = 0; basestation_nmea_in_sentence = false;
      basestation_gps.last_nmea_ms = millis();                    // grace period before "silent" detection
      basestation_set_gnss_state(BASESTATION_GNSS_PRESENT);
      basestation_event(BASESTATION_EV_WAKE, 0);
    }

    // ---------------------------------------------------------------
    // NMEA parsing (integer-only, no library)
    // ---------------------------------------------------------------
    static int basestation_split(char* s, char** f, int maxf) {
      int n = 0; f[n++] = s;
      for (char* p = s; *p && n < maxf; p++) { if (*p == ',') { *p = 0; f[n++] = p+1; } }
      return n;
    }

    static int32_t basestation_atoi(const char* s) {
      if (!s || !*s) return 0;
      bool neg = false; if (*s == '-') { neg = true; s++; }
      int32_t v = 0;
      while (*s >= '0' && *s <= '9') { v = v*10 + (*s - '0'); s++; }
      return neg ? -v : v;
    }

    // Parse "123.456" into value * 10^scale (truncating extra decimals)
    static int32_t basestation_atofixed(const char* s, uint8_t scale) {
      if (!s || !*s) return 0;
      bool neg = false; if (*s == '-') { neg = true; s++; }
      int32_t ip = 0;
      while (*s >= '0' && *s <= '9') { ip = ip*10 + (*s - '0'); s++; }
      int32_t fp = 0; uint8_t d = 0;
      if (*s == '.') { s++; while (*s >= '0' && *s <= '9' && d < scale) { fp = fp*10 + (*s - '0'); s++; d++; } }
      while (d < scale) { fp *= 10; d++; }
      int32_t v = ip;
      for (uint8_t i = 0; i < scale; i++) v *= 10;
      v += fp;
      return neg ? -v : v;
    }

    // "ddmm.mmmmm" (lat) or "dddmm.mmmmm" (lon) -> degrees * 1e7
    static int32_t basestation_coord_e7(const char* s, char hemi) {
      if (!s || !*s) return 0;
      const char* dot = s; while (*dot && *dot != '.') dot++;
      int intlen = dot - s; if (intlen < 3) return 0;
      int deglen = intlen - 2;
      int32_t deg = 0; for (int i = 0; i < deglen; i++) deg = deg*10 + (s[i]-'0');
      int32_t min_int = (s[deglen]-'0')*10 + (s[deglen+1]-'0');
      int64_t min_e7 = (int64_t)min_int * 10000000LL;
      if (*dot == '.') {
        int64_t frac = 0; int64_t scale = 10000000LL; const char* p = dot+1;
        while (*p >= '0' && *p <= '9' && scale > 1) { scale /= 10; frac += (*p - '0') * scale; p++; }
        min_e7 += frac;
      }
      int64_t v = (int64_t)deg * 10000000LL + (min_e7 / 60);
      if (hemi == 'S' || hemi == 'W') v = -v;
      return (int32_t)v;
    }

    static uint32_t basestation_days_from_civil(int y, int m, int d) {
      y -= m <= 2;
      int era = (y >= 0 ? y : y-399) / 400;
      unsigned yoe = (unsigned)(y - era * 400);
      unsigned doy = (153*(m + (m > 2 ? -3 : 9)) + 2)/5 + d-1;
      unsigned doe = yoe * 365 + yoe/4 - yoe/100 + doy;
      return (uint32_t)(era * 146097 + (int)doe - 719468);
    }

    static void basestation_parse_time(const char* t) {
      if (!t || strlen(t) < 6) return;
      basestation_gps.hh = (t[0]-'0')*10 + (t[1]-'0');
      basestation_gps.mm = (t[2]-'0')*10 + (t[3]-'0');
      basestation_gps.ss = (t[4]-'0')*10 + (t[5]-'0');
    }

    static void basestation_handle_rmc(char** f, int n) {
      if (n < 10) return;
      basestation_gps.rmc_count++;
      basestation_parse_time(f[1]);
      bool valid = (f[2][0] == 'A');
      basestation_gps.rmc_valid = valid;
      if (strlen(f[9]) >= 6) {
        basestation_gps.day  = (f[9][0]-'0')*10 + (f[9][1]-'0');
        basestation_gps.mon  = (f[9][2]-'0')*10 + (f[9][3]-'0');
        basestation_gps.year = 2000 + (f[9][4]-'0')*10 + (f[9][5]-'0');
        if (basestation_gps.year >= 2020 && basestation_gps.mon >= 1 && basestation_gps.mon <= 12 && basestation_gps.day >= 1 && basestation_gps.day <= 31) {
          basestation_gps.utc_epoch = basestation_days_from_civil(basestation_gps.year, basestation_gps.mon, basestation_gps.day) * 86400UL
                              + basestation_gps.hh*3600UL + basestation_gps.mm*60UL + basestation_gps.ss;
        }
      }
      if (valid) {
        basestation_gps.lat_e7 = basestation_coord_e7(f[3], f[4][0]);
        basestation_gps.lon_e7 = basestation_coord_e7(f[5], f[6][0]);
        int32_t knots_x1000 = basestation_atofixed(f[7], 3);           // knots * 1000
        basestation_gps.speed_cms = (uint16_t)((knots_x1000 * 5144LL) / 100000LL); // 1 kn = 51.44 cm/s
        basestation_gps.course_cdeg = (uint16_t)basestation_atofixed(f[8], 2);
        if (basestation_gps.fix == BASESTATION_FIX_NONE) basestation_gps.fix = BASESTATION_FIX_2D;  // GSA refines to 3D
        basestation_gps.last_fix_ms = millis();
      } else {
        basestation_gps.fix = BASESTATION_FIX_NONE;
      }
    }

    static void basestation_handle_gga(char** f, int n) {
      if (n < 10) return;
      basestation_parse_time(f[1]);
      int32_t q = basestation_atoi(f[6]);
      basestation_gps.sats = (uint8_t)basestation_atoi(f[7]);
      basestation_gps.hdop_x10 = (uint16_t)basestation_atofixed(f[8], 1);
      if (q > 0) { basestation_gps.alt_cm = basestation_atofixed(f[9], 2); }
      else       { basestation_gps.fix = BASESTATION_FIX_NONE; }
    }

    static void basestation_handle_gsa(char** f, int n) {
      if (n < 3) return;
      int32_t mode = basestation_atoi(f[2]);       // 1 = no fix, 2 = 2D, 3 = 3D
      if (mode == 3)      basestation_gps.fix = BASESTATION_FIX_3D;
      else if (mode == 2) basestation_gps.fix = BASESTATION_FIX_2D;
      else                basestation_gps.fix = BASESTATION_FIX_NONE;
    }

    // Verify "*XX" checksum over the buffered sentence (without '$').
    static bool basestation_nmea_checksum_ok(char* s, uint8_t len) {
      if (len < 4) return false;
      if (s[len-3] != '*') return false;
      uint8_t cs = 0;
      for (uint8_t i = 0; i < len-3; i++) cs ^= (uint8_t)s[i];
      auto hexv = [](char c) -> int { if (c>='0'&&c<='9') return c-'0'; if (c>='A'&&c<='F') return c-'A'+10; if (c>='a'&&c<='f') return c-'a'+10; return -1; };
      int h = hexv(s[len-2]), l = hexv(s[len-1]);
      if (h < 0 || l < 0) return false;
      return cs == (uint8_t)((h << 4) | l);
    }

    static void basestation_process_sentence() {
      // basestation_nmea_buf holds everything after '$' up to (not including) CR/LF
      if (!basestation_nmea_checksum_ok(basestation_nmea_buf, basestation_nmea_len)) return;
      basestation_nmea_buf[basestation_nmea_len-3] = 0;              // drop "*XX"
      basestation_gps.nmea_count++;
      basestation_gps.last_nmea_ms = millis();

      if (basestation_nmea_buf[0] == 'P') {                    // proprietary reply, e.g. PCAS
        return;
      }
      // Talker is 2 chars (GP, GN, GB, GL, GA ...), then 3-char type
      char* f[24];
      int n = basestation_split(basestation_nmea_buf, f, 24);
      if (strlen(f[0]) < 5) return;
      const char* type = f[0] + 2;
      if      (strncmp(type, "RMC", 3) == 0) basestation_handle_rmc(f, n);
      else if (strncmp(type, "GGA", 3) == 0) basestation_handle_gga(f, n);
      else if (strncmp(type, "GSA", 3) == 0) basestation_handle_gsa(f, n);
      else if (strncmp(type, "TXT", 3) == 0) {
        // "$GPTXT,01,01,02,SW=..." is the L76K answer to $PCAS06,0
        for (int i = 1; i < n; i++) { if (strncmp(f[i], "SW=", 3) == 0 && !basestation_gnss_l76k) { basestation_gnss_l76k = true; basestation_event(BASESTATION_EV_L76K, 0); } }
      }
    }

    static void basestation_feed(char c) {
      if (c == '$') { basestation_nmea_in_sentence = true; basestation_nmea_len = 0; return; }
      if (!basestation_nmea_in_sentence) return;
      if (c == '\r' || c == '\n') {
        if (basestation_nmea_len > 0) basestation_process_sentence();
        basestation_nmea_in_sentence = false; basestation_nmea_len = 0;
        return;
      }
      if (basestation_nmea_len < BASESTATION_NMEA_MAX) { basestation_nmea_buf[basestation_nmea_len++] = c; basestation_nmea_buf[basestation_nmea_len] = 0; }
      else { basestation_nmea_in_sentence = false; basestation_nmea_len = 0; }   // overlong: discard
    }

    // ---------------------------------------------------------------
    // Configuration load (EEPROM reserved block + config sector, see ROM.h)
    // ---------------------------------------------------------------
    void basestation_key_load() {
      basestation_key_present = false;
      #if HAS_EEPROM
        if (EEPROM.read(eeprom_addr(ADDR_CONF_NKST)) != BASESTATION_ENABLE_BYTE) { memset(basestation_key, 0, BASESTATION_KEY_LEN); memset(basestation_dest, 0, BASESTATION_DEST_LEN); return; }
        bool k_ff = true, k_00 = true, d_ff = true, d_00 = true;
        for (uint8_t i = 0; i < BASESTATION_KEY_LEN; i++) {
          basestation_key[i] = EEPROM.read(config_addr(ADDR_CONF_NKEY + i));
          if (basestation_key[i] != 0xFF) k_ff = false;
          if (basestation_key[i] != 0x00) k_00 = false;
        }
        for (uint8_t i = 0; i < BASESTATION_DEST_LEN; i++) {
          basestation_dest[i] = EEPROM.read(config_addr(ADDR_CONF_NDST + i));
          if (basestation_dest[i] != 0xFF) d_ff = false;
          if (basestation_dest[i] != 0x00) d_00 = false;
        }
        basestation_key_present = !(k_ff || k_00) && !(d_ff || d_00);
      #endif
    }

    void basestation_conf_load() {
      #if HAS_EEPROM
        basestation_enabled        = (EEPROM.read(eeprom_addr(ADDR_CONF_BASESTATION)) == BASESTATION_ENABLE_BYTE);
        basestation_beacon_enabled = (EEPROM.read(eeprom_addr(ADDR_CONF_NBCN))  == BASESTATION_ENABLE_BYTE);
        basestation_plain_allowed  = (EEPROM.read(eeprom_addr(ADDR_CONF_NPLN))  == BASESTATION_ENABLE_BYTE);
        uint16_t iv = (uint16_t)EEPROM.read(eeprom_addr(ADDR_CONF_NINT)) << 8 | EEPROM.read(eeprom_addr(ADDR_CONF_NINT)+1);
        if (iv == 0xFFFF || iv < BASESTATION_MIN_INTERVAL || iv > BASESTATION_MAX_INTERVAL) iv = BASESTATION_DEFAULT_INTERVAL;
        basestation_interval = iv;
        basestation_node_id  = (uint16_t)EEPROM.read(eeprom_addr(ADDR_CONF_NID)) << 8 | EEPROM.read(eeprom_addr(ADDR_CONF_NID)+1);
        uint8_t pg = EEPROM.read(eeprom_addr(ADDR_CONF_NPGI));
        basestation_page_s = (pg >= BASESTATION_MIN_PAGE_S && pg <= BASESTATION_MAX_PAGE_S) ? pg : BASESTATION_DEFAULT_PAGE_S;
        basestation_key_load();
      #endif
    }

    // ---------------------------------------------------------------
    // Beacon construction
    // ---------------------------------------------------------------
    // Fill a beacon from the live state. With test=true a fixed position is
    // used and BASESTATION_BF_TEST is set; such packets are only ever returned to
    // the host over serial, never queued for the radio.
    void basestation_fill_beacon(basestation_beacon_t* b, bool test) {
      memset(b, 0, sizeof(*b));
      b->node_id = basestation_effective_node_id();
      b->seq     = basestation_beacon_seq;
      uint8_t flags = 0;
      if (test) {
        flags |= BASESTATION_BF_TEST;
        b->fix = BASESTATION_FIX_3D; b->lat_e7 = 102996000L; b->lon_e7 = -858378000L; b->alt_m = 20;
        b->speed_cms = 139; b->course_half = 45; b->sats = 9; b->hdop_x10 = 11; b->utc = basestation_gps.utc_epoch;
      } else {
        b->fix       = basestation_gps.fix;
        b->utc       = basestation_gps.utc_epoch;
        b->lat_e7    = basestation_gps.lat_e7;
        b->lon_e7    = basestation_gps.lon_e7;
        int32_t altm = basestation_gps.alt_cm / 100;
        if (altm > 32767) altm = 32767; if (altm < -32768) altm = -32768;
        b->alt_m     = (int16_t)altm;
        b->speed_cms = basestation_gps.speed_cms;
        uint16_t deg = basestation_gps.course_cdeg / 100; if (deg >= 360) deg = 0;
        b->course_half = (uint8_t)(deg / 2);
        b->sats      = basestation_gps.sats;
        b->hdop_x10  = basestation_gps.hdop_x10 > 255 ? 255 : (uint8_t)basestation_gps.hdop_x10;
      }
      if (b->speed_cms > 28) flags |= BASESTATION_BF_MOVING;           // > 1 km/h
      if (basestation_host_attached()) flags |= BASESTATION_BF_HOST;
      if (battery_installed && battery_ready) {
        flags |= BASESTATION_BF_BATT_VALID;
        float p = battery_percent; if (p < 0) p = 0; if (p > 100) p = 100;
        b->batt_pct = (uint8_t)p;
        float mv = battery_voltage * 1000.0f; int32_t bv = ((int32_t)mv - 2500) / 10;
        if (bv < 0) bv = 0; if (bv > 254) bv = 254;
        b->batt_v = (uint8_t)bv;
        if (external_power || battery_state == BATTERY_STATE_CHARGING || battery_state == BATTERY_STATE_CHARGED) flags |= BASESTATION_BF_EXT_POWER;
      } else {
        b->batt_pct = 0xFF; b->batt_v = 0xFF;
      }
      uint32_t i10 = basestation_interval / 10; if (i10 > 255) i10 = 255;
      b->interval_10s = (uint8_t)i10;
      b->flags = flags;
    }

    // Build the complete on-air packet. mode_out: 1 GROUP, 2 PLAIN.
    // Returns packet length, or 0 if no key is stored and plain mode is off.
    size_t basestation_build_packet(const basestation_beacon_t* b, uint8_t* out, uint8_t* mode_out) {
      uint8_t payload[BASESTATION_PAYLOAD_LEN];
      basestation_beacon_pack(b, payload);
      if (basestation_key_present) {
        uint8_t iv[16];
        for (uint8_t i = 0; i < 16; i += 4) { uint32_t r = esp_random(); memcpy(iv + i, &r, 4); }
        size_t hl = basestation_rns_header(out, true, basestation_dest);
        size_t tl = basestation_token_encrypt(basestation_key, payload, BASESTATION_PAYLOAD_LEN, iv, out + hl, BASESTATION_PACKET_MAX - hl);
        if (tl == 0) return 0;
        *mode_out = 1;
        return hl + tl;
      } else if (basestation_plain_allowed) {
        size_t hl = basestation_rns_header(out, false, NULL);
        memcpy(out + hl, payload, BASESTATION_PAYLOAD_LEN);
        *mode_out = 2;
        return hl + BASESTATION_PAYLOAD_LEN;
      }
      return 0;
    }

    // ---------------------------------------------------------------
    // Receive side: recognise beacons from other nodes (passive, the
    // packet is still forwarded to the host untouched)
    // ---------------------------------------------------------------
    void basestation_rx_peek(const uint8_t* raw, uint16_t len, int rssi) {
      if (!basestation_enabled) return;
      int kind = basestation_packet_kind(raw, len, basestation_key_present ? basestation_dest : NULL);
      if (kind == 0) return;
      const uint8_t* data = raw + BASESTATION_RNS_HDR_LEN;
      size_t dlen = len - BASESTATION_RNS_HDR_LEN;
      uint8_t pt[64]; size_t ptlen = 0;
      if (kind == 1) {
        ptlen = basestation_token_decrypt(basestation_key, data, dlen, pt, sizeof(pt));
        if (ptlen == 0) { basestation_peers_bad++; return; }
      } else {
        if (dlen > sizeof(pt)) { basestation_peers_bad++; return; }
        memcpy(pt, data, dlen); ptlen = dlen;
      }
      basestation_beacon_t b;
      if (!basestation_beacon_unpack(pt, ptlen, &b)) { basestation_peers_bad++; return; }
      if (b.flags & BASESTATION_BF_TEST) return;                 // never trust a diagnostic packet
      basestation_peer = b; basestation_peer_seen = true; basestation_peer_rx_ms = millis(); basestation_peer_rssi = rssi;
      basestation_peers_rx++;
    }

    // ---------------------------------------------------------------
    // Beacon scheduler and GNSS duty cycle
    // ---------------------------------------------------------------
    void basestation_beacon_schedule_reset() {
      basestation_next_beacon_ms = millis();                     // first beacon as soon as a fix exists
    }

    void basestation_button_toggle_beacon();                     // defined in RNode_Firmware.ino

    static void basestation_beacon_tick(uint32_t now) {
      if (!basestation_beacon_enabled) return;
      if ((int32_t)(now - basestation_next_beacon_ms) < 0) return;

      if (!radio_online) {
        basestation_last_skip = BASESTATION_SKIP_RADIO_OFF; basestation_beacons_skipped++;
        basestation_next_beacon_ms = now + BASESTATION_BEACON_RETRY_MS; return;
      }
      if (!basestation_key_present && !basestation_plain_allowed) {
        basestation_last_skip = BASESTATION_SKIP_NO_KEY; basestation_beacons_skipped++;
        basestation_next_beacon_ms = now + BASESTATION_BEACON_RETRY_MS; return;
      }
      if (basestation_gnss_state == BASESTATION_GNSS_STANDBY) { basestation_gnss_wake(); }
      if (!basestation_fix_valid()) {
        basestation_last_skip = BASESTATION_SKIP_NO_FIX; basestation_beacons_skipped++;
        basestation_next_beacon_ms = now + BASESTATION_BEACON_RETRY_MS; return;
      }

      basestation_beacon_t b; uint8_t mode = 0;
      basestation_fill_beacon(&b, false);
      size_t plen = basestation_build_packet(&b, basestation_pkt, &mode);
      if (plen == 0) {
        basestation_last_skip = BASESTATION_SKIP_NO_KEY; basestation_beacons_skipped++;
        basestation_next_beacon_ms = now + BASESTATION_BEACON_RETRY_MS; return;
      }
      if (!basestation_queue_packet(basestation_pkt, (uint16_t)plen)) {
        basestation_last_skip = BASESTATION_SKIP_QUEUE_FULL; basestation_beacons_skipped++;
        basestation_next_beacon_ms = now + 2000; return;
      }
      basestation_last_skip = BASESTATION_SKIP_NONE;
      basestation_beacon_seq++; basestation_beacons_sent++;
      basestation_last_beacon_ms = now;
      basestation_next_beacon_ms = now + (uint32_t)basestation_interval * 1000UL;
    }

    static void basestation_duty_tick(uint32_t now) {
      if (basestation_gnss_state == BASESTATION_GNSS_STANDBY) {
        // Wake early enough to have a fresh fix for the next beacon, or at
        // once if beaconing was switched off (live display wanted).
        if (!basestation_beacon_enabled || (int32_t)(basestation_next_beacon_ms - now) <= (int32_t)BASESTATION_DUTY_WAKE_LEAD_MS) basestation_gnss_wake();
        return;
      }
      if (basestation_gnss_state != BASESTATION_GNSS_PRESENT) return;
      if (!basestation_beacon_enabled) return;
      if (basestation_interval < BASESTATION_DUTY_MIN_INTERVAL) return;
      if (basestation_last_beacon_ms == 0 || basestation_last_skip != BASESTATION_SKIP_NONE) return;   // only after a successful beacon
      int32_t until_wake = (int32_t)(basestation_next_beacon_ms - now) - (int32_t)BASESTATION_DUTY_WAKE_LEAD_MS;
      if (until_wake >= (int32_t)BASESTATION_DUTY_MIN_SLEEP_MS) basestation_gnss_standby();
    }

    // ---------------------------------------------------------------
    // Entry points called from setup() and loop()
    // ---------------------------------------------------------------
    void basestation_init() {
      memset(&basestation_gps, 0, sizeof(basestation_gps));
      memset(&basestation_peer, 0, sizeof(basestation_peer));
      basestation_conf_load();
      if (!basestation_enabled) { basestation_gnss_state = BASESTATION_GNSS_OFF; return; }
      basestation_apply_page_interval();
      basestation_gnss_misses = 0;
      basestation_beacon_seq = (uint16_t)(esp_random() & 0xFFFF);
      basestation_beacon_schedule_reset();
      basestation_gnss_start();
    }

    void basestation_loop() {
      if (!basestation_enabled) return;
      uint32_t now = millis();

      // Drain a bounded amount of UART data per pass so the RNode loop
      // never stalls on GNSS traffic.
      if (basestation_gnss_state == BASESTATION_GNSS_PROBING || basestation_gnss_state == BASESTATION_GNSS_PRESENT) {
        uint8_t budget = BASESTATION_UART_READ_BUDGET;
        while (budget-- && BaseStationGNSS.available()) {
          uint8_t c = (uint8_t)BaseStationGNSS.read();
          basestation_uart_bytes++;
          basestation_uart_ring[basestation_uart_ring_pos] = c;
          basestation_uart_ring_pos = (basestation_uart_ring_pos + 1) % BASESTATION_RING_LEN;
          if (basestation_uart_ring_fill < BASESTATION_RING_LEN) basestation_uart_ring_fill++;
          basestation_feed((char)c);
        }
        now = millis();                                    // timestamps written during the drain must not be newer than 'now'
      }

      switch (basestation_gnss_state) {
        case BASESTATION_GNSS_PROBING:
          if (!basestation_gnss_probed && now - basestation_probe_step_since >= BASESTATION_PROBE_WARMUP_MS) {
            basestation_gnss_send("PCAS06,0");                 // firmware query, answered with $GPTXT ... SW=
            basestation_gnss_probed = true;
            basestation_event(BASESTATION_EV_PROBE_SENT, basestation_probe_combo);
          }
          if (basestation_gps.nmea_count > 0) {
            basestation_gnss_misses = 0;
            basestation_gnss_cfg_known = true;                 // remember the working combination
            basestation_gnss_configured = false;
            basestation_present_since = now;
            basestation_event(BASESTATION_EV_FIRST_NMEA, basestation_probe_combo);
            basestation_set_gnss_state(BASESTATION_GNSS_PRESENT);
            basestation_event(BASESTATION_EV_PRESENT, 0);
          } else if (now - basestation_probe_step_since >= BASESTATION_PROBE_STEP_MS) {
            if (basestation_gnss_cfg_known || basestation_probe_combo + 1 >= BASESTATION_PROBE_COMBOS) {
              if (basestation_gnss_misses < 0xFF) basestation_gnss_misses++;
              basestation_gnss_cfg_known = false;              // full re-detection on the next attempt
              basestation_gnss_stop(BASESTATION_GNSS_ABSENT);
            } else {
              basestation_gnss_apply_combo(basestation_probe_combo + 1);
            }
          }
          break;

        case BASESTATION_GNSS_PRESENT:
          if (!basestation_gnss_configured && now - basestation_present_since >= BASESTATION_CONFIGURE_DELAY_MS) basestation_gnss_configure();
          if ((int32_t)(now - basestation_gps.last_nmea_ms) >= (int32_t)BASESTATION_PRESENT_TIMEOUT_MS) {
            basestation_event(BASESTATION_EV_SILENT, (uint8_t)((now - basestation_gps.last_nmea_ms) / 1000));
            basestation_gnss_misses = 1;
            basestation_gnss_stop(BASESTATION_GNSS_ABSENT);
          }
          break;

        case BASESTATION_GNSS_ABSENT: {
          uint32_t retry = (basestation_gnss_misses >= BASESTATION_ABSENT_RETRY_MAX) ? BASESTATION_ABSENT_RETRY_SLOW : BASESTATION_ABSENT_RETRY_MS;
          if (now - basestation_gnss_state_since >= retry) basestation_gnss_start();
          break;
        }

        default:
          break;
      }

      basestation_beacon_tick(now);
      basestation_duty_tick(now);

      if (basestation_peer_seen && now - basestation_peer_rx_ms > BASESTATION_PEER_STALE_MS) basestation_peer_seen = false;
    }

  #endif // BASESTATION_ENABLED
#endif // BASESTATION_H
