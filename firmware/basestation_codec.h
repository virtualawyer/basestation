// BaseStation beacon codec — shared between the RNode firmware and the
// native test harness (host/test_codec.c). Plain C, no Arduino headers.
//
// On-air packet = Reticulum HEADER_1 packet to the fixed destination
// "nomad.gps.beacon" (see docs/BEACON-FORMAT.md):
//
//   flags(1) hops(1) destination_hash(16) context(1) | data
//
//   GROUP mode : flags 0x04, data = Reticulum Token(payload)
//                Token = IV(16) + AES-256-CBC(PKCS7(payload)) + HMAC-SHA256(32)
//   PLAIN mode : flags 0x08, data = payload (diagnostics only)
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.

#ifndef BASESTATION_CODEC_H
#define BASESTATION_CODEC_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdbool.h>

#define BASESTATION_BEACON_VERSION   0x01
#define BASESTATION_PAYLOAD_LEN      28
#define BASESTATION_RNS_HDR_LEN      19
#define BASESTATION_TOKEN_OVERHEAD   48      // 16 IV + 32 HMAC
#define BASESTATION_KEY_LEN          64      // Reticulum Token key: 32 signing + 32 encryption
#define BASESTATION_PACKET_MAX       (BASESTATION_RNS_HDR_LEN + 16 + 32 + 32)  // 99 bytes in GROUP mode

// Reticulum packet flag bytes (HEADER_1, no context flag, BROADCAST, DATA)
#define BASESTATION_FLAGS_GROUP      0x04    // destination type GROUP (1) << 2
#define BASESTATION_FLAGS_PLAIN      0x08    // destination type PLAIN (2) << 2
#define BASESTATION_CONTEXT_NONE     0x00

// PLAIN destination hash = RNS.Destination.hash(None, "nomad", "gps", "beacon").
// The on-air name "nomad.gps.beacon" is frozen from the N.O.M.A.D. era; renaming it
// would change this hash and every per-key GROUP hash.
// GROUP beacons use a per-key destination hash instead: Reticulum binds an
// IN GROUP destination to an identity, so the receiver derives a
// deterministic identity from the shared key (see host/basestation_codec.py,
// derive_identity) and rnodeconf stores the resulting 16-byte hash on the
// device together with the key.
static const uint8_t BASESTATION_DEST_HASH[16] = {
  0x8d,0x3e,0x51,0x2e,0x40,0x6b,0xc6,0x7d,0xa5,0xca,0xb5,0x5e,0xe8,0xad,0x1f,0xcd };
#define BASESTATION_DEST_LEN 16

// Payload flag bits (byte 1)
#define BASESTATION_BF_FIX_MASK      0x03    // 0 none, 2 = 2D, 3 = 3D
#define BASESTATION_BF_BATT_VALID    0x04
#define BASESTATION_BF_EXT_POWER     0x08
#define BASESTATION_BF_HOST          0x10    // a host (USB/BLE/Wi-Fi) is attached
#define BASESTATION_BF_MOVING        0x20    // speed > 1 km/h
#define BASESTATION_BF_TEST          0x40    // diagnostic packet, never transmitted

typedef struct {
  uint8_t  fix;           // 0, 2 or 3
  uint8_t  flags;         // BASESTATION_BF_* (fix bits are filled in by pack)
  uint16_t node_id;
  uint16_t seq;
  uint32_t utc;           // seconds since 1970, 0 unknown
  int32_t  lat_e7;
  int32_t  lon_e7;
  int16_t  alt_m;
  uint16_t speed_cms;
  uint8_t  course_half;   // degrees / 2 (0..179)
  uint8_t  sats;
  uint8_t  hdop_x10;      // capped at 255
  uint8_t  batt_pct;      // 0xFF unknown
  uint8_t  batt_v;        // (mV - 2500) / 10, 0xFF unknown
  uint8_t  interval_10s;  // beacon interval / 10 s, capped at 255
} basestation_beacon_t;

static inline void basestation_put16(uint8_t* p, uint16_t v) { p[0] = v >> 8; p[1] = v; }
static inline void basestation_put32(uint8_t* p, uint32_t v) { p[0] = v >> 24; p[1] = v >> 16; p[2] = v >> 8; p[3] = v; }
static inline uint16_t basestation_get16(const uint8_t* p) { return (uint16_t)p[0] << 8 | p[1]; }
static inline uint32_t basestation_get32(const uint8_t* p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }

// Serialise a beacon into exactly BASESTATION_PAYLOAD_LEN bytes.
static inline size_t basestation_beacon_pack(const basestation_beacon_t* b, uint8_t* out) {
  out[0] = BASESTATION_BEACON_VERSION;
  out[1] = (b->flags & (uint8_t)~BASESTATION_BF_FIX_MASK) | (b->fix & BASESTATION_BF_FIX_MASK);
  basestation_put16(out+2,  b->node_id);
  basestation_put16(out+4,  b->seq);
  basestation_put32(out+6,  b->utc);
  basestation_put32(out+10, (uint32_t)b->lat_e7);
  basestation_put32(out+14, (uint32_t)b->lon_e7);
  basestation_put16(out+18, (uint16_t)b->alt_m);
  basestation_put16(out+20, b->speed_cms);
  out[22] = b->course_half;
  out[23] = b->sats;
  out[24] = b->hdop_x10;
  out[25] = b->batt_pct;
  out[26] = b->batt_v;
  out[27] = b->interval_10s;
  return BASESTATION_PAYLOAD_LEN;
}

