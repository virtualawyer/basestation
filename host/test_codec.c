// Native harness for firmware/basestation_codec.h.
// Build: see host/run_tests.sh. Prints hex so the Python side can verify
// that the firmware's packet bytes are accepted by Reticulum's own Token.
//
//   test_codec encode <key_hex> <dest_hex> <iv_hex>   -> GROUP packet hex (fixed test beacon)
//   test_codec encode_plain                            -> PLAIN packet hex
//   test_codec decode <key_hex> <dest_hex> <packet_hex> -> decoded fields, or "FAIL"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define BASESTATION_HAVE_MBEDTLS 1
#include "../firmware/basestation_codec.h"

static size_t unhex(const char* s, uint8_t* out, size_t max) {
  size_t n = strlen(s) / 2; if (n > max) return 0;
  for (size_t i = 0; i < n; i++) { unsigned v; if (sscanf(s + 2*i, "%2x", &v) != 1) return 0; out[i] = (uint8_t)v; }
  return n;
}
static void hex(const uint8_t* b, size_t n) { for (size_t i = 0; i < n; i++) printf("%02x", b[i]); printf("\n"); }

static void test_beacon(basestation_beacon_t* b) {
  memset(b, 0, sizeof(*b));
  b->fix = 3; b->flags = BASESTATION_BF_BATT_VALID | BASESTATION_BF_MOVING; b->node_id = 0xBEEF; b->seq = 4242;
  b->utc = 1790400000UL; b->lat_e7 = 102996123L; b->lon_e7 = -858378456L; b->alt_m = -12;
  b->speed_cms = 1234; b->course_half = 91; b->sats = 11; b->hdop_x10 = 9; b->batt_pct = 87; b->batt_v = 150; b->interval_10s = 6;
}

int main(int argc, char** argv) {
  if (argc < 2) return 2;
  uint8_t key[64], dest[16], iv[16], pkt[BASESTATION_PACKET_MAX + 32];
  if (strcmp(argv[1], "encode") == 0 && argc == 5) {
    if (unhex(argv[2], key, 64) != 64 || unhex(argv[3], dest, 16) != 16 || unhex(argv[4], iv, 16) != 16) return 3;
    basestation_beacon_t b; test_beacon(&b);
    uint8_t payload[BASESTATION_PAYLOAD_LEN]; basestation_beacon_pack(&b, payload);
    size_t hl = basestation_rns_header(pkt, true, dest);
    size_t tl = basestation_token_encrypt(key, payload, BASESTATION_PAYLOAD_LEN, iv, pkt + hl, sizeof(pkt) - hl);
    if (tl == 0) { printf("FAIL\n"); return 1; }
    hex(pkt, hl + tl); return 0;
  }
  if (strcmp(argv[1], "encode_plain") == 0) {
    basestation_beacon_t b; test_beacon(&b);
    size_t hl = basestation_rns_header(pkt, false, NULL);
    basestation_beacon_pack(&b, pkt + hl);
    hex(pkt, hl + BASESTATION_PAYLOAD_LEN); return 0;
  }
  if (strcmp(argv[1], "decode") == 0 && argc == 5) {
    if (unhex(argv[2], key, 64) != 64 || unhex(argv[3], dest, 16) != 16) return 3;
    size_t n = unhex(argv[4], pkt, sizeof(pkt)); if (n == 0) return 3;
    int kind = basestation_packet_kind(pkt, n, dest);
    if (kind == 0) { printf("FAIL kind\n"); return 1; }
    uint8_t pt[64]; size_t ptlen;
    if (kind == 1) { ptlen = basestation_token_decrypt(key, pkt + BASESTATION_RNS_HDR_LEN, n - BASESTATION_RNS_HDR_LEN, pt, sizeof(pt)); if (ptlen == 0) { printf("FAIL hmac/decrypt\n"); return 1; } }
    else { ptlen = n - BASESTATION_RNS_HDR_LEN; memcpy(pt, pkt + BASESTATION_RNS_HDR_LEN, ptlen); }
    basestation_beacon_t b;
    if (!basestation_beacon_unpack(pt, ptlen, &b)) { printf("FAIL unpack\n"); return 1; }
    printf("kind=%d fix=%u flags=0x%02x node=%04x seq=%u utc=%lu lat=%ld lon=%ld alt=%d spd=%u crs=%u sats=%u hdop=%u bpct=%u bv=%u int=%u\n",
      kind, b.fix, b.flags, b.node_id, b.seq, (unsigned long)b.utc, (long)b.lat_e7, (long)b.lon_e7, b.alt_m, b.speed_cms,
      b.course_half, b.sats, b.hdop_x10, b.batt_pct, b.batt_v, b.interval_10s);
    return 0;
  }
  return 2;
}
