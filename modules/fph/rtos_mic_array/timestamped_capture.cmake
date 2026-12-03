# Attach metadata at the pinned driver's ring publication/retirement points.
# Generate a task-local source so neither the upstream submodule nor the
# non-timestamped driver changes. Reject upstream layout changes at configure.
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${MIC_ARRAY_DRIVER}")
file(READ "${MIC_ARRAY_DRIVER}" mic_array_source)

function(add_capture_hook anchor replacement)
    string(FIND "${mic_array_source}" "${anchor}" position)
    if(position EQUAL -1)
        message(FATAL_ERROR "Timestamped PDM capture cannot locate driver hook: ${anchor}")
    endif()
    string(LENGTH "${anchor}" length)
    math(EXPR end "${position} + ${length}")
    string(SUBSTRING "${mic_array_source}" ${end} -1 rest)
    string(FIND "${rest}" "${anchor}" duplicate)
    if(NOT duplicate EQUAL -1)
        message(FATAL_ERROR "Timestamped PDM capture driver hook is ambiguous: ${anchor}")
    endif()
    string(REPLACE "${anchor}" "${replacement}" mic_array_source "${mic_array_source}")
    set(mic_array_source "${mic_array_source}" PARENT_SCOPE)
endfunction()

add_capture_hook([=[#include "rtos_mic_array.h"]=] [=[#include "rtos_mic_array.h"
#include <xcore/hwtimer.h>
#include "speaker_eq/speaker_reference.h"]=])

add_capture_hook([=[    if (words_remaining <= words_free) {]=] [=[    if (words_remaining <= words_free) {
        const unsigned stamp_slot = ctx->recv_buffer.write_index /
            (MIC_ARRAY_CONFIG_SAMPLES_PER_FRAME * MIC_ARRAY_CONFIG_MIC_COUNT);]=])

add_capture_hook([=[        ctx->recv_buffer.total_written += MIC_ARRAY_CONFIG_SAMPLES_PER_FRAME * MIC_ARRAY_CONFIG_MIC_COUNT;]=]
    [=[        speaker_reference_pdm_publish(stamp_slot, get_reference_time());
        RTOS_MEMORY_BARRIER();
        ctx->recv_buffer.total_written += MIC_ARRAY_CONFIG_SAMPLES_PER_FRAME * MIC_ARRAY_CONFIG_MIC_COUNT;]=])

add_capture_hook([=[        rtos_printf("mic rx overrun\n");]=] [=[#if appconfSPEAKER_ALIGNMENT_HIL
        ++speaker_alignment_hil_pdm_drops;
#endif
        rtos_printf("mic rx overrun\n");]=])

add_capture_hook([=[    if (!ctx->recv_blocked) {
        while (words_remaining) {]=] [=[    if (!ctx->recv_blocked) {
        const unsigned stamp_slot = ctx->recv_buffer.read_index /
            (MIC_ARRAY_CONFIG_SAMPLES_PER_FRAME * MIC_ARRAY_CONFIG_MIC_COUNT);
        while (words_remaining) {]=])

add_capture_hook([=[        ctx->recv_buffer.total_read += frame_count * MIC_ARRAY_CONFIG_MIC_COUNT;]=]
    [=[        speaker_reference_pdm_retire(stamp_slot);
        RTOS_MEMORY_BARRIER();
        ctx->recv_buffer.total_read += frame_count * MIC_ARRAY_CONFIG_MIC_COUNT;]=])

add_capture_hook([=[    xassert(buffer_size >= MIC_ARRAY_CONFIG_SAMPLES_PER_FRAME);]=]
    [=[    xassert(buffer_size == SPEAKER_REFERENCE_PDM_SLOTS * MIC_ARRAY_CONFIG_SAMPLES_PER_FRAME);]=])

set(TIMESTAMPED_MIC_ARRAY_DRIVER "${CMAKE_CURRENT_BINARY_DIR}/rtos_mic_array_timestamped.c")
file(CONFIGURE OUTPUT "${TIMESTAMPED_MIC_ARRAY_DRIVER}" CONTENT "${mic_array_source}" @ONLY)
