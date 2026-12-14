#include "platform.h"
#include "xassert.h"
#define audio_pipeline_init unused_tile1_init
#include REPLAY_T1

#include "entry.h"

void replay_tile1_init(void)
{
    initialize_pipeline_stages();
}

void replay_tile1(frame_data_t *frame)
{
    stage_delay(frame);
    stage_aec(frame);
}
