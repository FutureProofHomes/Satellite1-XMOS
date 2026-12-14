#pragma once

#include "frontend.h"
#include "ns_api.h"

void configure_ic(replay_options_t *options, ic_state_t *ic);
void configure_ns(replay_options_t *options, ns_state_t *ns);
void configure_agc(replay_options_t *options, agc_config_t *agc, bool has_vnr, bool has_aec);
