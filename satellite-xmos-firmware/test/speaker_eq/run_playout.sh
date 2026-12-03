#!/bin/sh
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
FW=$(cd "$HERE/../.." && pwd)
OUT=${BUILD_DIR:?Set BUILD_DIR to the test output directory}
mkdir -p "$OUT"

for prefill in 0 1; do
    test="$OUT/speaker_playout_$prefill"
    "${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror \
        -DappconfSPEAKER_EQ_PLAYOUT_PREFILL="$prefill" \
        -I"$HERE/stubs/host" -I"$HERE/stubs" \
        -I"$FW/audio_pipelines/speaker" -I"$FW/src" \
        "$HERE/test_playout.c" "$FW/audio_pipelines/speaker/eq/speaker_pipeline.c" \
        -o "$test"
    "$test" isolated
    "$test" drain
    "$test" backpressure
done
