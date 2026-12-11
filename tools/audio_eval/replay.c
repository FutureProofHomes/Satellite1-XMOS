// Host replay of Satellite1 fixed_delay (zero static delay). The firmware's
// frame processor and XMOS libraries do the DSP; no USB/RTOS timing model.
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "aec_api.h"
#include "agc_api.h"
#include "ic_api.h"
#include "ns_api.h"

#define AEC_MAX_Y_CHANNELS 2
#define AEC_MAX_X_CHANNELS 2
#define AEC_MAIN_FILTER_PHASES 10
#define AEC_SHADOW_FILTER_PHASES 5
#include "aec_memory_pool.h"

void aec_process_frame_1thread(aec_state_t *, aec_state_t *,
                               int32_t (*)[AEC_FRAME_ADVANCE], int32_t (*)[AEC_FRAME_ADVANCE],
                               const int32_t (*)[AEC_FRAME_ADVANCE], const int32_t (*)[AEC_FRAME_ADVANCE]);

static aec_state_t main_filter, shadow_filter;
static aec_shared_state_t shared;
static aec_memory_pool_t DWORD_ALIGNED main_pool;
static aec_shadow_filt_memory_pool_t DWORD_ALIGNED shadow_pool;
static ic_state_t DWORD_ALIGNED ic;
static ns_state_t DWORD_ALIGNED ns;
static agc_state_t DWORD_ALIGNED agc;

enum stage { AFTER_AEC, AFTER_NS, AFTER_AGC };

static void process_frame(enum stage stage, int32_t mic[2][AEC_FRAME_ADVANCE],
                          int32_t ref[2][AEC_FRAME_ADVANCE], int32_t output[AEC_FRAME_ADVANCE])
{
    int32_t DWORD_ALIGNED echo[2][AEC_FRAME_ADVANCE];
    aec_process_frame_1thread(&main_filter, &shadow_filter, echo, NULL, mic, ref);
    if (stage == AFTER_AEC) {
        // ic_filter delays its first input in place.
        memcpy(output, echo[0], sizeof(echo[0]));
        return;
    }

    agc_meta_data_t md = {0};
    md.aec_ref_power = aec_calc_max_input_energy(ref, AEC_MAX_X_CHANNELS);
    md.aec_corr_factor = aec_calc_corr_factor(&main_filter, 0);
    int32_t DWORD_ALIGNED clean[AEC_FRAME_ADVANCE];
    ic_filter(&ic, echo[0], echo[1], clean);
    float_s32_t input_vnr, output_vnr;
    ic_calc_vnr_pred(&ic, &input_vnr, &output_vnr);
    md.vnr_flag = float_s32_gt(output_vnr, f32_to_float_s32(0.5));
    ic_adapt(&ic, input_vnr);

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
    if (argc != 3 || (strcmp(argv[1], "aec") && strcmp(argv[1], "ns") && strcmp(argv[1], "agc"))) {
        fprintf(stderr, "Usage: fixed_delay_replay aec|ns|agc output.s32 < capture.6ch.s32\n");
        return 2;
    }
    enum stage stage = AFTER_AGC;
    if (!strcmp(argv[1], "aec")) stage = AFTER_AEC;
    if (!strcmp(argv[1], "ns")) stage = AFTER_NS;
    FILE *out = fopen(argv[2], "wb");
    if (!out) {
        perror(argv[2]);
        return 1;
    }
    aec_init(&main_filter, &shadow_filter, &shared, (uint8_t *)&main_pool, (uint8_t *)&shadow_pool,
             AEC_MAX_Y_CHANNELS, AEC_MAX_X_CHANNELS, AEC_MAIN_FILTER_PHASES, AEC_SHADOW_FILTER_PHASES);
    ic_init(&ic);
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
