// Host replay of the audio DSP stages, without USB/RTOS scheduling.
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "stage_settings.h"

static ic_state_t DWORD_ALIGNED ic;
static ns_state_t DWORD_ALIGNED ns;
static agc_state_t DWORD_ALIGNED agc;

enum stage { AFTER_AEC, AFTER_IC, AFTER_NS, AFTER_AGC, NS_WITHOUT_IC };

typedef struct {
    bool aec, ic, ns, agc, vnr;
    float_s32_t vnr_threshold;
} stages_t;

static void process_frame(const stages_t *stages, int32_t mic[2][AEC_FRAME_ADVANCE],
                          int32_t ref[2][AEC_FRAME_ADVANCE], int32_t output[AEC_FRAME_ADVANCE])
{
    replay_inputs_t DWORD_ALIGNED echo;
    agc_meta_data_t md = {0};
    if (stages->aec) {
        frontend_process(mic, ref, echo, &md, &ic);
    } else {
        memcpy(echo, mic, sizeof(echo));
        md.aec_ref_power = AGC_META_DATA_NO_AEC;
        md.aec_corr_factor = AGC_META_DATA_NO_AEC;
    }

    int32_t DWORD_ALIGNED clean[AEC_FRAME_ADVANCE];
    int32_t *current = echo[0];
    if (stages->ic) {
        ic_filter(&ic, echo[0], echo[1], clean);
        float_s32_t input_vnr = f64_to_float_s32(0);
        if (stages->vnr) {
            float_s32_t output_vnr;
            ic_calc_vnr_pred(&ic, &input_vnr, &output_vnr);
            md.vnr_flag = float_s32_gt(output_vnr, stages->vnr_threshold);
        }
        ic_adapt(&ic, input_vnr);
        current = clean;
    }

    int32_t DWORD_ALIGNED noise_reduced[AEC_FRAME_ADVANCE];
    if (stages->ns) {
        ns_process_frame(&ns, noise_reduced, current);
        current = noise_reduced;
    }
    if (stages->agc)
        agc_process_frame(&agc, output, current, &md);
    else
        memcpy(output, current, sizeof(noise_reduced));
}

int main(int argc, char **argv)
{
    if (argc < 3 || (strcmp(argv[1], "aec") && strcmp(argv[1], "ic") &&
                      strcmp(argv[1], "ns") && strcmp(argv[1], "agc") &&
                      strcmp(argv[1], "ns-only"))) {
        fprintf(stderr, "Usage: %s aec|ic|ns|agc|ns-only output.s32 [stage.setting=value ...] < capture.6ch.s32\n", argv[0]);
        return 2;
    }
    enum stage stage = AFTER_AGC;
    if (!strcmp(argv[1], "aec")) stage = AFTER_AEC;
    if (!strcmp(argv[1], "ic")) stage = AFTER_IC;
    if (!strcmp(argv[1], "ns")) stage = AFTER_NS;
    if (!strcmp(argv[1], "ns-only")) stage = NS_WITHOUT_IC;

    replay_arg_t arguments[256];
    if (argc - 3 > (int)(sizeof(arguments) / sizeof(arguments[0])))
        replay_bad_option("replay", "too many settings");
    for (int i = 3; i < argc; ++i) arguments[i - 3] = (replay_arg_t){argv[i], false};
    replay_options_t options = {arguments, argc - 3};
    stages_t stages = {
        .aec = true,
        .ic = stage != AFTER_AEC && stage != NS_WITHOUT_IC,
        .ns = stage == AFTER_NS || stage == AFTER_AGC || stage == NS_WITHOUT_IC,
        .agc = stage == AFTER_AGC,
        .vnr = true,
        .vnr_threshold = f32_to_float_s32(0.5),
    };
    const replay_setting_t settings[] = {
        SETTING("aec.enabled", BOOL, stages.aec, 0, 1),
        SETTING("ic.enabled", BOOL, stages.ic, 0, 1),
        SETTING("ns.enabled", BOOL, stages.ns, 0, 1),
        SETTING("agc.enabled", BOOL, stages.agc, 0, 1),
    };
    CONFIGURE(&options, settings);
    if (stages.ic) {
        const replay_setting_t voice[] = {
            SETTING("ic.vnr", BOOL, stages.vnr, 0, 1),
            SETTING("ic.vnr_threshold", FLOAT, stages.vnr_threshold, 0, 1),
        };
        CONFIGURE(&options, voice);
        ic_init(&ic);
    }
    if (stages.aec) frontend_init(&ic, &options);
    if (stages.ic) configure_ic(&options, &ic);
    if (stages.ns) {
        ns_init(&ns);
        configure_ns(&options, &ns);
    }
    if (stages.agc) {
        agc_config_t config;
        bool has_aec = stages.aec;
#ifdef REPLAY_NO_AEC
        has_aec = false;
#endif
        configure_agc(&options, &config, stages.ic && stages.vnr, has_aec);
        agc_init(&agc, &config);
    }
    for (int i = 0; i < options.count; ++i) {
        if (!arguments[i].used) replay_bad_option(arguments[i].argument, "unknown setting or stage is disabled");
    }
    FILE *out = fopen(argv[2], "wb");
    if (!out) {
        perror(argv[2]);
        return 1;
    }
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
        process_frame(&stages, mic, ref, output);
        if (fwrite(output, sizeof(*output), count, out) != count) {
            perror("write PCM");
            return 1;
        }
    }
    return fclose(out) == 0 ? 0 : 1;
}
