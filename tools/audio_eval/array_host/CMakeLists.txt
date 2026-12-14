cmake_minimum_required(VERSION 3.21)
project(satellite_array_replay LANGUAGES C CXX)
set(CMAKE_C_STANDARD 11)
set(SATELLITE_SOURCE "" CACHE PATH "Satellite1 checkout including the four-mic frontend")
if(NOT EXISTS "${SATELLITE_SOURCE}/satellite-xmos-firmware/audio_pipelines/array/beamformer.c")
    message(FATAL_ERROR "Set SATELLITE_SOURCE to a Satellite1 checkout with the array frontend")
endif()

set(STUBS "${SATELLITE_SOURCE}/tests/test_array_host/fw_stubs")
set(FW "${SATELLITE_SOURCE}/satellite-xmos-firmware")
set(AP "${FW}/audio_pipelines")
set(REF "${AP}/reference")

add_compile_definitions(X86_BUILD=1)
add_subdirectory("${SATELLITE_SOURCE}/modules/core/modules/xcore_math" xcore_math)
add_subdirectory("${SATELLITE_SOURCE}/modules/voice/modules" voice)
target_compile_features(fwk_voice_module_lib_vnr PRIVATE cxx_std_20)
target_compile_definitions(fwk_voice_module_lib_vnr PRIVATE FLATBUFFERS_USE_STD_SPAN)
set_source_files_properties(tile0.c PROPERTIES COMPILE_DEFINITIONS THIS_XCORE_TILE=0)
set_source_files_properties(tile1.c PROPERTIES COMPILE_DEFINITIONS THIS_XCORE_TILE=1)

function(add_pipeline name pipeline mode microphones references)
    set(target "${name}_replay")
    add_executable("${target}" main.c tile0.c tile1.c)
    target_compile_definitions("${target}" PRIVATE
        REPLAY_ARRAY=$<BOOL:${mode}>
        REPLAY_T0="${pipeline}/audio_pipeline_t0.c"
        REPLAY_T1="${pipeline}/audio_pipeline_t1.c"
        AEC_MAX_Y_CHANNELS=${microphones} AEC_MAX_X_CHANNELS=${references}
        appconfAUDIO_PIPELINE_PROC_CHANNELS=${microphones}
        appconfARRAY_FRONTEND_MODE=${mode} appconfDEVICE_CTRL_SPI=0
        appconfI2S_AUDIO_SAMPLE_RATE=48000 MIC_ARRAY_CONFIG_MIC_COUNT=${microphones}
        MIC_ARRAY_CONFIG_SAMPLES_PER_FRAME=240 MIC_ARRAY_CONFIG_MCLK_FREQ=24576000
        MIC_ARRAY_CONFIG_PDM_FREQ=3072000)
    target_include_directories("${target}" PRIVATE
        "${STUBS}"
        "${SATELLITE_SOURCE}/modules/core/modules/multitile_support/api"
        "${STUBS}/next"
        "${SATELLITE_SOURCE}/modules/rtos/modules/sw_services/generic_pipeline/api"
        "${SATELLITE_SOURCE}/modules/fph/rtos_device_control/api"
        "${FW}/src" "${FW}/src/control" "${FW}/bsp_config/SATELLITE1"
        "${AP}" "${REF}" "${REF}/${pipeline}" "${REF}/${pipeline}/aec" "${AP}/array")
    target_compile_options("${target}" PRIVATE -UNDEBUG -ffunction-sections -fdata-sections)
    target_link_options("${target}" PRIVATE -Wl,--gc-sections)
    target_link_libraries("${target}" PRIVATE fwk_voice::ic fwk_voice::ns fwk_voice::agc m)
    target_sources("${target}" PRIVATE "${REF}/fixed_delay/aec/aec_process_frame_1thread.c")
    if(mode)
        target_sources("${target}" PRIVATE
            "${REF}/${pipeline}/aec/aec_schedule_array.c"
            "${AP}/array/array_reference.c" "${AP}/array/array_select.c"
            "${AP}/array/array_stats.c" "${AP}/array/beamformer.c"
            "${AP}/array/crossfade.c" "${AP}/array/fractional_delay.c")
    endif()
endfunction()

add_pipeline(develop_fixed_delay fixed_delay 0 2 2)
add_pipeline(fixed_delay_4mic fixed_delay_array 1 4 1)
add_pipeline(fixed_delay_4mic_bf fixed_delay_array 2 4 1)
