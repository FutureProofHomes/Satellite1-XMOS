// This Software is subject to the terms of the XMOS Public Licence: Version 1.

#include <string.h>
#include <xcore/hwtimer.h>

#include "speaker_eq/speaker_reference.h"
#include "src.h"
#include "rtos_macros.h"

#if SPEAKER_REFERENCE_ALIGNED

enum {
    HISTORY_FRAMES = 2048,
    HISTORY_MASK = HISTORY_FRAMES - 1,
    /* At 48 kHz one period is 2083 or 2084 ticks. Allow callback jitter,
     * but reject a stale endpoint or a discontinuity in callback service. */
    MAX_PHASE_TICKS = 2500,
    MAX_PERIOD_TICKS = 4000,
    MAX_CAPTURE_AGE_TICKS = 5000000,
    WARMUP_FRAMES = 3 * (SRC_FF3V_FIR_TAPS_PER_PHASE - 1),
    WINDOW_FRAMES = 3 * SPEAKER_REFERENCE_SAMPLES + WARMUP_FRAMES,
};

typedef struct {
    int32_t left;
    int32_t right;
    /* Low bit marks the first period after a clock discontinuity. Tick is
     * rounded up by at most 10 ns so a future sample cannot look causal. */
    uint32_t stamp;
} tx_period_t;

/* XCORE has coherent, uncached tile SRAM and single-word loads/stores.
 * The writer fills a slot and publishes its sequence with a compiler
 * barrier. The reader reserves one slot for an in-progress overwrite and
 * checks the producer cursor again after consuming the entire window. */
static volatile tx_period_t history[HISTORY_FRAMES];
static volatile uint32_t tx_head;
static volatile bool tx_wrapped_ring;
static uint32_t previous_tx_tick;
static bool tx_initialized;

static volatile uint32_t pdm_ring_ticks[SPEAKER_REFERENCE_PDM_SLOTS];
static uint32_t pdm_capture_tick;

#if appconfSPEAKER_ALIGNMENT_HIL
/* One writer per sub-structure. Read at a debugger halt, checking that the
 * bounded counters have advanced between independent runs or checkpoints. */
volatile uint32_t speaker_alignment_hil_pdm_drops;
volatile uint32_t speaker_alignment_hil_rx_drops;
volatile uint32_t speaker_alignment_hil_tx0_empty;
volatile struct {
    uint32_t periods, initial_empty, held, held_mismatches, clock_gaps, timer_wraps;
    uint32_t held_runs, longest_hold, first_tick, last_hold_end_tick, last_hold_end_wrap;
} speaker_alignment_hil_tx1;

volatile struct {
    uint32_t blocks, aligned, missing, overwritten, injected, timer_wraps;
    uint32_t phase_min, phase_max, phase_last, endpoint, mic_tick, tx_tick;
    uint32_t short_steps, long_steps, seq_discontinuities;
    uint32_t max_selection_ticks, max_delivery_ticks, last_missing_tick;
    uint32_t first_tick, last_missing_wrap;
} speaker_alignment_hil_capture = { .phase_min = UINT32_MAX };

static int32_t last_pcm_left, last_pcm_right;
static uint32_t hold_length;
static uint32_t diagnostic_pdm_tick, diagnostic_endpoint;
static bool diagnostic_previous_aligned;
#endif

