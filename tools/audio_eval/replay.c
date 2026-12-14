// Host replay of the audio DSP stages, without USB/RTOS scheduling.
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "frontend.h"
#include "ns_api.h"

static ic_state_t DWORD_ALIGNED ic;
static ns_state_t DWORD_ALIGNED ns;
static agc_state_t DWORD_ALIGNED agc;

enum stage { AFTER_AEC, AFTER_IC, AFTER_NS, AFTER_AGC, NS_WITHOUT_IC };

static void process_frame(enum stage stage, int32_t mic[2][AEC_FRAME_ADVANCE],
                          int32_t ref[2][AEC_FRAME_ADVANCE], int32_t output[AEC_FRAME_ADVANCE])
{
    replay_inputs_t DWORD_ALIGNED echo;
    agc_meta_data_t md = {0};
    frontend_process(mic, ref, echo, &md, &ic);
    if (stage == AFTER_AEC) {
        // ic_filter delays its first input in place.
        memcpy(output, echo[0], sizeof(echo[0]));
        return;
    }
    if (stage == NS_WITHOUT_IC) {
        ns_process_frame(&ns, output, echo[0]);
        return;
    }

    int32_t DWORD_ALIGNED clean[AEC_FRAME_ADVANCE];
    ic_filter(&ic, echo[0], echo[1], clean);
    float_s32_t input_vnr, output_vnr;
    ic_calc_vnr_pred(&ic, &input_vnr, &output_vnr);
    md.vnr_flag = float_s32_gt(output_vnr, f32_to_float_s32(0.5));
    ic_adapt(&ic, input_vnr);

    if (stage == AFTER_IC) {
        memcpy(output, clean, sizeof(clean));
        return;
    }
    if (stage == AFTER_NS) {
        ns_process_frame(&ns, output, clean);
        return;
    }
    int32_t DWORD_ALIGNED noise_reduced[AEC_FRAME_ADVANCE];
    ns_process_frame(&ns, noise_reduced, clean);
    agc_process_frame(&agc, output, noise_reduced, &md);
}

int main(int argc, char **argv)
{
    if (argc != 3 || (strcmp(argv[1], "aec") && strcmp(argv[1], "ic") &&
                      strcmp(argv[1], "ns") && strcmp(argv[1], "agc") &&
                      strcmp(argv[1], "ns-only"))) {
        fprintf(stderr, "Usage: %s aec|ic|ns|agc|ns-only output.s32 < capture.6ch.s32\n", argv[0]);
        return 2;
    }
    enum stage stage = AFTER_AGC;
    if (!strcmp(argv[1], "aec")) stage = AFTER_AEC;
    if (!strcmp(argv[1], "ic")) stage = AFTER_IC;
    if (!strcmp(argv[1], "ns")) stage = AFTER_NS;
    if (!strcmp(argv[1], "ns-only")) stage = NS_WITHOUT_IC;
    FILE *out = fopen(argv[2], "wb");
    if (!out) {
        perror(argv[2]);
        return 1;
    }
    ic_init(&ic);
    frontend_init(&ic);
    ns_init(&ns);
    agc_init(&agc, &AGC_PROFILE_ASR);

    // One fresh process per take. Pad only the final DSP frame and emit
    // precisely the input duration so annotation times stay comparable.
    for (;;) {
        int32_t capture[AEC_FRAME_ADVANCE][6] = {0};
        size_t bytes = fread(capture, 1, sizeof(capture), stdin);
        if (ferror(stdin) || bytes % sizeof(capture[0])) {
            fprintf(stderr, "Invalid or incomplete 6-channel PCM input\n");
            return 1;
        }
        if (!bytes) break;
        size_t count = bytes / sizeof(capture[0]);
        int32_t DWORD_ALIGNED mic[2][AEC_FRAME_ADVANCE], ref[2][AEC_FRAME_ADVANCE];
        for (size_t i = 0; i < AEC_FRAME_ADVANCE; ++i) {
            mic[0][i] = capture[i][0];
            mic[1][i] = capture[i][1];
            ref[0][i] = capture[i][4];
            ref[1][i] = capture[i][5];
        }
        int32_t DWORD_ALIGNED output[AEC_FRAME_ADVANCE];
        process_frame(stage, mic, ref, output);
        if (fwrite(output, sizeof(*output), count, out) != count) {
            perror("write PCM");
            return 1;
        }
    }
    return fclose(out) == 0 ? 0 : 1;
}
