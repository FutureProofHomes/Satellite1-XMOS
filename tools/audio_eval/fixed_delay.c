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

void frontend_init(ic_state_t *ic)
{
    (void)ic;
    aec_init(&main_filter, &shadow_filter, &shared, (uint8_t *)&main_pool, (uint8_t *)&shadow_pool,
             AEC_MAX_Y_CHANNELS, AEC_MAX_X_CHANNELS, AEC_MAIN_FILTER_PHASES, AEC_SHADOW_FILTER_PHASES);
}

void frontend_process(replay_inputs_t mic, replay_inputs_t ref, replay_inputs_t output,
                      agc_meta_data_t *metadata, ic_state_t *ic)
{
    (void)ic;
    aec_process_frame_1thread(&main_filter, &shadow_filter, output, NULL, mic, ref);
    metadata->aec_ref_power = aec_calc_max_input_energy(ref, AEC_MAX_X_CHANNELS);
    metadata->aec_corr_factor = aec_calc_corr_factor(&main_filter, 0);
}
