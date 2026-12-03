/* Executes the firmware worker and helper with deterministic RX, DAC and
 * scheduler boundaries. Virtual time is measured in 48 kHz stereo frames. */
#include <assert.h>
#include <setjmp.h>
#include <stdio.h>
#include <string.h>

#include "FreeRTOS.h"
#include "speaker_pipeline.h"
#include "speaker_eq/speaker_eq.h"
#include <xcore/hwtimer.h>

enum { CHUNK = 720, DAC_CAPACITY = 864, NUM_CHUNKS = 30, STRESS_AT = 9 };

typedef struct {
    void (*fn)(void *);
    unsigned notifications;
} test_task_t;

typedef struct {
    speaker_pcm_t *address;
    bool live;
} test_slot_t;

static test_task_t speaker, helper, *running = &speaker;
static test_slot_t slots[1 + appconfSPEAKER_EQ_PLAYOUT_PREFILL];
static jmp_buf stop_speaker, stop_helper;
static speaker_pcm_t *writing;
static bool joined;
static unsigned captured, played, referenced;
static unsigned now, dac_end, dispatch, headroom, gaps, stress_duration, reference_pause;
static unsigned captured_at_restart, recovery_headroom, gaps_at_recovery;

static void advance(unsigned until)
{
    assert(until >= now);
    if (played && until > dac_end) {
        gaps += until - (now > dac_end ? now : dac_end);
    }
    now = until;
}

uint32_t get_reference_time(void)
{
    return (uint32_t)((uint64_t)now * XS1_TIMER_HZ / appconfI2S_AUDIO_SAMPLE_RATE);
}

BaseType_t xTaskCreate(void (*fn)(void *), const char *name, uint32_t stack_words,
                       void *arg, UBaseType_t priority, TaskHandle_t *handle)
{
    (void)stack_words;
    (void)arg;
    (void)priority;
    test_task_t *task = strcmp(name, "speaker") == 0 ? &speaker : &helper;
    assert(!task->fn);
    task->fn = fn;
    *handle = task;
    return pdPASS;
}

BaseType_t xTaskNotifyGive(TaskHandle_t handle)
{
    test_task_t *target = handle;
    assert(target != running && target->notifications == 0);
    if (target == &helper) {
        dispatch = now;
    }
    ++target->notifications;
    return pdPASS;
}

uint32_t ulTaskNotifyTake(BaseType_t clear, TickType_t wait)
{
    assert(clear == pdTRUE && wait == portMAX_DELAY);
    if (running == &speaker && !speaker.notifications) {
        assert(helper.notifications == 1 && !joined);
        running = &helper;
        if (setjmp(stop_helper) == 0) {
            helper.fn(NULL);
            assert(false);
        }
        running = &speaker;
    }
    if (running == &helper && !helper.notifications) {
        longjmp(stop_helper, 1);
    }
    assert(running->notifications == 1);
    return running->notifications--;
}

void taskYIELD(void) {}
void speaker_eq_init(void) {}
void speaker_eq_servicer_start(void) {}
void speaker_eq_begin_chunk(void) {}

static int32_t sample(unsigned id, unsigned ch, unsigned i)
{
    return (int32_t)(100000 * id + 1000 * ch + i);
}

static test_slot_t *slot_for(const speaker_pcm_t *pcm)
{
    for (unsigned i = 0; i < sizeof(slots) / sizeof(slots[0]); ++i) {
        if (slots[i].address == pcm || !slots[i].address) {
            return &slots[i];
        }
    }
    assert(false);
    return NULL;
}

void speaker_pipeline_input(speaker_pcm_t *pcm)
{
    assert(!writing && played == referenced);
    /* Stop before receiving data beyond the fixture; the stream stays live. */
    if (played == NUM_CHUNKS) {
        longjmp(stop_speaker, 1);
    }
    test_slot_t *slot = slot_for(pcm);
    assert(!slot->live);
    slot->address = pcm;
    slot->live = true;
    const unsigned ready = (++captured) * CHUNK;
    if (now < ready) {
        advance(ready);
    }
    for (unsigned ch = 0; ch < 2; ++ch) {
        for (unsigned i = 0; i < CHUNK; ++i) {
            pcm->samples[ch][i] = sample(captured, ch, i);
        }
    }
    writing = pcm;
    joined = false;
}

