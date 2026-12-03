#!/bin/sh
# Builds the speaker EQ tests for xsim and checks them against the Python model.
# Needs the XTC tools on PATH and a configured firmware build (for the
# lib_audio_dsp and lib_xcore_math archives): cmake --build build --target lib_audio_dsp
set -e

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
BUILD=${BUILD_DIR:-$ROOT/build}
SRC=$ROOT/satellite-xmos-firmware/src
PYTHON=${PYTHON:-python3}
FULL_REFERENCE=${FULL_REFERENCE:-0}
case "$FULL_REFERENCE" in
    0) OUT=$BUILD/speaker_eq_test; TIMEOUT=300 ;;
    1) OUT=$BUILD/speaker_eq_full_reference; TIMEOUT=1800 ;;
    *) echo "FULL_REFERENCE must be 0 or 1" >&2; exit 2 ;;
esac

mkdir -p "$OUT"
xcc -target=XCORE-AI-EXPLORER -Os -g -DTHIS_XCORE_TILE=0 \
    -DSPEAKER_EQ_FULL_REFERENCE="$FULL_REFERENCE" \
    -I"$HERE/stubs" \
    -I"$SRC" \
    -I"$ROOT/modules/core/modules/multitile_support/api" \
    -I"$ROOT/modules/audio_dsp/lib_audio_dsp/lib_audio_dsp/api" \
    -I"$ROOT/modules/core/modules/xcore_math/lib_xcore_math/lib_xcore_math/api" \
    "$HERE/test_speaker_eq.c" \
    "$SRC/speaker_eq/speaker_eq.c" \
    "$SRC/speaker_eq/speaker_eq_design.c" \
    "$BUILD/modules/audio_dsp/liblib_audio_dsp.a" \
    "$BUILD/modules/core/modules/xcore_math/lib_xcore_math/lib_xcore_math/liblib_xcore_math.a" \
    -o "$OUT/test_speaker_eq.xe"

echo "Running xsim (log: $OUT/xsim.log)"
"$PYTHON" - "$OUT" "$TIMEOUT" <<'PY'
import pathlib
import subprocess
import sys

out = pathlib.Path(sys.argv[1])
with (out / "xsim.log").open("w") as log:
    subprocess.run(["xsim", out / "test_speaker_eq.xe"], stdout=log,
                   stderr=subprocess.STDOUT, timeout=int(sys.argv[2]), check=True)
PY
echo "Checking against the Python model"
"$PYTHON" "$HERE/check_speaker_eq.py" "$OUT/xsim.log"
