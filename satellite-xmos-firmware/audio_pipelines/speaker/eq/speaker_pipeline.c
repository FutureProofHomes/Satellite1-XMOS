// This Software is subject to the terms of the XMOS Public Licence: Version 1.

#include <xcore/hwtimer.h>

#include "FreeRTOS.h"
#include "task.h"
#include "rtos_macros.h"

#include "speaker_pipeline.h"
#include "speaker_eq/speaker_eq.h"
#include "speaker_eq/speaker_reference.h"

#if SPEAKER_EQ_ACTIVE

_Static_assert(appconfI2S_AUDIO_SAMPLE_RATE == 48000 &&
               appconfAUDIO_SPK_PIPELINE_FRAME_ADVANCE == 720 &&
               appconfAUDIO_SPK_CHANNELS == 2, "Speaker EQ expects 15 ms stereo PCM at 48 kHz");
_Static_assert(appconfAUDIO_PIPELINE_FRAME_ADVANCE * appconfAUDIO_SPK_PL_SR_FACTOR ==
               appconfAUDIO_SPK_PIPELINE_FRAME_ADVANCE, "Speaker and capture chunk durations differ");

static TaskHandle_t speaker_task;
static TaskHandle_t helper_task;
static speaker_pcm_t *work_pcm;

static void speaker_eq_helper_task(void *arg)
{
    (void)arg;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
#if appconfSPEAKER_ALIGNMENT_HIL
        speaker_alignment_hil_helper();
#endif
        speaker_eq_process_channel(1, work_pcm->samples[1]);
        xTaskNotifyGive(speaker_task);
    }
}

static void receive_and_process(speaker_pcm_t *pcm)
{
    speaker_pipeline_input(pcm);
#if appconfSPEAKER_ALIGNMENT_HIL
    speaker_alignment_hil_fixture();
#endif
    speaker_eq_begin_chunk();

    work_pcm = pcm;
    const uint32_t start = get_reference_time();
    const size_t queued = speaker_pipeline_dac_queued_frames();
    xTaskNotifyGive(helper_task);
    speaker_eq_process_channel(0, pcm->samples[0]);
    /* A deadline miss never relinquishes the helper's ownership of its PCM. */
    ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    const uint32_t ticks = get_reference_time() - start;
    speaker_eq_end_chunk(ticks / (XS1_TIMER_HZ / 1000000), queued);
}

static void speaker_pipeline_task(void *arg)
{
    (void)arg;
    static _Alignas(8) speaker_pcm_t pcm;
#if appconfSPEAKER_EQ_PLAYOUT_PREFILL
    static _Alignas(8) speaker_pcm_t playout;
    speaker_pcm_t *oldest = &pcm;
    speaker_pcm_t *spare = &playout;

    receive_and_process(oldest);
    for (;;) {
        if (speaker_pipeline_dac_queued_frames() == 0) {
            /* Prime (or refill) two complete chunks before restarting TX1.
             * The second submit waits for DAC space, putting the reserve in
             * the DAC ring before the next receive/dispatch can spend it. */
            receive_and_process(spare);
            speaker_pipeline_output(oldest);
            speaker_pcm_t *played = oldest;
            oldest = spare;
            spare = played;
        } else {
            speaker_pipeline_output(oldest);
            taskYIELD();
            receive_and_process(oldest);
        }
    }
#else
    for (;;) {
        receive_and_process(&pcm);
        speaker_pipeline_output(&pcm);
        taskYIELD();
    }
#endif
}

void speaker_pipeline_init(void)
{
    speaker_eq_init();
    speaker_eq_servicer_start();

    BaseType_t status = xTaskCreate(speaker_eq_helper_task, "spk_eq_right",
        configMINIMAL_STACK_SIZE + RTOS_THREAD_STACK_SIZE(speaker_eq_helper_task),
        NULL, appconfAUDIO_PIPELINE_TASK_PRIORITY, &helper_task);
    configASSERT(status == pdPASS);

    status = xTaskCreate(speaker_pipeline_task, "speaker",
        configMINIMAL_STACK_SIZE + RTOS_THREAD_STACK_SIZE(speaker_pipeline_task),
        NULL, appconfAUDIO_PIPELINE_TASK_PRIORITY, &speaker_task);
    configASSERT(status == pdPASS);
}

#endif
