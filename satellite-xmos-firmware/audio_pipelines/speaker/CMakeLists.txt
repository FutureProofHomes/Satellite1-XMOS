##******************************************
## Create empty audio pipeline
##******************************************

add_library(empty_2ch_pt INTERFACE)
target_sources(empty_2ch_pt
    INTERFACE
        ${CMAKE_CURRENT_LIST_DIR}/passthrough/speaker_pipeline.c
)
target_include_directories(empty_2ch_pt
    INTERFACE
        ${CMAKE_CURRENT_LIST_DIR}
        ${CMAKE_CURRENT_LIST_DIR}/passthrough
)
target_link_libraries(empty_2ch_pt
    INTERFACE
        core::general
        rtos::freertos
)


##*********************************************
## Create aliases for sln_voice example designs
##*********************************************

add_library(sln_voice::app::ffva::sp::passthrough ALIAS empty_2ch_pt)

if(SATELLITE1_SPEAKER_EQ)
    add_library(speaker_eq_pipeline INTERFACE)
    add_library(fph::ffva::speaker_eq ALIAS speaker_eq_pipeline)
    target_sources(speaker_eq_pipeline INTERFACE
        ${CMAKE_CURRENT_LIST_DIR}/eq/speaker_pipeline.c
        ${CMAKE_CURRENT_LIST_DIR}/../../src/speaker_eq/speaker_eq.c
        ${CMAKE_CURRENT_LIST_DIR}/../../src/speaker_eq/speaker_eq_design.c
        ${CMAKE_CURRENT_LIST_DIR}/../../src/speaker_eq/speaker_eq_servicer.c
    )
    target_include_directories(speaker_eq_pipeline INTERFACE ${CMAKE_CURRENT_LIST_DIR})
    target_compile_definitions(speaker_eq_pipeline INTERFACE
        appconfSPEAKER_EQ_ENABLED=1
        appconfSPEAKER_EQ_PLAYOUT_PREFILL=$<BOOL:${SATELLITE1_SPEAKER_EQ_PLAYOUT_PREFILL}>
    )
    target_link_libraries(speaker_eq_pipeline INTERFACE
        core::general
        rtos::freertos
        fph::audio_dsp
    )
    if(SATELLITE1_SPEAKER_EQ_PLAYOUT_PREFILL)
        if(NOT SATELLITE1_SPEAKER_REFERENCE_DELAY_US MATCHES "^(0|[1-9][0-9]*)$"
                OR SATELLITE1_SPEAKER_REFERENCE_DELAY_US GREATER 10000)
            message(FATAL_ERROR "Speaker reference delay must be an integer in 0..10000 us")
        endif()
        target_sources(speaker_eq_pipeline INTERFACE ${CMAKE_CURRENT_LIST_DIR}/eq/speaker_reference.c)
        target_compile_definitions(speaker_eq_pipeline INTERFACE
            appconfSPEAKER_REFERENCE_DELAY_US=${SATELLITE1_SPEAKER_REFERENCE_DELAY_US}
            appconfSPEAKER_ALIGNMENT_HIL=$<BOOL:${SATELLITE1_SPEAKER_ALIGNMENT_HIL}>
        )
        if(SATELLITE1_SPEAKER_ALIGNMENT_HIL)
            target_sources(speaker_eq_pipeline INTERFACE ${CMAKE_CURRENT_LIST_DIR}/eq/speaker_alignment_hil.c)
        endif()
    endif()
endif()
