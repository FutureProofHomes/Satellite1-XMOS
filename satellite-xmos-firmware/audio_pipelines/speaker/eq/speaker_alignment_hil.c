// This Software is subject to the terms of the XMOS Public Licence: Version 1.

#include "FreeRTOS.h"
#include "task.h"
#include "speaker_eq/speaker_eq.h"
#include "speaker_eq/speaker_eq_design.h"
#include "speaker_eq/speaker_reference.h"

#if SPEAKER_REFERENCE_ALIGNED && appconfSPEAKER_ALIGNMENT_HIL

volatile struct {
    uint32_t chunks, active, max_sections, max_join_us, min_dac_frames;
    uint32_t bank_changes, design_writes, rejected_writes, forced_late, overload_trips;
    uint32_t max_bank_change_join_us;
} speaker_alignment_hil_eq = { .min_dac_frames = UINT32_MAX };

void speaker_alignment_hil_helper(void)
{
    static unsigned calls;
    if (++calls == 2000) {
        ++speaker_alignment_hil_eq.forced_late;
        vTaskDelay(pdMS_TO_TICKS(26));
    }
}

void speaker_alignment_hil_fixture(void)
{
    static unsigned phase;
    static unsigned next = 334;
    if (speaker_alignment_hil_eq.chunks != next || phase == 12) {
        return;
    }

    speaker_eq_slot_params_t p = {
        .preamp_db = 6.0f, .limiter_db = -1.0f, .attack_ms = 1.0f, .release_ms = 100.0f,
        .filter_count = 14,
        .filters = {
            { SPEAKER_EQ_FILTER_HIGHPASS_LR24, 1, 50.0f, 0.0f, 0.7f },
            { SPEAKER_EQ_FILTER_LOWPASS_LR24, 1, 18000.0f, 0.0f, 0.7f },
        }
    };
    float freq = 100.0f;
    for (unsigned i = 2; i < p.filter_count; ++i) {
        const uint8_t type = i == 2 && (phase & 1) ? SPEAKER_EQ_FILTER_LOW_SHELF : SPEAKER_EQ_FILTER_PEAK;
        p.filters[i] = (speaker_eq_filter_t){ type, 1, freq, (i & 1) ? 2.0f : -3.0f, 2.0f };
        freq *= 1.5f;
    }
    uint8_t payload[SPEAKER_EQ_SLOT_BYTES];
    speaker_eq_encode_slot(1, &p, payload);
    const bool written = speaker_eq_cmd_write(SPEAKER_EQ_CMD_SET_SLOT, payload, sizeof(payload));
    speaker_alignment_hil_eq.design_writes += written;
    speaker_alignment_hil_eq.rejected_writes += !written;
    if (phase == 0) {
        const uint8_t routing[] = {1, 1};
        speaker_alignment_hil_eq.rejected_writes += !speaker_eq_cmd_write(
            SPEAKER_EQ_CMD_SET_ROUTING, routing, sizeof(routing));
    }
    ++phase;
    next += 667;
}

void speaker_alignment_hil_join(uint32_t us, unsigned dac_frames, unsigned sections, unsigned reason, bool trip)
{
    ++speaker_alignment_hil_eq.chunks;
    speaker_alignment_hil_eq.overload_trips += trip;
    if (reason == SPEAKER_EQ_BYPASS_NONE) {
        ++speaker_alignment_hil_eq.active;
        if (us > speaker_alignment_hil_eq.max_join_us) speaker_alignment_hil_eq.max_join_us = us;
        if (sections > speaker_alignment_hil_eq.max_sections) speaker_alignment_hil_eq.max_sections = sections;
        if (dac_frames < speaker_alignment_hil_eq.min_dac_frames) speaker_alignment_hil_eq.min_dac_frames = dac_frames;
    }
}

void speaker_alignment_hil_bank_change(uint32_t us)
{
    ++speaker_alignment_hil_eq.bank_changes;
    if (us > speaker_alignment_hil_eq.max_bank_change_join_us) speaker_alignment_hil_eq.max_bank_change_join_us = us;
}

#endif