void speaker_reference_tx1(const int32_t *pair, bool consumed_pcm)
{
#if appconfSPEAKER_ALIGNMENT_HIL
    ++speaker_alignment_hil_tx1.periods;
#endif
    if (!tx_initialized && !consumed_pcm) {
#if appconfSPEAKER_ALIGNMENT_HIL
        ++speaker_alignment_hil_tx1.initial_empty;
#endif
        return;
    }

    const uint32_t tick = (get_reference_time() + 1u) & ~1u;
    const bool gap = tx_initialized && tick - previous_tx_tick > MAX_PERIOD_TICKS;
    const uint32_t head = tx_head;
    volatile tx_period_t *period = &history[head & HISTORY_MASK];
    period->left = pair[0];
    period->right = pair[1];
    period->stamp = tick | gap;

#if appconfSPEAKER_ALIGNMENT_HIL
    if (!tx_initialized) {
        speaker_alignment_hil_tx1.first_tick = tick;
    }
    if (tx_initialized && tick < previous_tx_tick) {
        ++speaker_alignment_hil_tx1.timer_wraps;
    }
    speaker_alignment_hil_tx1.clock_gaps += gap;
    if (consumed_pcm) {
        if (hold_length) {
            if (hold_length > speaker_alignment_hil_tx1.longest_hold) {
                speaker_alignment_hil_tx1.longest_hold = hold_length;
            }
            speaker_alignment_hil_tx1.last_hold_end_tick = tick;
            speaker_alignment_hil_tx1.last_hold_end_wrap = speaker_alignment_hil_tx1.timer_wraps;
            hold_length = 0;
        }
        last_pcm_left = pair[0];
        last_pcm_right = pair[1];
    } else {
        speaker_alignment_hil_tx1.held_runs += hold_length++ == 0;
        ++speaker_alignment_hil_tx1.held;
        speaker_alignment_hil_tx1.held_mismatches += pair[0] != last_pcm_left || pair[1] != last_pcm_right;
    }
#endif
    previous_tx_tick = tick;
    tx_initialized = true;
    RTOS_MEMORY_BARRIER();
    tx_head = head + 1;
    if (head == HISTORY_MASK) {
        tx_wrapped_ring = true;
    }
}

void speaker_reference_pdm_publish(unsigned slot, uint32_t tick)
{
    pdm_ring_ticks[slot] = tick;
}

void speaker_reference_pdm_retire(unsigned slot)
{
    pdm_capture_tick = pdm_ring_ticks[slot];
}

static uint32_t period_tick(uint32_t seq)
{
    return history[seq & HISTORY_MASK].stamp & ~1u;
}

/* The span searched is less than 43 ms. Unsigned subtraction interprets
 * time differences on the 100 MHz clock across its 42.95 s wrap. */
