#include "frontend.h"
#include "audio_pipeline_dsp.h"
#include "stage_1.h"

static stage_1_state_t DWORD_ALIGNED state;
#if REPLAY_ALT_ARCH
static bool bypass_ic_on_reference = true;
#endif

void frontend_init(ic_state_t *ic, replay_options_t *options)
{
    (void)ic;
    aec_conf_t delay_estimation = {
        .num_y_channels = 1, .num_x_channels = 1, .num_main_filt_phases = 30,
    };
    aec_conf_t normal = {
        .num_x_channels = 2,
        .num_shadow_filt_phases = AEC_SHADOW_FILTER_PHASES,
#if REPLAY_ALT_ARCH
        .num_y_channels = 1, .num_main_filt_phases = 15,
#else
        .num_y_channels = 2, .num_main_filt_phases = AEC_MAIN_FILTER_PHASES,
#endif
    };
    adec_config_t config = {.bypass = 1, .force_de_cycle_trigger = 1};
    const replay_setting_t settings[] = {
        SETTING("aec.adec_bypass", INT, config.bypass, 0, 1),
        SETTING("aec.adec_trigger", INT, config.force_de_cycle_trigger, 0, 1),
#if REPLAY_ALT_ARCH
        SETTING("aec.ic_bypass_on_reference", BOOL, bypass_ic_on_reference, 0, 1),
#endif
    };
    CONFIGURE(options, settings);
#if REPLAY_ALT_ARCH
    if (replay_has(options, "ic.filter_bypass")) {
        if (bypass_ic_on_reference && replay_has(options, "aec.ic_bypass_on_reference"))
            replay_bad_option("ic.filter_bypass", "conflicts with reference-controlled IC bypass");
        bypass_ic_on_reference = false;
    }
#endif
    stage_1_init(&state, &delay_estimation, &normal, &config);
}

void frontend_process(replay_inputs_t mic, replay_inputs_t ref, replay_inputs_t output,
                      agc_meta_data_t *metadata, ic_state_t *ic)
{
    int32_t ref_active;
    float_s32_t correlation[AP_MAX_Y_CHANNELS];
    stage_1_process_frame(&state, output, &metadata->aec_ref_power, correlation, &ref_active, mic, ref);
    metadata->aec_corr_factor = correlation[0];
#if REPLAY_ALT_ARCH
    if (bypass_ic_on_reference) ic->config_params.bypass = ref_active;
#else
    (void)ic;
#endif
}
