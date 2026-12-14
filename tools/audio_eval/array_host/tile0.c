#include "platform.h"
#include "xassert.h"
#define audio_pipeline_init unused_tile0_init
#include REPLAY_T0

#include "entry.h"

void replay_tile0_init(void)
{
    initialize_pipeline_stages();
}

void replay_tile0(frame_data_t *frame)
{
#if REPLAY_ARRAY
    stage_frontend_and_ic(frame);
#else
    stage_vnr_and_ic(frame);
#endif
    stage_ns(frame);
    stage_agc(frame);
}

#if REPLAY_ARRAY
void array_diag_publish(const array_diag_status_t *status) { (void)status; }
int array_diag_take_peak_reset_request(void) { return 0; }
#endif
