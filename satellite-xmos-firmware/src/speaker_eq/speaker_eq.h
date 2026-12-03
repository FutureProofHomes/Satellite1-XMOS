#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <platform.h>

#include "app_conf.h"
#include "platform/driver_instances.h"
#include "speaker_eq/speaker_eq_cmds.h"

#ifndef appconfSPEAKER_EQ_ENABLED
#define appconfSPEAKER_EQ_ENABLED 0
#endif

#if appconfSPEAKER_EQ_ENABLED && appconfDEVICE_CTRL_SPI && ON_TILE(SPEAKER_PIPELINE_TILE_NO)
#define SPEAKER_EQ_ACTIVE 1
#else
#define SPEAKER_EQ_ACTIVE 0
#endif

/* Servicers the EQ registers; the SPI host on tile 0 waits for every one. */
#define SPEAKER_EQ_NUM_SERVICERS ((appconfSPEAKER_EQ_ENABLED && appconfDEVICE_CTRL_SPI) ? 1 : 0)

#if SPEAKER_EQ_ACTIVE

/* Starts the design task; call before the speaker pipeline stages run. */
void speaker_eq_init(void);

/* The speaker task snapshots once, then dispatches one call per lane in any
 * order. Both calls must finish before end_chunk or the next begin_chunk. */
void speaker_eq_begin_chunk(void);
void speaker_eq_process_channel(unsigned channel, int32_t *samples);
void speaker_eq_end_chunk(uint32_t dispatch_us, size_t dac_queued_frames);

/* Starts the resource 231 servicer task on this tile. */
void speaker_eq_servicer_start(void);

speaker_eq_aec_reference_t speaker_eq_get_aec_reference(void);

/* Resource 231 commands, called from the servicer. False rejects the payload. */
bool speaker_eq_cmd_write(uint8_t cmd_id, const uint8_t *payload, size_t len);
bool speaker_eq_cmd_read(uint8_t cmd_id, uint8_t *payload, size_t len);

#endif
