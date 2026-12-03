#!/bin/sh
# Host-side tests for the AAudio sink state machine.
# Requires only g++ (no Android NDK / device).
set -eu
cd "$(dirname "$0")"
CXX=${CXX:-g++}
OUT=${OUT:-/tmp/aaudio_sink_native_test}
$CXX -std=c++17 -O1 -g \
  -I fake_aaudio \
  fake_aaudio/fake_aaudio.cpp \
  test_aaudio_sink.cpp \
  ../../android/app/src/main/cpp/aaudio_sink.cpp \
  -o "$OUT"
"$OUT"
