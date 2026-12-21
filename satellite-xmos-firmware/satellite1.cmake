query_tools_version()

set(FATFS_MKIMAGE "" CACHE FILEPATH "Native fatfs_mkimage executable for data partition targets")
set(FATFS_MKIMAGE_COMMAND fatfs_mkimage)
set(FATFS_INPUT_FILE "${CMAKE_CURRENT_LIST_DIR}/filesystem_support/demo.txt")
if(FATFS_MKIMAGE)
    set(FATFS_MKIMAGE_COMMAND "${FATFS_MKIMAGE}")
endif()

foreach(FFVA_AP ${FFVA_PIPELINES_INT})
    set(SPEAKER_PIPELINE sln_voice::app::ffva::sp::passthrough)
    if(SATELLITE1_SPEAKER_EQ AND
       (NOT SATELLITE1_SPEAKER_EQ STREQUAL "AUTO" OR FFVA_AP STREQUAL "fixed_delay"))
        set(SPEAKER_PIPELINE fph::ffva::speaker_eq)
    endif()

    set(FFVA_INT_COMPILE_DEFINITIONS
    ${APP_COMPILE_DEFINITIONS}
        appconfEXTERNAL_MCLK=0
        appconfI2S_ENABLED=1
        appconfI2S_MODE=appconfI2S_MODE_MASTER
        appconfI2S_AUDIO_SAMPLE_RATE=48000
        appconfDEVICE_CTRL_SPI=1
    )

    if(${FFVA_AP} STREQUAL bypass )
      set(PL_NAME fixed_delay)
      list(APPEND FFVA_INT_COMPILE_DEFINITIONS appconfPIPELINE_BYPASS=1)
    else()
      set(PL_NAME ${FFVA_AP})
      list(APPEND FFVA_INT_COMPILE_DEFINITIONS appconfPIPELINE_BYPASS=0)
    endif()

    # message(${FFVA_INT_COMPILE_DEFINITIONS})
    
    #**********************
    # Tile Targets
    #**********************
    set(TARGET_NAME tile0_satellite1_firmware_${FFVA_AP})
    add_executable(${TARGET_NAME} EXCLUDE_FROM_ALL)
    target_sources(${TARGET_NAME} PUBLIC ${APP_SOURCES})
    target_include_directories(${TARGET_NAME} PUBLIC ${APP_INCLUDES})
    target_compile_definitions(${TARGET_NAME}
        PUBLIC
            ${FFVA_INT_COMPILE_DEFINITIONS}
            THIS_XCORE_TILE=0
    )
    target_compile_options(${TARGET_NAME} PRIVATE ${APP_COMPILER_FLAGS})
    target_link_libraries(${TARGET_NAME}
        PUBLIC
            ${APP_COMMON_LINK_LIBRARIES}
            fph::ffva::satellite1
            fph::ffva::ap::${PL_NAME}
            ${SPEAKER_PIPELINE}
    )
    target_link_options(${TARGET_NAME} PRIVATE ${APP_LINK_OPTIONS})
    unset(TARGET_NAME)

    set(TARGET_NAME tile1_satellite1_firmware_${FFVA_AP})
    add_executable(${TARGET_NAME} EXCLUDE_FROM_ALL)
    if(SPEAKER_PIPELINE STREQUAL "fph::ffva::speaker_eq" AND SATELLITE1_SPEAKER_EQ_PLAYOUT_PREFILL)
        set_property(TARGET ${TARGET_NAME} PROPERTY SATELLITE1_TIMESTAMPED_CAPTURE TRUE)
    endif()
    target_sources(${TARGET_NAME} PUBLIC ${APP_SOURCES})
    target_include_directories(${TARGET_NAME} PUBLIC ${APP_INCLUDES})
    target_compile_definitions(${TARGET_NAME}
        PUBLIC
            ${FFVA_INT_COMPILE_DEFINITIONS}
            THIS_XCORE_TILE=1
    )
    target_compile_options(${TARGET_NAME} PRIVATE ${APP_COMPILER_FLAGS})
    target_link_libraries(${TARGET_NAME}
        PUBLIC
            ${APP_COMMON_LINK_LIBRARIES}
            fph::ffva::satellite1
            fph::ffva::ap::${PL_NAME}
            ${SPEAKER_PIPELINE}
    )
    target_link_options(${TARGET_NAME} PRIVATE ${APP_LINK_OPTIONS})
    unset(TARGET_NAME)

    #*********************
    # Create version.h
    #*********************
    SET(VERSIONING_CMD "build")
    if(ALLOW_DIRTY_VERSIONING)
        list(APPEND VERSIONING_CMD "--allow-dirty")
    endif()
    if(USE_DEV_TRACKING)
        list(APPEND VERSIONING_CMD "--track")
    endif()

    add_custom_target(satellite1_firmware_${FFVA_AP}_versioning
        COMMAND ${Python3_EXECUTABLE} ${VERSIONING_SCRIPT} ${VERSIONING_CMD} satellite1_firmware_${FFVA_AP}
        COMMENT "Running versioning.py build satellite1_firmware_${FFVA_AP}"
        VERBATIM
    )
    add_dependencies(tile0_satellite1_firmware_${FFVA_AP} satellite1_firmware_${FFVA_AP}_versioning)
    add_dependencies(tile1_satellite1_firmware_${FFVA_AP} satellite1_firmware_${FFVA_AP}_versioning)

    #**********************
    # Merge binaries
    #**********************    
    merge_binaries(satellite1_firmware_${FFVA_AP} tile0_satellite1_firmware_${FFVA_AP} tile1_satellite1_firmware_${FFVA_AP} 1)

    #**********************
    # Create run and debug targets
    #**********************
    create_run_target(satellite1_firmware_${FFVA_AP})
    create_debug_target(satellite1_firmware_${FFVA_AP})
    create_upgrade_img_target(satellite1_firmware_${FFVA_AP} ${XTC_VERSION_MAJOR} ${XTC_VERSION_MINOR})
    
    #**********************
    # Create data partition support targets
    #**********************
    set(TARGET_NAME satellite1_firmware_${FFVA_AP})
    set(DATA_PARTITION_FILE ${TARGET_NAME}_data_partition.bin)
    set(FATFS_FILE ${TARGET_NAME}_fat.fs)
    set(FATFS_CONTENTS_DIR ${TARGET_NAME}_fatmktmp)

    add_custom_command(
        OUTPUT ${FATFS_FILE}
        COMMAND ${CMAKE_COMMAND} -E rm -rf ${FATFS_CONTENTS_DIR}
        COMMAND ${CMAKE_COMMAND} -E make_directory ${FATFS_CONTENTS_DIR}/contents/fs
        COMMAND ${CMAKE_COMMAND} -E copy ${FATFS_INPUT_FILE} ${FATFS_CONTENTS_DIR}/contents/fs/
        COMMAND ${FATFS_MKIMAGE_COMMAND} --input=${FATFS_CONTENTS_DIR}/contents
                --output=${FATFS_CONTENTS_DIR}/${FATFS_FILE}
        COMMAND ${CMAKE_COMMAND} -E rename ${FATFS_CONTENTS_DIR}/${FATFS_FILE} ${FATFS_FILE}
        DEPENDS ${FATFS_INPUT_FILE} ${FATFS_MKIMAGE}
        COMMENT
            "Create filesystem"
        VERBATIM
    )

    # The filesystem is the only component in the data partition. CI uses the
    # standalone partition file, and both partition collection and flashing use it.
    add_custom_command(
        OUTPUT ${DATA_PARTITION_FILE}
        COMMAND ${CMAKE_COMMAND} -E copy ${FATFS_FILE} ${DATA_PARTITION_FILE}
        DEPENDS ${FATFS_FILE}
        COMMENT
            "Create data partition"
        VERBATIM
    )
    add_custom_target(make_partition_image_${TARGET_NAME} DEPENDS ${DATA_PARTITION_FILE})
    set_target_properties(make_partition_image_${TARGET_NAME} PROPERTIES
        ADDITIONAL_CLEAN_FILES ${FATFS_CONTENTS_DIR}
    )

    create_data_partition_directory(
        #[[ Target ]]                   ${TARGET_NAME}
        #[[ Copy Files ]]               "${FATFS_FILE};${DATA_PARTITION_FILE}"
        #[[ Dependencies ]]             make_partition_image_${TARGET_NAME}
    )
        
    create_flash_image_target(
        #[[ Target ]]                  ${TARGET_NAME}
        #[[ Boot Partition Size ]]     0x100000
    #   #[[ Data Partition Contents ]] ${DATA_PARTITION_FILE}
    #   #[[ Dependencies ]]            ${DATA_PARTITION_FILE}

    )
    create_flash_app_target(
        #[[ Target ]]                  ${TARGET_NAME}
        #[[ Boot Partition Size ]]     0x100000
        #[[ Data Partition Contents ]] ${DATA_PARTITION_FILE}
        #[[ Dependencies ]]            make_partition_image_${TARGET_NAME}
    )
endforeach()
