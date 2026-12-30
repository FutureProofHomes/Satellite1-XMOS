"""Run the production GPIO servicer handlers with the GPIO driver and device control stubbed.

Regression test for issue #149: the command handlers used a driver context that was never set,
so any GPIO command dereferenced NULL and hung the SPI control interface.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import PROJ_ROOT, SAT1_FIRMWARE_SRC

SRC = SAT1_FIRMWARE_SRC / "src"
SHARED_API = PROJ_ROOT / "modules/fph/rtos_device_control/api"
HARNESS = Path(__file__).with_name("gpio_harness.c")

STUBS = {
    "debug_print.h": "#define debug_printf(...) ((void)0)\n",
    "xassert.h": "#include <assert.h>\n#define xassert(x) assert(x)\n",
    "platform.h": "",
    # The firmware gets the GPIO driver types through the board headers.
    "platform/platform_conf.h": '#include "rtos_gpio.h"\n#define THIS_XCORE_TILE 0\n#define appconfDEVICE_CONTROL_SPI_PRIORITY 1\n',
    "dfu_servicer.h": """
#pragma once
#include "servicer.h"
#define DFU_CONTROLLER_SERVICER_RESID (240)
static inline control_ret_t dfu_servicer_read_cmd(control_resource_info_t *r, control_cmd_t c, uint8_t *p, size_t n)
{ (void)r; (void)c; (void)p; (void)n; return CONTROL_ERROR; }
static inline control_ret_t dfu_servicer_write_cmd(control_resource_info_t *r, control_cmd_t c, const uint8_t *p, size_t n)
{ (void)r; (void)c; (void)p; (void)n; return CONTROL_ERROR; }
""",
    "device_control.h": """
#pragma once
#include <stdbool.h>
#include "device_control_shared.h"
typedef struct { int unused; } device_control_t;
typedef struct { int unused; } device_control_servicer_t;
typedef control_ret_t (*device_control_read_cmd_cb_t)(control_resid_t, control_cmd_t, uint8_t *, size_t, void *);
typedef control_ret_t (*device_control_write_cmd_cb_t)(control_resid_t, control_cmd_t, const uint8_t *, size_t, void *);
static inline control_ret_t device_control_servicer_register(device_control_servicer_t *c, device_control_t *d[],
    size_t n, const control_resid_t r[], size_t m) { (void)c; (void)d; (void)n; (void)r; (void)m; return CONTROL_SUCCESS; }
static inline control_ret_t device_control_servicer_cmd_recv(device_control_servicer_t *c,
    device_control_read_cmd_cb_t r, device_control_write_cmd_cb_t w, void *a, unsigned t)
{ (void)c; (void)r; (void)w; (void)a; (void)t; return CONTROL_SUCCESS; }
static inline control_ret_t device_control_set_resource_status(device_control_t *c, uint8_t i, uint8_t s)
{ (void)c; (void)i; (void)s; return CONTROL_SUCCESS; }
""",
    "rtos_gpio.h": """
#pragma once
#include <stdint.h>
#include <stddef.h>
typedef int rtos_gpio_port_id_t;
typedef struct rtos_gpio_struct { uint32_t value[16]; } rtos_gpio_t;
typedef void (*rtos_gpio_isr_cb_t)(rtos_gpio_t *, void *, rtos_gpio_port_id_t, uint32_t);
#define RTOS_GPIO_ISR_CALLBACK_ATTR
/* The real driver calls through ctx, so a NULL context faults on the device. Count it instead. */
static int bad_context_uses;
static inline rtos_gpio_port_id_t rtos_gpio_port(size_t id) { return (rtos_gpio_port_id_t)id; }
static inline uint32_t rtos_gpio_port_in(rtos_gpio_t *c, rtos_gpio_port_id_t p)
{ if (c == NULL) { bad_context_uses++; return 0; } return c->value[p]; }
static inline void rtos_gpio_port_out(rtos_gpio_t *c, rtos_gpio_port_id_t p, uint32_t v)
{ if (c == NULL) { bad_context_uses++; return; } c->value[p] = v; }
static inline void rtos_gpio_port_enable(rtos_gpio_t *c, rtos_gpio_port_id_t p) { (void)c; (void)p; }
static inline void rtos_gpio_port_pull_up(rtos_gpio_t *c, rtos_gpio_port_id_t p) { (void)c; (void)p; }
static inline void rtos_gpio_isr_callback_set(rtos_gpio_t *c, rtos_gpio_port_id_t p, rtos_gpio_isr_cb_t f, void *a)
{ (void)c; (void)p; (void)f; (void)a; }
static inline void rtos_gpio_interrupt_enable(rtos_gpio_t *c, rtos_gpio_port_id_t p) { (void)c; (void)p; }
""",
    "FreeRTOS.h": """
#pragma once
#include <stdint.h>
#include <stdlib.h>
typedef void *TaskHandle_t;
typedef long BaseType_t;
typedef void (*TaskFunction_t)(void *);
#define pdFALSE 0
#define portMAX_DELAY 0xffffffffu
#define configMAX_PRIORITIES 32
#define RTOS_OSAL_WAIT_FOREVER 0xffffffffu
#define RTOS_THREAD_STACK_SIZE(f) 256
#define pvPortMalloc malloc
#define vPortFree free
enum { eSetValueWithOverwrite };
static inline void xTaskNotifyFromISR(TaskHandle_t t, uint32_t v, int a, BaseType_t *y) { (void)t; (void)v; (void)a; (void)y; }
#define portYIELD_FROM_ISR(x) ((void)(x))
static inline void xTaskNotifyWait(uint32_t a, uint32_t b, uint32_t *v, uint32_t t) { (void)a; (void)b; (void)v; (void)t; }
static inline TaskHandle_t xTaskGetCurrentTaskHandle(void) { return 0; }
static inline BaseType_t xTaskCreate(TaskFunction_t f, const char *n, uint32_t s, void *a, unsigned p, TaskHandle_t *h)
{ (void)f; (void)n; (void)s; (void)a; (void)p; (void)h; return 1; }
static inline int rtos_core_id_get(void) { return 0; }
""",
}


@pytest.mark.parametrize("backend", ["host", "xcore"])
def test_gpio_commands_use_driver_context(tmp_path, backend):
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

    binary = tmp_path / ("gpio.xe" if backend == "xcore" else "gpio")
    flags = ["-target=XCORE-AI-EXPLORER"] if backend == "xcore" else ["-Wno-attributes"]
    subprocess.run([compiler, "-std=gnu11", "-O1", *flags,
                    "-I", str(stubs), "-I", str(SRC), "-I", str(SRC / "control"), "-I", str(SRC / "gpio"),
                    "-I", str(SHARED_API), str(HARNESS), str(SRC / "control/servicer.c"),
                    "-o", str(binary)], check=True)
    command = ["xsim", str(binary)] if backend == "xcore" else [str(binary)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0 and "PASSED" in result.stdout, result.stdout + result.stderr
