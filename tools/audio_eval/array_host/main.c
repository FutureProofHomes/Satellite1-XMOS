#include <stdio.h>
#include <string.h>

#include "entry.h"

uint32_t get_reference_time(void) { return 0; }
size_t xPortGetMinimumEverFreeHeapSize(void) { return 0; }

/* The develop firmware applies 10x immediately after PDM capture. */
static int32_t scale_mic(int32_t sample, int gain)
{
    int64_t scaled = (int64_t)sample * gain;
    if (scaled > INT32_MAX) return INT32_MAX;
    if (scaled < INT32_MIN) return INT32_MIN;
    return (int32_t)scaled;
}

static int stage_gain(const char *stage)
{
    if (!strcmp(stage, "agc") || !strcmp(stage, "bypass")) return 10;
    if (!strcmp(stage, "agc-unity")) return 1;
    if (!strcmp(stage, "agc-2x")) return 2;
    if (!strcmp(stage, "agc-4x")) return 4;
    return 0;
}

int main(int argc, char **argv)
{
    const int gain = argc == 3 ? stage_gain(argv[1]) : 0;
    if (!gain) {
        fprintf(stderr, "Usage: %s agc|agc-unity|agc-2x|agc-4x|bypass output.s32 < capture.6ch.s32\n", argv[0]);
        return 2;
    }
    const int bypass = !strcmp(argv[1], "bypass");
    FILE *out = fopen(argv[2], "wb");
    if (!out) {
        perror(argv[2]);
        return 1;
    }
    replay_tile0_init();
    replay_tile1_init();
    for (;;) {
        frame_data_t DWORD_ALIGNED frame = {0};
        int32_t capture[AEC_FRAME_ADVANCE][6] = {0};
        size_t bytes = fread(capture, 1, sizeof(capture), stdin);
        if (ferror(stdin) || bytes % sizeof(capture[0])) return 1;
        if (!bytes) break;
        size_t count = bytes / sizeof(capture[0]);
        for (size_t i = 0; i < count; ++i) {
            for (size_t ch = 0; ch < appconfAUDIO_PIPELINE_MIC_CHANNELS; ++ch) {
                frame.samples[ch][i] = scale_mic(capture[i][ch], gain);
            }
            frame.aec_reference_audio_samples[0][i] = capture[i][4];
            frame.aec_reference_audio_samples[1][i] = capture[i][5];
        }
        if (!bypass) {
            replay_tile1(&frame);
            replay_tile0(&frame);
        }
        if (fwrite(frame.samples[0], sizeof(int32_t), count, out) != count) return 1;
    }
    return fclose(out) == 0 ? 0 : 1;
}
