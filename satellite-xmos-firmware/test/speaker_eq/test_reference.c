/* Timing and sample checks for the production TX1/PDM reference reconstruction. */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "src.h"
#include "speaker_eq/speaker_reference.h"

enum { CAPTURE = SPEAKER_REFERENCE_SAMPLES, FIXTURE = 8192, HOLD_START = 1500, HOLD_END = 2365 };
static uint32_t clock_now;
static uint64_t tx_time = UINT32_MAX - 1000000u;
static unsigned periods;
static int32_t left[CAPTURE], right[CAPTURE], want[2][CAPTURE];
static int32_t held_pair[2];

uint32_t get_reference_time(void) { return clock_now; }

static int32_t pcm(unsigned period, unsigned ch)
{
    /* A repeated pair for 865 periods, with unlike L/R content. */
    if (period >= HOLD_START && period < HOLD_END) period = HOLD_START - 1;
    return (int32_t)(((period + 41 * ch) * (37 + 6 * ch) % 4093) * 65536) - (1 << 27);
}

static uint32_t push_until(unsigned end)
{
    assert(end < FIXTURE);
    for (; periods <= end; ++periods) {
        clock_now = (uint32_t)(tx_time + 6250ull * periods / 3);
        const bool consumed = periods < HOLD_START || periods >= HOLD_END;
        if (consumed) {
            held_pair[0] = pcm(periods, 0);
            held_pair[1] = pcm(periods, 1);
        }
        speaker_reference_tx1(held_pair, consumed);
    }
    return clock_now;
}

static void reconstruct(unsigned slot, uint32_t capture, uint32_t now)
{
    const uint32_t extra_delay = appconfSPEAKER_REFERENCE_DELAY_US * 100u;
    capture += extra_delay;
    now += extra_delay;
    speaker_reference_pdm_publish(slot, capture);
    /* The other buffered mic block must not replace the retired block's tag. */
    speaker_reference_pdm_publish(slot ^ 1, capture + 1500000);
    speaker_reference_pdm_retire(slot);
    clock_now = now;
    speaker_reference_capture(left, right);
}

static void expect_silence(void)
{
    for (unsigned i = 0; i < CAPTURE; ++i) {
        assert(left[i] == 0 && right[i] == 0);
    }
}

static void expect_reference(unsigned endpoint)
{
    /* Independent continuous FIR replay from the beginning of the phase
     * grid, not just the preceding 69 periods selected by production. */
    const unsigned phase_start = (endpoint + 1) % 3;
    const unsigned first_output = endpoint + 1 - CAPTURE * 3;
    for (unsigned ch = 0; ch < 2; ++ch) {
        _Alignas(8) int32_t state[3][SRC_FF3V_FIR_TAPS_PER_PHASE] = {{0}};
        for (unsigned i = phase_start; i <= endpoint; i += 3) {
            const int64_t first = src_ds3_voice_add_sample(0, state[0], src_ff3v_fir_coefs[0], pcm(i, ch));
            const int64_t second = src_ds3_voice_add_sample(first, state[1], src_ff3v_fir_coefs[1], pcm(i+1, ch));
            const int32_t result = src_ds3_voice_add_final_sample(second, state[2], src_ff3v_fir_coefs[2], pcm(i+2, ch));
            if (i >= first_output) want[ch][(i - first_output) / 3] = result;
        }
    }
    assert(memcmp(left, want[0], sizeof(left)) == 0);
    assert(memcmp(right, want[1], sizeof(right)) == 0);
    assert(memcmp(left, right, sizeof(left)) != 0);
}

#ifndef REFERENCE_XTC
static int32_t weights[3][SRC_FF3V_FIR_TAPS_PER_PHASE] = {{13}, {17}, {19}};
const int32_t (*src_ff3v_fir_coefs_c)[SRC_FF3V_FIR_TAPS_PER_PHASE] = weights;
static bool overwrite_during_read;

