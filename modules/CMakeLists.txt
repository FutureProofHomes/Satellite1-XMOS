## Add frameworks
add_subdirectory(core)

add_subdirectory(io)
add_subdirectory(lib_qspi_fast_read)
add_subdirectory(rtos)

set(SATELLITE1_SPEAKER_EQ AUTO CACHE STRING
    "Build Satellite1 speaker EQ and SPI resource 231 (AUTO: fixed_delay only, ON: all internal variants, OFF: none)")
set_property(CACHE SATELLITE1_SPEAKER_EQ PROPERTY STRINGS AUTO ON OFF)
option(SATELLITE1_SPEAKER_EQ_PLAYOUT_PREFILL "Prime the speaker EQ playout reserve" ON)
option(SATELLITE1_SPEAKER_ALIGNMENT_HIL "Enable RAM-only speaker alignment diagnostics" OFF)
set(SATELLITE1_SPEAKER_REFERENCE_DELAY_US 0 CACHE STRING "Nonnegative causal TX1 reference delay in microseconds")
if(SATELLITE1_SPEAKER_ALIGNMENT_HIL AND NOT (SATELLITE1_SPEAKER_EQ AND SATELLITE1_SPEAKER_EQ_PLAYOUT_PREFILL))
    message(FATAL_ERROR "Speaker alignment HIL requires speaker EQ with prefill")
endif()

add_subdirectory(fph)

if(SATELLITE1_SPEAKER_EQ)
    add_subdirectory(audio_dsp)
endif()

if(${CMAKE_SYSTEM_NAME} STREQUAL XCORE_XS3A)
    ## Need to guard so host targets will not be built
    add_subdirectory(voice)
    add_subdirectory(inferencing)
    add_subdirectory(sw_pll/lib_sw_pll)

    ## The following alias is added to support in intermediate version of fwk_voice
    ##  This can be removed once fwk_voice is updated to use the new, core::lib_tflite_micro alias
    add_library(sdk::inferencing::lib_tflite_micro ALIAS inferencing_tflite_micro)
endif()

## Add additional modules
add_subdirectory(sample_rate_conversion)
add_subdirectory(xscope_fileio)
