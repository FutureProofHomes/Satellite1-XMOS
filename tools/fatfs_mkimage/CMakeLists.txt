cmake_minimum_required(VERSION 3.21)

project(satellite1_fatfs_mkimage LANGUAGES C)

if(CMAKE_CROSSCOMPILING)
    message(FATAL_ERROR "fatfs_mkimage must be built with a native C compiler.")
endif()

set(FRAMEWORK_RTOS_ROOT_PATH "${CMAKE_CURRENT_LIST_DIR}/../../modules/rtos")
add_subdirectory("${FRAMEWORK_RTOS_ROOT_PATH}/tools/fatfs_mkimage" bin)
