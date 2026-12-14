#include "frontend.h"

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

void frontend_init(ic_state_t *ic, replay_options_t *options)
{
    (void)ic;
    int main_phases = AEC_MAIN_FILTER_PHASES, shadow_phases = AEC_SHADOW_FILTER_PHASES;
    const replay_setting_t dimensions[] = {
        SETTING("aec.main_phases", INT, main_phases, 1, AEC_MAIN_FILTER_PHASES),
        SETTING("aec.shadow_phases", INT, shadow_phases, 1, AEC_SHADOW_FILTER_PHASES),
    };
    CONFIGURE(options, dimensions);
    if (shadow_phases > main_phases)
        replay_bad_option("aec.shadow_phases", "must not exceed aec.main_phases");
    aec_init(&main_filter, &shadow_filter, &shared, (uint8_t *)&main_pool, (uint8_t *)&shadow_pool,
             AEC_MAX_Y_CHANNELS, AEC_MAX_X_CHANNELS, main_phases, shadow_phases);

    coherence_mu_config_params_t *mu = &shared.config_params.coh_mu_conf;
    shadow_filt_config_params_t *shadow = &shared.config_params.shadow_filt_conf;
    aec_core_config_params_t *core = &shared.config_params.aec_core_conf;
    int adaptation = mu->adaption_config;
    int ema_alpha = (int)core->ema_alpha_q30;
    const replay_setting_t settings[] = {
        SETTING("aec.adaptation", INT, adaptation, 0, 2),
        SETTING("aec.force_mu", Q30, mu->force_adaption_mu_q30, 0, 1),
        SETTING("aec.coh_alpha", FLOAT, mu->coh_alpha, 0, 1),
        SETTING("aec.coh_slow_alpha", FLOAT, mu->coh_slow_alpha, 0, 1),
        SETTING("aec.coh_thresh_slow", FLOAT, mu->coh_thresh_slow, 0, 1),
        SETTING("aec.coh_thresh_abs", FLOAT, mu->coh_thresh_abs, 0, 1),
        SETTING("aec.mu_scalar", FLOAT, mu->mu_scalar, 0, 16),
        SETTING("aec.eps", FLOAT, mu->eps, 1e-30, 1),
        SETTING("aec.thresh_minus20db", FLOAT, mu->thresh_minus20dB, 0, 1),
        SETTING("aec.x_energy_thresh", FLOAT, mu->x_energy_thresh, 0, 1e9),
        SETTING("aec.mu_coh_time", UINT, mu->mu_coh_time, 0, 1000000),
        SETTING("aec.mu_shad_time", UINT, mu->mu_shad_time, 0, 1000000),
        SETTING("aec.shadow_mu", FLOAT, shadow->shadow_mu, 0, 1),
        SETTING("aec.shadow_sigma_thresh", FLOAT, shadow->shadow_sigma_thresh, 0, 1000),
        SETTING("aec.shadow_copy_thresh", FLOAT, shadow->shadow_copy_thresh, 0, 1000),
        SETTING("aec.shadow_reset_thresh", FLOAT, shadow->shadow_reset_thresh, 0, 1000),
        SETTING("aec.shadow_delay_thresh", FLOAT, shadow->shadow_delay_thresh, 0, 1e9),
        SETTING("aec.shadow_x_energy_thresh", FLOAT, shadow->x_energy_thresh, 0, 1e9),
        SETTING("aec.shadow_better_thresh", INT, shadow->shadow_better_thresh, 0, 1000000),
        SETTING("aec.shadow_zero_thresh", INT, shadow->shadow_zero_thresh, 0, 1000000),
        SETTING("aec.shadow_reset_timer", INT, shadow->shadow_reset_timer, 0, 1000000),
        SETTING("aec.gamma_log2", INT, core->gamma_log2, -30, 30),
        SETTING("aec.sigma_xx_shift", UINT, core->sigma_xx_shift, 0, 30),
        SETTING("aec.delta_force_on", FLOAT, core->delta_adaption_force_on, 1e-30, 1e9),
        SETTING("aec.delta_min", FLOAT, core->delta_min, 1e-30, 1e9),
        SETTING("aec.ema_alpha", Q30, ema_alpha, 0, 1),
    };
    CONFIGURE(options, settings);
    mu->adaption_config = adaptation;
    core->ema_alpha_q30 = ema_alpha;
}

void frontend_process(replay_inputs_t mic, replay_inputs_t ref, replay_inputs_t output,
                      agc_meta_data_t *metadata, ic_state_t *ic)
{
    (void)ic;
    aec_process_frame_1thread(&main_filter, &shadow_filter, output, NULL, mic, ref);
    metadata->aec_ref_power = aec_calc_max_input_energy(ref, AEC_MAX_X_CHANNELS);
    metadata->aec_corr_factor = aec_calc_corr_factor(&main_filter, 0);
}
