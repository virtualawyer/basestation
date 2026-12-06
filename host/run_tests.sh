#!/bin/sh
# Native + Python verification of the BaseStation beacon format.
# Requires: clang, Homebrew mbedtls@2 (brew install mbedtls@2, same 2.28 API as the ESP32 core), python3 with rns.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
MB="${MBEDTLS_PREFIX:-/opt/homebrew/opt/mbedtls@2}"
BIN="$HERE/build/test_codec"
mkdir -p "$HERE/build"
clang -std=c11 -Wall -Wextra -O1 -I"$MB/include" "$HERE/test_codec.c" -L"$MB/lib" -lmbedcrypto -o "$BIN"
python3 "$HERE/test_codec.py" "$BIN"
python3 "$HERE/test_receiver.py"
