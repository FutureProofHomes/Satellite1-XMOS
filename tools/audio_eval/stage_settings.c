#include "stage_settings.h"

void configure_ic(replay_options_t *options, ic_state_t *ic)
{
    ic_adaption_controller_config_t *adapt = &ic->ic_adaption_controller_state.adaption_controller_config;
    int mode = adapt->adaption_config;
    const replay_setting_t settings[] = {
        SETTING("ic.filter_bypass", U8, ic->config_params.bypass, 0, 1),
        SETTING("ic.gamma_log2", INT, ic->config_params.gamma_log2, -30, 30),
        SETTING("ic.sigma_xx_shift", UINT, ic->config_params.sigma_xx_shift, 0, 30),
        SETTING("ic.ema_alpha", Q30, ic->config_params.ema_alpha_q30, 0, 1),
        SETTING("ic.delta", FLOAT, ic->config_params.delta, 1e-30, 1e9),
        SETTING("ic.energy_alpha", Q30, adapt->energy_alpha_q30, 0, 1),
        SETTING("ic.fast_ratio_threshold", FLOAT, adapt->fast_ratio_threshold, 1e-9, 1e9),
        SETTING("ic.hold_leakage", FLOAT, adapt->high_input_vnr_hold_leakage_alpha, 0, 1),
        SETTING("ic.recovery_leakage", FLOAT, adapt->instability_recovery_leakage_alpha, 0, 1),
        SETTING("ic.input_vnr_threshold", FLOAT, adapt->input_vnr_threshold, 0, 1),
        SETTING("ic.input_vnr_threshold_high", FLOAT, adapt->input_vnr_threshold_high, 0, 1),
        SETTING("ic.input_vnr_threshold_low", FLOAT, adapt->input_vnr_threshold_low, 0, 1),
        SETTING("ic.adapt_counter_limit", UINT, adapt->adapt_counter_limit, 0, 1000000),
        SETTING("ic.adapt", U8, adapt->enable_adaption, 0, 1),
        SETTING("ic.adaptation", INT, mode, 0, 2),
        SETTING("ic.vnr_alpha", Q30, ic->vnr_pred_state.pred_alpha_q30, 0, 1),
    };
    CONFIGURE(options, settings);
    if (replay_has(options, "ic.input_vnr_threshold") || replay_has(options, "ic.input_vnr_threshold_low") ||
        replay_has(options, "ic.input_vnr_threshold_high")) {
        if (float_s32_gt(adapt->input_vnr_threshold_low, adapt->input_vnr_threshold) ||
            float_s32_gt(adapt->input_vnr_threshold, adapt->input_vnr_threshold_high))
            replay_bad_option("ic.input_vnr_threshold", "require low <= threshold <= high");
    }
    adapt->adaption_config = mode;
}

void configure_ns(replay_options_t *options, ns_state_t *ns)
{
    const replay_setting_t settings[] = {
        SETTING("ns.delta", FLOAT, ns->delta, 1e-9, 1000),
        SETTING("ns.alpha_d", FLOAT, ns->alpha_d, 0, 1),
        SETTING("ns.alpha_s", FLOAT, ns->alpha_s, 0, 1),
        SETTING("ns.alpha_p", FLOAT, ns->alpha_p, 0, 1),
        SETTING("ns.reset_period", UINT, ns->reset_period, NS_FRAME_ADVANCE, 1000000000),
    };
    CONFIGURE(options, settings);
    float_s32_t one = f64_to_float_s32(1);
    if (replay_has(options, "ns.alpha_d")) ns->one_minus_aplha_d = float_s32_sub(one, ns->alpha_d);
    if (replay_has(options, "ns.alpha_s")) ns->one_minus_alpha_s = float_s32_sub(one, ns->alpha_s);
    if (replay_has(options, "ns.alpha_p")) ns->one_minus_alpha_p = float_s32_sub(one, ns->alpha_p);
}

void configure_agc(replay_options_t *options, agc_config_t *agc, bool has_vnr, bool has_aec)
{
    int fixed = 0;
    const replay_setting_t profile[] = {SETTING("agc.fixed", INT, fixed, 0, 1)};
    CONFIGURE(options, profile);
    *agc = fixed ? AGC_PROFILE_FIXED_GAIN : AGC_PROFILE_ASR;
    if (fixed) agc->gain = f64_to_float_s32(1);
    const replay_setting_t settings[] = {
        SETTING("agc.adapt", INT, agc->adapt, 0, 1),
        SETTING("agc.adapt_on_vnr", INT, agc->adapt_on_vnr, 0, 1),
        SETTING("agc.soft_clipping", INT, agc->soft_clipping, 0, 1),
        SETTING("agc.gain", FLOAT, agc->gain, 0, 1000000),
        SETTING("agc.max_gain", FLOAT, agc->max_gain, 0, 1000000),
        SETTING("agc.min_gain", FLOAT, agc->min_gain, 0, 1000000),
        SETTING("agc.upper_threshold", FLOAT, agc->upper_threshold, 0, 1),
        SETTING("agc.lower_threshold", FLOAT, agc->lower_threshold, 0, 1),
        SETTING("agc.gain_inc", FLOAT, agc->gain_inc, 1, 16),
        SETTING("agc.gain_dec", FLOAT, agc->gain_dec, 1e-9, 1),
        SETTING("agc.lc_enabled", INT, agc->lc_enabled, 0, 1),
        SETTING("agc.lc_n_frame_far", INT, agc->lc_n_frame_far, 0, 1000000),
        SETTING("agc.lc_n_frame_near", INT, agc->lc_n_frame_near, 0, 1000000),
        SETTING("agc.lc_corr_threshold", FLOAT, agc->lc_corr_threshold, 0, 1),
        SETTING("agc.lc_bg_power_gamma", FLOAT, agc->lc_bg_power_gamma, 0, 1),
        SETTING("agc.lc_gamma_inc", FLOAT, agc->lc_gamma_inc, 0, 16),
        SETTING("agc.lc_gamma_dec", FLOAT, agc->lc_gamma_dec, 0, 1),
        SETTING("agc.lc_far_delta", FLOAT, agc->lc_far_delta, 0, 1e9),
        SETTING("agc.lc_near_delta", FLOAT, agc->lc_near_delta, 0, 1e9),
        SETTING("agc.lc_near_delta_far_active", FLOAT, agc->lc_near_delta_far_active, 0, 1e9),
        SETTING("agc.lc_gain_max", FLOAT, agc->lc_gain_max, 0, 16),
        SETTING("agc.lc_gain_double_talk", FLOAT, agc->lc_gain_double_talk, 0, 16),
        SETTING("agc.lc_gain_silence", FLOAT, agc->lc_gain_silence, 0, 16),
        SETTING("agc.lc_gain_min", FLOAT, agc->lc_gain_min, 0, 16),
    };
    CONFIGURE(options, settings);
    if (!has_vnr || !agc->adapt) {
        if (agc->adapt_on_vnr && replay_has(options, "agc.adapt_on_vnr"))
            replay_bad_option("agc.adapt_on_vnr", "requires adaptive gain and IC voice estimation");
        agc->adapt_on_vnr = 0;
    }
    if (agc->lc_enabled && !has_aec)
        replay_bad_option("agc.lc_enabled", "requires active echo cancellation");
    if (agc->adapt && (float_s32_gt(agc->min_gain, agc->gain) ||
                       float_s32_gt(agc->gain, agc->max_gain) ||
                       !float_s32_gt(agc->upper_threshold, agc->lower_threshold)))
        replay_bad_option("agc", "require min_gain <= gain <= max_gain and lower_threshold < upper_threshold");
}
