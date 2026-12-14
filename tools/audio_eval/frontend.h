#pragma once

#include "aec_api.h"
#include "agc_api.h"
#include "ic_api.h"
#include "settings.h"

typedef int32_t replay_inputs_t[2][AEC_FRAME_ADVANCE];

void frontend_init(ic_state_t *ic, replay_options_t *options);
void frontend_process(replay_inputs_t mic, replay_inputs_t ref, replay_inputs_t output,
                      agc_meta_data_t *metadata, ic_state_t *ic);
