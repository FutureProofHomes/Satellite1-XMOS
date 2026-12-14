#include <string.h>

#include "frontend.h"

void frontend_init(ic_state_t *ic, replay_options_t *options)
{
    (void)options;
    ic->ic_adaption_controller_state.adaption_controller_config.input_vnr_threshold =
        f64_to_float_s32(0.5);
    ic->ic_adaption_controller_state.adaption_controller_config.input_vnr_threshold_high =
        f64_to_float_s32(0.75);
}

void frontend_process(replay_inputs_t mic, replay_inputs_t ref, replay_inputs_t output,
                      agc_meta_data_t *metadata, ic_state_t *ic)
{
    (void)ic;
    (void)ref;
    memcpy(output, mic, sizeof(replay_inputs_t));
    metadata->aec_ref_power = AGC_META_DATA_NO_AEC;
    metadata->aec_corr_factor = AGC_META_DATA_NO_AEC;
}
