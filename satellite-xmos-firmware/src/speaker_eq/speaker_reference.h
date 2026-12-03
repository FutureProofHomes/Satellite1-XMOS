#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "speaker_eq/speaker_eq_cmds.h"

#if appconfSPEAKER_EQ_ENABLED && appconfSPEAKER_EQ_PLAYOUT_PREFILL && THIS_XCORE_TILE == 1
#define SPEAKER_REFERENCE_ALIGNED 1
#else
#define SPEAKER_REFERENCE_ALIGNED 0
#endif

#define SPEAKER_REFERENCE_SAMPLES 240
#define SPEAKER_REFERENCE_PDM_SLOTS 2

/* The AEC consumes the left row as its single input. */
static inline void speaker_reference_select_mono(int32_t *left, const int32_t *right, size_t count,
                                                  speaker_eq_aec_reference_t mode)
{
    if (mode == SPEAKER_EQ_AEC_REFERENCE_LEFT) {
        return;
    }
    if (mode == SPEAKER_EQ_AEC_REFERENCE_RIGHT) {
        for (size_t i = 0; i < count; ++i) {
            left[i] = right[i];
        }
        return;
    }
    for (size_t i = 0; i < count; ++i) {
        left[i] = (int32_t)(((int64_t)left[i] + right[i]) / 2);
    }
}

#ifdef __cplusplus
extern "C" {
#endif

/* TX1 is the only writer of this timeline. Before the first valid pair the
 * I2S buffer has no defined sample; do not read it. */
void speaker_reference_tx1(const int32_t *pair, bool consumed_pcm);

/* The tag moves with the corresponding PDM driver ring slot. */
void speaker_reference_pdm_publish(unsigned slot, uint32_t tick);
void speaker_reference_pdm_retire(unsigned slot);

/* The mic task calls once per full retired PDM block. Never waits for TX. */
void speaker_reference_capture(int32_t *left, int32_t *right);

#if appconfSPEAKER_ALIGNMENT_HIL
extern volatile uint32_t speaker_alignment_hil_pdm_drops;
extern volatile uint32_t speaker_alignment_hil_rx_drops;
extern volatile uint32_t speaker_alignment_hil_tx0_empty;
void speaker_alignment_hil_helper(void);
void speaker_alignment_hil_fixture(void);
void speaker_alignment_hil_join(uint32_t us, unsigned dac_frames, unsigned sections, unsigned reason, bool trip);
void speaker_alignment_hil_bank_change(uint32_t us);
#endif

#ifdef __cplusplus
}
#endif