static bool window_end(uint32_t head, uint32_t now, uint32_t target, uint32_t *end)
{
    const unsigned available = (tx_wrapped_ring || head >= HISTORY_MASK) ? HISTORY_MASK : head;
    if (available < WINDOW_FRAMES || now - target > MAX_CAPTURE_AGE_TICKS ||
        now - period_tick(head - 1) > MAX_CAPTURE_AGE_TICKS) {
        return false;
    }

    /* Search in sequence order, not raw (wrapping) tick order. If even the
     * newest period is stale for this capture, the phase check rejects it. */
    const uint32_t oldest = head - available;
    unsigned lo = 0;
    unsigned hi = available;
    while (lo < hi) {
        const unsigned mid = lo + (hi - lo) / 2;
        if (target - period_tick(oldest + mid) < UINT32_C(0x80000000)) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    if (lo < WINDOW_FRAMES) {
        return false;
    }
    *end = oldest + lo - 1;
    return target - period_tick(*end) <= MAX_PHASE_TICKS;
}

static bool render_window(uint32_t start, int32_t *left, int32_t *right)
{
    /* Warming the existing polyphase FIR from actual preceding periods makes
     * any of the three output phases valid, even after held TX1 periods. */
    _Alignas(8) int32_t state[2][SRC_FF3V_FIR_NUM_PHASES][SRC_FF3V_FIR_TAPS_PER_PHASE] = {{{0}}};
    for (unsigned i = 0; i < WINDOW_FRAMES; i += 3) {
        int64_t l = 0, r = 0;
        for (unsigned phase = 0; phase < 3; ++phase) {
            const volatile tx_period_t *p = &history[(start + i + phase) & HISTORY_MASK];
            if ((p->stamp & 1u) && i + phase != 0) {
                return false;
            }
            if (phase < 2) {
                l = src_ds3_voice_add_sample(l, state[0][phase], src_ff3v_fir_coefs[phase], p->left);
                r = src_ds3_voice_add_sample(r, state[1][phase], src_ff3v_fir_coefs[phase], p->right);
            } else {
                l = src_ds3_voice_add_final_sample(l, state[0][phase], src_ff3v_fir_coefs[phase], p->left);
                r = src_ds3_voice_add_final_sample(r, state[1][phase], src_ff3v_fir_coefs[phase], p->right);
            }
        }
        if (i >= WARMUP_FRAMES) {
            const unsigned out = (i - WARMUP_FRAMES) / 3;
            left[out] = (int32_t)l;
            right[out] = (int32_t)r;
        }
    }
    return true;
}

#if appconfSPEAKER_ALIGNMENT_HIL
static void record_selection_time(uint32_t start)
{
    const uint32_t elapsed = get_reference_time() - start;
    if (elapsed > speaker_alignment_hil_capture.max_selection_ticks) {
        speaker_alignment_hil_capture.max_selection_ticks = elapsed;
    }
}
#endif

void speaker_reference_capture(int32_t *left, int32_t *right)
{
    const uint32_t mic_tick = pdm_capture_tick;
    uint32_t target = mic_tick - appconfSPEAKER_REFERENCE_DELAY_US * (XS1_TIMER_HZ / 1000000);
#if appconfSPEAKER_ALIGNMENT_HIL
    if (!speaker_alignment_hil_capture.blocks) {
        speaker_alignment_hil_capture.first_tick = mic_tick;
    } else if (mic_tick < diagnostic_pdm_tick) {
        ++speaker_alignment_hil_capture.timer_wraps;
    }
    diagnostic_pdm_tick = mic_tick;
    /* Exercise the same unavailable-history path with a single expired lookup. */
    if (++speaker_alignment_hil_capture.blocks == 3600) {
        target -= MAX_CAPTURE_AGE_TICKS + 1;
        ++speaker_alignment_hil_capture.injected;
    }
#endif
    const uint32_t head = tx_head;
    RTOS_MEMORY_BARRIER();
    /* Read the current clock after the TX cursor, so a newly published
     * frame cannot appear to have arrived after 'now'. */
    const uint32_t now = get_reference_time();
#if appconfSPEAKER_ALIGNMENT_HIL
    const uint32_t delivery = now - mic_tick;
    if (delivery > speaker_alignment_hil_capture.max_delivery_ticks) {
        speaker_alignment_hil_capture.max_delivery_ticks = delivery;
    }
#endif
    uint32_t end;
    if (window_end(head, now, target, &end)) {
        const uint32_t start = end + 1 - WINDOW_FRAMES;
        const uint32_t tick = period_tick(end);
        const bool complete = render_window(start, left, right);
        RTOS_MEMORY_BARRIER();
        const bool retained = tx_head - start < HISTORY_FRAMES;
        if (complete && retained) {
#if appconfSPEAKER_ALIGNMENT_HIL
            const uint32_t phase = target - tick;
            ++speaker_alignment_hil_capture.aligned;
            if (phase < speaker_alignment_hil_capture.phase_min) speaker_alignment_hil_capture.phase_min = phase;
            if (phase > speaker_alignment_hil_capture.phase_max) speaker_alignment_hil_capture.phase_max = phase;
            speaker_alignment_hil_capture.phase_last = phase;
            speaker_alignment_hil_capture.endpoint = end;
            speaker_alignment_hil_capture.mic_tick = mic_tick;
            speaker_alignment_hil_capture.tx_tick = tick;
            if (diagnostic_previous_aligned) {
                const uint32_t step = end - diagnostic_endpoint;
                speaker_alignment_hil_capture.short_steps += step == 719;
                speaker_alignment_hil_capture.long_steps += step == 721;
                speaker_alignment_hil_capture.seq_discontinuities += step < 719 || step > 721;
            }
            diagnostic_endpoint = end;
            diagnostic_previous_aligned = true;
            record_selection_time(now);
#else
            (void)tick;
#endif
            return;
        }
#if appconfSPEAKER_ALIGNMENT_HIL
        speaker_alignment_hil_capture.overwritten += !retained;
#endif
    }

    /* Keep mic cadence and AEC frame ownership. Do not mix stale or partial
     * references into a block that cannot be reconstructed in full. */
    memset(left, 0, SPEAKER_REFERENCE_SAMPLES * sizeof(*left));
    memset(right, 0, SPEAKER_REFERENCE_SAMPLES * sizeof(*right));
#if appconfSPEAKER_ALIGNMENT_HIL
    ++speaker_alignment_hil_capture.missing;
    speaker_alignment_hil_capture.last_missing_tick = mic_tick;
    speaker_alignment_hil_capture.last_missing_wrap = speaker_alignment_hil_capture.timer_wraps;
    diagnostic_previous_aligned = false;
    record_selection_time(now);
#endif
}

#endif