size_t speaker_pipeline_dac_queued_frames(void)
{
    return dac_end > now ? dac_end - now : 0;
}

void speaker_eq_process_channel(unsigned ch, int32_t *pcm)
{
    assert(writing && pcm == writing->samples[ch]);
    assert(running == (ch == 0 ? &speaker : &helper));
    const unsigned time = ch == 0 ? 48 : (captured == STRESS_AT ? stress_duration : 144);
    if (dispatch + time > now) {
        advance(dispatch + time);
    }
    if (ch == 1) {
        /* No callback or RX can reuse the PCM even if the DAC has run dry. */
        assert(!joined && played < captured && played == referenced);
    }
    for (unsigned i = 0; i < CHUNK; ++i) {
        assert(pcm[i] == sample(captured, ch, i));
        pcm[i] = -pcm[i];
    }
}

void speaker_eq_end_chunk(uint32_t dispatch_us, size_t queued)
{
    assert(writing && !joined && !helper.notifications && !speaker.notifications);
    assert(dispatch_us == (uint32_t)(now - dispatch) * 1000000 / appconfI2S_AUDIO_SAMPLE_RATE);
    if (captured == STRESS_AT) {
        headroom = queued;
    }
    if (captured == STRESS_AT + 4) {
        recovery_headroom = queued;
        gaps_at_recovery = gaps;
    }
    joined = true;
    writing = NULL;
}

void speaker_pipeline_output(const speaker_pcm_t *pcm)
{
    assert(!writing && joined && played == referenced);
    test_slot_t *slot = slot_for(pcm);
    assert(slot->live && slot->address == pcm);
    const size_t queued = speaker_pipeline_dac_queued_frames();
    if (queued > DAC_CAPACITY - CHUNK) {
        advance(dac_end - (DAC_CAPACITY - CHUNK));
    }
    if (dac_end < now) {
        dac_end = now;
    }
    dac_end += CHUNK;
    for (unsigned ch = 0; ch < 2; ++ch) {
        for (unsigned i = 0; i < CHUNK; ++i) {
            assert(pcm->samples[ch][i] == -sample(played + 1, ch, i));
        }
    }
    ++played;
    assert(played != 1 || captured == 1 + appconfSPEAKER_EQ_PLAYOUT_PREFILL);
    if (played == STRESS_AT) {
        captured_at_restart = captured;
    }
    /* Model reference work after DAC submission, optionally with backpressure. */
    advance(now + (played == STRESS_AT - 1 ? reference_pause : 58));
    ++referenced;
    slot->live = false;
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    const bool drain = strcmp(argv[1], "drain") == 0;
    const bool backpressure = strcmp(argv[1], "backpressure") == 0;
    assert(drain || backpressure || strcmp(argv[1], "isolated") == 0);
    reference_pause = backpressure ? CHUNK * 2 : 58;
    stress_duration = drain ? 1248 : (backpressure ? 144 : 576);

    speaker_pipeline_init();
    if (setjmp(stop_speaker) == 0) {
        speaker.fn(NULL);
        assert(false);
    }
    assert(played == NUM_CHUNKS && played == referenced);
    if (appconfSPEAKER_EQ_PLAYOUT_PREFILL) {
        if (!backpressure) {
            assert(headroom >= CHUNK);
        }
        assert((gaps != 0) == (drain || backpressure));
        assert(captured_at_restart == STRESS_AT + (drain || backpressure));
        assert(recovery_headroom >= CHUNK && gaps_at_recovery == gaps);
    } else {
        assert(gaps > 0 && headroom < CHUNK && captured_at_restart == STRESS_AT);
    }
    printf("prefill=%d case=%s: %u frames of DAC headroom (%u after recovery), "
           "%u gap frames, %u ordered chunks\n",
           appconfSPEAKER_EQ_PLAYOUT_PREFILL, argv[1], headroom, recovery_headroom, gaps, played);
    return 0;
}
