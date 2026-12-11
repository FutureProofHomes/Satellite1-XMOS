cmake_minimum_required(VERSION 3.21)
project(satellite_audio_replay LANGUAGES C CXX)

set(ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../..")
set(VOICE "${ROOT}/modules/voice")
set(FIXED_DELAY "${ROOT}/satellite-xmos-firmware/audio_pipelines/reference/fixed_delay")
add_compile_definitions(X86_BUILD=1)
add_subdirectory("${ROOT}/modules/core/modules/xcore_math" xcore_math)
add_subdirectory("${VOICE}/modules" voice)
# Use the standard span rather than the old FlatBuffers emulation bundled
# with xmos-ai-tools 1.3.1 (ill-formed assignment on current GCC).
target_compile_features(fwk_voice_module_lib_vnr_inference PRIVATE cxx_std_20)
target_compile_definitions(fwk_voice_module_lib_vnr_inference PRIVATE FLATBUFFERS_USE_STD_SPAN)
add_executable(fixed_delay_replay replay.c "${FIXED_DELAY}/aec/aec_process_frame_1thread.c")
target_include_directories(fixed_delay_replay PRIVATE "${VOICE}/examples/bare-metal/shared_src/aec")
target_link_libraries(fixed_delay_replay PRIVATE fwk_voice::aec fwk_voice::ic fwk_voice::ns fwk_voice::agc m)
