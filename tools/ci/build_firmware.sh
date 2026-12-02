#!/bin/bash
set -e

# help text
help()
{
   echo "XCORE firmware builder script"
   echo
   echo "Syntax: build_firmware.sh [-h] <firmware_list.txt>"
   echo
   echo "firmware_list.txt format:"
   echo "   name app_target run_data_partition_target BOARD toolchain"
   echo
   echo "options:"
   echo "h     Print this Help."
}

# flag arguments
while getopts h option
do
    case "${option}" in
        h) help; exit 0 ;;
        *) exit 2 ;;
    esac
done

# get input list file
INPUT_LIST=${!OPTIND}
if [[ ! -f "$INPUT_LIST" || ! -r "$INPUT_LIST" ]]; then
    echo "ERROR: firmware manifest is missing or unreadable: $INPUT_LIST" >&2
    exit 1
fi

examples=()
line_number=0
while IFS= read -r line || [[ -n "$line" ]]; do
    line_number=$((line_number + 1))
    read -ra fields <<< "$line"
    if [[ -z "${fields[0]}" || "${fields[0]}" == \#* ]]; then
        continue
    fi
    if (( ${#fields[@]} < 5 )); then
        echo "ERROR: $INPUT_LIST:$line_number: expected five firmware fields" >&2
        exit 1
    fi
    examples+=("$line")
done < "$INPUT_LIST"
if (( ${#examples[@]} == 0 )); then
    echo "ERROR: firmware manifest contains no build entries: $INPUT_LIST" >&2
    exit 1
fi

XCORE_VOICE_ROOT=$(git rev-parse --show-toplevel)

# shellcheck source=tools/ci/helper_functions.sh
source "$XCORE_VOICE_ROOT/tools/ci/helper_functions.sh"
export_ci_build_vars
setup_python_env "$XCORE_VOICE_ROOT"
read -ra build_tool_args <<< "$CI_BUILD_TOOL_ARGS"

DIST_DIR="$XCORE_VOICE_ROOT/dist"
mkdir -p "$DIST_DIR"

copy_artifacts() {
    local artifact
    for artifact in "$@"; do
        if [[ ! -f "$artifact" || -L "$artifact" || ! -s "$artifact" ]]; then
            echo "ERROR: expected a non-empty build artifact: $PWD/$artifact" >&2
            return 1
        fi
    done
    cp -- "$@" "$DIST_DIR/"
}

fatfs_mkimage=

# perform builds
for ((i = 0; i < ${#examples[@]}; i += 1)); do
    read -r name app_target run_data_partition_target board toolchain_file _ <<< "${examples[i]}"
    toolchain_file="$XCORE_VOICE_ROOT/$toolchain_file"
    echo '******************************************************'
    echo "* Building $name, $app_target for $board"
    echo '******************************************************'

    partition_config=()
    if [ "$run_data_partition_target" = "Yes" ]; then
        if [ -z "$fatfs_mkimage" ]; then
            native_build_dir="${XCORE_VOICE_ROOT}/build_fatfs_mkimage"
            log_errors cmake -S "${XCORE_VOICE_ROOT}/tools/fatfs_mkimage" -B "$native_build_dir" \
                -G "$CI_CMAKE_GENERATOR" -DCMAKE_TOOLCHAIN_FILE= -DCMAKE_C_COMPILER=cc
            log_errors cmake --build "$native_build_dir" --target fatfs_mkimage
            fatfs_mkimage="${native_build_dir}/bin/fatfs_mkimage"
            if [ -n "$MSYSTEM" ]; then
                fatfs_mkimage+=.exe
            fi
        fi
        partition_config+=("-DFATFS_MKIMAGE:FILEPATH=$fatfs_mkimage")
    fi

    build_dir="$XCORE_VOICE_ROOT/build_$board"
    rm -rf -- "$build_dir"
    mkdir -p "$build_dir"
    (
        cd "$build_dir"
        log_errors cmake ../ -G "$CI_CMAKE_GENERATOR" "-DCMAKE_TOOLCHAIN_FILE=$toolchain_file" \
            "-DBOARD=$board" -DENABLE_ALL_FFVA_PIPELINES=1 -DALLOW_DIRTY_VERSIONING=ON "${partition_config[@]}"
        log_errors "$CI_BUILD_TOOL" "$app_target" "${build_tool_args[@]}"
        copy_artifacts "$app_target.xe"

        if [[ "$run_data_partition_target" == Yes ]]; then
            echo "Making data partition for $app_target"
            log_errors "$CI_BUILD_TOOL" "make_data_partition_$app_target" "${build_tool_args[@]}"
            copy_artifacts "${app_target}_data_partition.bin"
        fi

        log_errors "$CI_BUILD_TOOL" "create_flash_img_$app_target" "${build_tool_args[@]}"
        copy_artifacts "$app_target.factory.bin" "$app_target.factory.md5"
        log_errors "$CI_BUILD_TOOL" "create_upgrade_img_$app_target" "${build_tool_args[@]}"
        copy_artifacts "$app_target.upgrade.bin" "$app_target.upgrade.md5"
    )
done

cp "$XCORE_VOICE_ROOT/LICENSE.md" "$XCORE_VOICE_ROOT/README.md" "$DIST_DIR/"
