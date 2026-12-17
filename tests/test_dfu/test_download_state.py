"""Run the production DFU state machine with the RTOS and flash drivers stubbed."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import SAT1_FIRMWARE_SRC

DFU = SAT1_FIRMWARE_SRC / "src/dfu_int"
HARNESS = Path(__file__).with_name("dfu_harness.c")

SCENARIOS = {
    "abort_then_other_partition": 1,
    "error_then_other_partition": 2,
    "switch_partition_mid_download": 3,
    "repeated_aborts_keep_full_space": 4,
    "completed_download_restarts": 5,
    "oversized_image_rejected": 6,
}

STUBS = {
    "debug_print.h": "#define debug_printf(...) ((void)0)\n",
    "xassert.h": "#include <assert.h>\n#define xassert(x) assert(x)\n",
    "quadflashlib.h": "",
    "platform/platform_conf.h": "",
    "task.h": '#include "FreeRTOS.h"\n',
    "semphr.h": '#include "FreeRTOS.h"\n',
    "xcore/hwtimer.h": """
#pragma once
#include <stdint.h>
#define XS1_TIMER_KHZ 100000
uint32_t get_reference_time(void);
""",
    "FreeRTOS.h": """
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef void *TaskHandle_t;
typedef void *SemaphoreHandle_t;
#define pdFALSE 0
enum { eSetBits };
void xTaskNotifyGiveIndexed(TaskHandle_t task, int index);
void xTaskNotify(TaskHandle_t task, uint32_t bits, int action);
void xTaskNotifyWait(uint32_t entry, uint32_t exit, uint32_t *value, uint32_t timeout);
uint32_t ulTaskNotifyTakeIndexed(int index, int clear, uint32_t timeout);
#define xTaskGetCurrentTaskHandle() ((TaskHandle_t)0)
#define xSemaphoreCreateBinary() ((SemaphoreHandle_t)0)
#define xSemaphoreTake(semaphore, timeout) ((void)0)
#define xSemaphoreGive(semaphore) ((void)0)
""",
    "rtos_osal.h": """
#pragma once
#include <stdlib.h>
#include "xassert.h"
#define RTOS_OSAL_WAIT_FOREVER 0xffffffffu
#define RTOS_OSAL_NO_WAIT 0
#define rtos_osal_malloc malloc
#define rtos_osal_free free
#define rtos_printf(...) ((void)0)
""",
    "fph_qspi_flash_ext.h": "#define fph_qspi_flash_read_register(...) ((void)0)\n",
    "rtos_dfu_image.h": """
#pragma once
#define UPGRADE_ADDR 0x40000u
#define DATA_ADDR 0x48000u
#define rtos_dfu_image_get_factory_addr(ctx) 0u
#define rtos_dfu_image_get_factory_size(ctx) 0u
#define rtos_dfu_image_get_upgrade_addr(ctx) UPGRADE_ADDR
#define rtos_dfu_image_get_upgrade_size(ctx) 0u
#define rtos_dfu_image_get_data_partition_addr(ctx) DATA_ADDR
""",
    "rtos_qspi_flash.h": """
#pragma once
#include "rtos_osal.h"
void fake_flash_write(unsigned addr, unsigned len);
#define rtos_qspi_flash_size_get(ctx) 0x800000u
#define rtos_qspi_flash_sector_size_get(ctx) 4096u
#define rtos_qspi_flash_lock(ctx) ((void)0)
#define rtos_qspi_flash_unlock(ctx) ((void)0)
#define rtos_qspi_flash_read(ctx, data, addr, len) ((void)0)
#define rtos_qspi_flash_erase(ctx, addr, len) ((void)0)
#define rtos_qspi_flash_write(ctx, data, addr, len) fake_flash_write(addr, len)
""",
    "platform/driver_instances.h": """
#pragma once
#define get_local_tile_id() 0
#define write_sswitch_reg_no_ack(tile, reg, value) ((void)0)
""",
}


@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("backend", ["host", "xcore"])
def test_download_state(tmp_path, scenario, backend):
    compiler = shutil.which("xcc" if backend == "xcore" else "cc")
    if not compiler:
        pytest.skip(f"The {backend} compiler is required")
    if backend == "xcore" and not shutil.which("xsim"):
        pytest.skip("The XMOS simulator is required")

    stubs = tmp_path / "stubs"
    for name, text in STUBS.items():
        path = stubs / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    binary = tmp_path / ("dfu.xe" if backend == "xcore" else "dfu")
    flags = ["-target=XCORE-AI-EXPLORER"] if backend == "xcore" else []
    subprocess.run([compiler, "-std=gnu11", "-O1", *flags, f"-DSCENARIO={SCENARIOS[scenario]}",
                    "-I", str(stubs), "-I", str(DFU), str(HARNESS),
                    str(DFU / "dfu_state_machine.c"), str(DFU / "dfu_common.c"),
                    "-o", str(binary)], check=True)
    command = ["xsim", str(binary)] if backend == "xcore" else [str(binary)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0 and "PASSED" in result.stdout, result.stdout + result.stderr
