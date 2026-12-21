# Building a Satellite1 data partition

The default XMOS firmware build and the factory and upgrade image targets do
not require `fatfs_mkimage`. The Satellite1 factory image target reserves a
`0x100000`-byte boot partition and does not embed the optional FAT data image.

To generate that data image, first build `fatfs_mkimage` from the repository root.
It uses the pinned `modules/rtos` sources and requires CMake and a native C
compiler. No XTC setup or installation of the tool is needed for this step.
If the RTOS submodule is missing, initialize it with
`git submodule update --init modules/rtos`.

```bash
cmake -S tools/fatfs_mkimage -B build_fatfs_mkimage
cmake --build build_fatfs_mkimage --target fatfs_mkimage
```

For a single-config generator such as Unix Makefiles or Ninja, this puts the
executable in `build_fatfs_mkimage/bin/`. On Windows use the `.exe` suffix; with
a multi-config generator include the configuration subdirectory under `bin/`.

With the XTC and Python firmware build environments active, configure a separate
firmware build directory and point it at the native executable:

```bash
cmake -B build --toolchain xmos_cmake_toolchain/xs3a.cmake \
  -DFATFS_MKIMAGE:FILEPATH="$PWD/build_fatfs_mkimage/bin/fatfs_mkimage"
cmake --build build --target make_data_partition_satellite1_firmware_fixed_delay
```

This writes `satellite1_firmware_fixed_delay_data_partition.bin` in `build/` and
collects it with the `.fs` image in the matching `_data_partition/` directory.
The `flash_app_satellite1_firmware_fixed_delay` target builds the same data
image and flashes it with the firmware when an xTAG-equipped board is connected.
Replace `satellite1_firmware_fixed_delay` with the configured firmware variant
as needed. If `FATFS_MKIMAGE` is omitted, the partition targets look for
`fatfs_mkimage` on `PATH` when run.
