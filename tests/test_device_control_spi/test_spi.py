"""Host tests for the production SPI callbacks and device-control core."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


HERE = Path(__file__).resolve().parent
DEVICE_CONTROL = HERE.parents[1] / "modules/fph/rtos_device_control"


@pytest.fixture(scope="module")
def spi_test_binary(tmp_path_factory):
    compiler = shutil.which(os.environ.get("CC", "cc"))
    if not compiler:
        pytest.skip("A host C compiler is required")
    binary = tmp_path_factory.mktemp("device-control-spi") / "spi_test"
    subprocess.run(
        [
            compiler, "-std=gnu11", "-Wall", "-Wextra", "-Werror",
            "-Wno-attributes", "-Wno-unused-parameter", "-Wno-sign-compare",
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
            "-I", HERE / "stubs", "-I", DEVICE_CONTROL / "api",
            HERE / "spi_test.c", DEVICE_CONTROL / "src/device_control.c",
            DEVICE_CONTROL / "src/resource_table.c",
            DEVICE_CONTROL / "transport/spi/device_control_spi.c",
            "-o", binary,
        ],
        check=True,
    )
    return binary


@pytest.mark.parametrize(
    "scenario",
    ["invalid_length", "error_reply", "framing", "write", "zero_length_write", "unidirectional_read", "same_tile"],
)
def test_spi(spi_test_binary, scenario):
    subprocess.run([spi_test_binary, scenario], check=True, timeout=10)
