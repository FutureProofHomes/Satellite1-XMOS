#!/bin/sh
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
FW=$(cd "$HERE/../.." && pwd)
ROOT=$(cd "$FW/.." && pwd)
SRC="$ROOT/modules/sample_rate_conversion/lib_src/lib_src"
BUILD=${BUILD_DIR:?Set BUILD_DIR to the EQ-on firmware build directory}
OUT="$BUILD/reference-test"
PYTHON=${PYTHON:-python3}
mkdir -p "$OUT"

compile_reference() {
    delay=$1
    shift
    "$@" -std=c11 -O2 -DTHIS_XCORE_TILE=1 -DappconfSPEAKER_EQ_ENABLED=1 \
        -DappconfSPEAKER_EQ_PLAYOUT_PREFILL=1 -DappconfSPEAKER_REFERENCE_DELAY_US="$delay" \
        -I"$HERE/stubs/host" -I"$HERE/stubs" -I"$FW/src" -I"$SRC/api" \
        -I"$SRC/src/fixed_factor_of_3" -I"$SRC/src/fixed_factor_of_3/ds3" \
        -I"$SRC/src/fixed_factor_of_3/os3" -I"$SRC/src/fixed_factor_of_3_voice" \
        -I"$SRC/src/fixed_factor_vpu_voice" -I"$SRC/src/multirate_hifi" \
        -I"$SRC/src/multirate_hifi/ssrc" -I"$SRC/src/multirate_hifi/asrc" \
        "$HERE/test_reference.c" "$FW/audio_pipelines/speaker/eq/speaker_reference.c"
}

for delay in 0 1000; do
    compile_reference "$delay" "${CC:-cc}" -Wall -Wextra -Werror -Wno-attributes \
        -fsanitize=address,undefined -o "$OUT/reference-host-$delay"
    "$OUT/reference-host-$delay"
done

compile_reference 0 xcc -target=XCORE-AI-EXPLORER -DREFERENCE_XTC=1 \
    "$BUILD/modules/sample_rate_conversion/liblib_src.a" -o "$OUT/reference.xe"
"$PYTHON" - "$OUT/reference.xe" <<'PY'
import subprocess
import sys

subprocess.run(["xsim", sys.argv[1]], timeout=150, check=True)
PY
