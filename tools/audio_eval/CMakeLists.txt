cmake_minimum_required(VERSION 3.21)
project(satellite_audio_replay LANGUAGES C CXX)

set(ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../..")
set(VOICE "${ROOT}/modules/voice")
set(REFERENCE "${ROOT}/satellite-xmos-firmware/audio_pipelines/reference")
add_compile_definitions(X86_BUILD=1)
add_subdirectory("${ROOT}/modules/core/modules/xcore_math" xcore_math)
add_subdirectory("${VOICE}/modules" voice)
# Use the standard span rather than the old FlatBuffers emulation bundled
# with xmos-ai-tools 1.3.1 (ill-formed assignment on current GCC).
target_compile_features(fwk_voice_module_lib_vnr_inference PRIVATE cxx_std_20)
target_compile_definitions(fwk_voice_module_lib_vnr_inference PRIVATE FLATBUFFERS_USE_STD_SPAN)
function(add_replay pipeline frontend)
    set(target "${pipeline}_replay")
    add_executable("${target}" replay.c settings.c stage_settings.c "${frontend}")
    target_link_libraries("${target}" PRIVATE fwk_voice::ic fwk_voice::ns fwk_voice::agc m)
endfunction()

add_replay(fixed_delay fixed_delay.c)
target_sources(fixed_delay_replay PRIVATE "${REFERENCE}/fixed_delay/aec/aec_process_frame_1thread.c")
target_include_directories(fixed_delay_replay PRIVATE "${VOICE}/examples/bare-metal/shared_src/aec")

foreach(variant IN ITEMS adec adec_alt_arch)
    set(directory "${REFERENCE}/${variant}")
    set(target "${variant}_replay")
    add_replay("${variant}" adec.c)
    target_sources("${target}" PRIVATE
        "${directory}/stage1/stage_1.c"
        "${directory}/stage1/delay_buffer.c"
        "${directory}/aec/aec_process_frame_1thread.c"
    )
    target_include_directories("${target}" PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/host"
        "${directory}" "${directory}/aec" "${directory}/stage1"
    )
    target_compile_definitions("${target}" PRIVATE
        REPLAY_ALT_ARCH=$<STREQUAL:${variant},adec_alt_arch>
    )
    target_link_libraries("${target}" PRIVATE fwk_voice::adec)
endforeach()

add_replay(referenceless referenceless.c)
target_compile_definitions(referenceless_replay PRIVATE REPLAY_NO_AEC=1)
