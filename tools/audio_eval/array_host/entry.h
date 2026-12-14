#pragma once

#include "audio_pipeline_dsp.h"

void replay_tile0_init(void);
void replay_tile1_init(void);
void replay_tile0(frame_data_t *frame);
void replay_tile1(frame_data_t *frame);