// Parse a payload. Returns false on wrong length or version.
static inline bool basestation_beacon_unpack(const uint8_t* in, size_t len, basestation_beacon_t* b) {
  if (len < BASESTATION_PAYLOAD_LEN || in[0] != BASESTATION_BEACON_VERSION) return false;
  b->flags        = in[1];
  b->fix          = in[1] & BASESTATION_BF_FIX_MASK;
  b->node_id      = basestation_get16(in+2);
  b->seq          = basestation_get16(in+4);
  b->utc          = basestation_get32(in+6);
  b->lat_e7       = (int32_t)basestation_get32(in+10);
  b->lon_e7       = (int32_t)basestation_get32(in+14);
  b->alt_m        = (int16_t)basestation_get16(in+18);
  b->speed_cms    = basestation_get16(in+20);
  b->course_half  = in[22];
  b->sats         = in[23];
  b->hdop_x10     = in[24];
  b->batt_pct     = in[25];
  b->batt_v       = in[26];
  b->interval_10s = in[27];
  return true;
}

// Write the 19-byte Reticulum header. group_dest is the per-key GROUP
// destination hash (ignored for PLAIN). Returns bytes written.
static inline size_t basestation_rns_header(uint8_t* out, bool group, const uint8_t* group_dest) {
  out[0] = group ? BASESTATION_FLAGS_GROUP : BASESTATION_FLAGS_PLAIN;
  out[1] = 0x00;                                   // hops
  memcpy(out+2, group ? group_dest : BASESTATION_DEST_HASH, BASESTATION_DEST_LEN);
  out[18] = BASESTATION_CONTEXT_NONE;
  return BASESTATION_RNS_HDR_LEN;
}

// Recognise one of our packets on receive. Returns 1 for GROUP (matching
// group_dest, may be NULL when no key is stored), 2 for PLAIN, 0 otherwise.
static inline int basestation_packet_kind(const uint8_t* raw, size_t len, const uint8_t* group_dest) {
  if (len < BASESTATION_RNS_HDR_LEN + 1) return 0;
  if (raw[1] > 1) return 0;                        // we are single-hop
  if (raw[18] != BASESTATION_CONTEXT_NONE) return 0;
  uint8_t f = raw[0] & 0x7F;
  if (f == BASESTATION_FLAGS_GROUP) return (group_dest != NULL && memcmp(raw+2, group_dest, BASESTATION_DEST_LEN) == 0) ? 1 : 0;
  if (f == BASESTATION_FLAGS_PLAIN) return (memcmp(raw+2, BASESTATION_DEST_HASH, BASESTATION_DEST_LEN) == 0) ? 2 : 0;
  return 0;
}

#ifdef BASESTATION_HAVE_MBEDTLS
  // Mbed TLS 2.28 API (the ESP32 Arduino core 2.0.17 ships this version;
  // the host test harness links Homebrew's mbedtls@2 for the same API).
  #include "mbedtls/aes.h"
  #include "mbedtls/md.h"

  // Reticulum Token (Fernet without version/timestamp): out = IV || CBC || HMAC.
  // key[0..31] signs, key[32..63] encrypts. Returns total length or 0.
  static inline size_t basestation_token_encrypt(const uint8_t* key, const uint8_t* pt, size_t ptlen, const uint8_t* iv, uint8_t* out, size_t outmax) {
    size_t padded = ((ptlen / 16) + 1) * 16;       // PKCS7 always adds at least one byte
    uint8_t buf[64];
    if (padded > sizeof(buf)) return 0;
    if (16 + padded + 32 > outmax) return 0;
    memcpy(buf, pt, ptlen);
    memset(buf + ptlen, (int)(padded - ptlen), padded - ptlen);
    memcpy(out, iv, 16);
    mbedtls_aes_context aes; mbedtls_aes_init(&aes);
    if (mbedtls_aes_setkey_enc(&aes, key + 32, 256) != 0) { mbedtls_aes_free(&aes); return 0; }
    uint8_t ivc[16]; memcpy(ivc, iv, 16);
    int rc = mbedtls_aes_crypt_cbc(&aes, MBEDTLS_AES_ENCRYPT, padded, ivc, buf, out + 16);
    mbedtls_aes_free(&aes);
    if (rc != 0) return 0;
    const mbedtls_md_info_t* md = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    if (mbedtls_md_hmac(md, key, 32, out, 16 + padded, out + 16 + padded) != 0) return 0;
    return 16 + padded + 32;
  }

  // Verify HMAC and decrypt. Returns plaintext length or 0.
  static inline size_t basestation_token_decrypt(const uint8_t* key, const uint8_t* tok, size_t toklen, uint8_t* out, size_t outmax) {
    if (toklen < 16 + 16 + 32) return 0;
    size_t clen = toklen - 48;
    if (clen % 16 != 0 || clen > 64 || clen > outmax) return 0;
    uint8_t mac[32];
    const mbedtls_md_info_t* md = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    if (mbedtls_md_hmac(md, key, 32, tok, toklen - 32, mac) != 0) return 0;
    uint8_t diff = 0;
    for (size_t i = 0; i < 32; i++) diff |= mac[i] ^ tok[toklen - 32 + i];
    if (diff != 0) return 0;
    mbedtls_aes_context aes; mbedtls_aes_init(&aes);
    if (mbedtls_aes_setkey_dec(&aes, key + 32, 256) != 0) { mbedtls_aes_free(&aes); return 0; }
    uint8_t ivc[16]; memcpy(ivc, tok, 16);
    int rc = mbedtls_aes_crypt_cbc(&aes, MBEDTLS_AES_DECRYPT, clen, ivc, tok + 16, out);
    mbedtls_aes_free(&aes);
    if (rc != 0) return 0;
    uint8_t pad = out[clen - 1];
    if (pad == 0 || pad > 16 || pad > clen) return 0;
    for (size_t i = 0; i < pad; i++) { if (out[clen - 1 - i] != pad) return 0; }
    return clen - pad;
  }
#endif

#endif // BASESTATION_CODEC_H