int64_t src_ds3_voice_add_sample(int64_t sum, int32_t data[], const int32_t coefs[], int32_t sample)
{
    if (overwrite_during_read) {
        overwrite_during_read = false;
        push_until(periods + 2060);
    }
    /* A bounded host filter with phase-dependent weights and a nonzero
     * last tap. The XTC build checks bit-exact results with the shipped FIR. */
    sum += data[SRC_FF3V_FIR_TAPS_PER_PHASE - 2];
    memmove(data + 1, data, (SRC_FF3V_FIR_TAPS_PER_PHASE - 1) * sizeof(*data));
    data[0] = sample;
    return sum + (int64_t)coefs[0] * sample;
}

int64_t src_ds3_voice_add_final_sample(int64_t sum, int32_t data[], const int32_t coefs[], int32_t sample)
{
    return src_ds3_voice_add_sample(sum, data, coefs, sample) / 64;
}
#endif

#ifndef REFERENCE_XTC
static void check_multi_minute_clock(void)
{
    /* Sample continuously for three full timer periods (about 129 s). A
     * constant, asymmetric signal isolates long-run timestamp selection. */
    const int32_t pair[] = {2700000, -1800000};
    int32_t expected_left = 0, expected_right = 0;
    const uint64_t origin = tx_time + 6250ull * periods / 3;
    for (unsigned i = 0; i < 6200000; ++i) {
        clock_now = (uint32_t)(origin + 6250ull * i / 3);
        speaker_reference_tx1(pair, true);
        if (i % 96000 == 999) {
            reconstruct(0, clock_now + 50, clock_now + 200);
            if (i == 999) {
                expected_left = left[0];
                expected_right = right[0];
                assert(expected_left > 0 && expected_right < 0);
            }
            for (unsigned j = 0; j < CAPTURE; ++j) {
                assert(left[j] == expected_left && right[j] == expected_right);
            }
        }
    }
}
#endif

int main(void)
{
    speaker_reference_tx1(NULL, false);  /* Unknown startup data must not be read. */
    reconstruct(0, clock_now, clock_now);
    expect_silence();
    const uint32_t early = push_until(100);
    reconstruct(1, early, early + 20);
    expect_silence();

    uint32_t end = push_until(879); /* Wrap between startup and this block. */
    reconstruct(0, end + 77, end + 500);
    expect_reference(879);
    end = push_until(1599); /* Real history already crosses the held interval. */
    uint32_t ahead = push_until(1612);
    reconstruct(1, end + 317, ahead);
    expect_reference(1599);
    end = push_until(2320); /* One-sample phase step; still in the hold. */
    reconstruct(0, end + 2079, end + 2090);
    expect_reference(2320);
    end = push_until(3041); /* History crosses the 865-period hold to live data. */
    reconstruct(0, end + 73, end + 400);
    expect_reference(3041);

    ahead = push_until(5200);
    reconstruct(0, end, ahead);   /* Expired and overwritten history. */
    expect_silence();
    reconstruct(1, ahead + 13000, ahead + 15000); /* No timely TX period. */
    expect_silence();
    reconstruct(1, ahead + 67, ahead + 200);
    expect_reference(5200);

#ifndef REFERENCE_XTC
    overwrite_during_read = true;
    reconstruct(1, ahead + 67, ahead + 200);
    expect_silence();  /* Writer lapped the reader mid-reconstruction. */
    assert(!overwrite_during_read);
#endif
    tx_time += 8000; /* A callback-service discontinuity, not a held sample. */
    const unsigned after_gap = periods;
    end = push_until(after_gap + 50);
    reconstruct(0, end + 73, end + 400);
    expect_silence();
    end = push_until(after_gap + 801);
    reconstruct(1, end + 73, end + 400);
    expect_reference(after_gap + 801);
#ifndef REFERENCE_XTC
    check_multi_minute_clock();
#endif
    puts("PASS: TX1/PDM alignment startup, stereo phases, 865 held periods, timer wrap, history loss and recovery");
    return 0;
}
