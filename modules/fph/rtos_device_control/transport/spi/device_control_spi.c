// Copyright 2022-2023 XMOS LIMITED.
// This Software is subject to the terms of the XMOS Public Licence: Version 1.
#include <platform.h>
#include <stdio.h>
#include <string.h>

#include "rtos_spi_slave.h"

#include "rtos_printf.h"
#include "device_control.h"

#define SPI_XFER_RX_SIZE (256)
#define SPI_XFER_TX_SIZE (256)
#define SPI_REQUEST_HEADER_SIZE 3
#define SPI_READ_MARKER_SIZE 1

static uint8_t spi_xfer_rx_buf[SPI_XFER_RX_SIZE];
static uint8_t spi_xfer_tx_buf[SPI_XFER_TX_SIZE];
static uint8_t spi_xfer_rx_default_buf[SPI_XFER_RX_SIZE];
static uint8_t spi_xfer_tx_default_buf[SPI_XFER_TX_SIZE];

static void spi_stage_status_response(device_control_t *device_control_ctx,
                                      control_ret_t status)
{
    spi_xfer_tx_buf[0] = 1;
    spi_xfer_tx_buf[1] = status;
    memset(&spi_xfer_tx_buf[2], 0, SPI_XFER_TX_SIZE - 2);
    if (device_control_ctx->status_buffer != NULL) {
        memcpy(&spi_xfer_tx_buf[2],
               device_control_ctx->status_buffer,
               device_control_ctx->status_buffer_len);
    }
}

RTOS_SPI_SLAVE_CALLBACK_ATTR
void device_control_spi_start_cb(rtos_spi_slave_t *ctx,
                                 device_control_t *device_control_ctx)
{
    spi_xfer_tx_default_buf[0] = CONTROL_COMMAND_IGNORED_IN_DEVICE; // Fill error code indicating packet dropped in device

    spi_slave_default_buf_xfer_ended_disable(ctx);
    spi_slave_xfer_prepare_default_buffers(ctx, spi_xfer_rx_default_buf, SPI_XFER_RX_SIZE, spi_xfer_tx_default_buf, SPI_XFER_TX_SIZE);

    control_ret_t dc_ret;

    dc_ret = device_control_resources_register(device_control_ctx,
                                               pdMS_TO_TICKS(5000));

    if (dc_ret != CONTROL_SUCCESS) {
        //rtos_printf("Device control resources failed to register for SPI on tile %d\n", THIS_XCORE_TILE);
    } else {
        //rtos_printf("Device control resources registered for SPI on tile %d\n", THIS_XCORE_TILE);
    }
    xassert(dc_ret == CONTROL_SUCCESS);

    spi_stage_status_response(device_control_ctx, CONTROL_SUCCESS);
    
    spi_slave_xfer_prepare(ctx, spi_xfer_rx_buf, SPI_XFER_RX_SIZE, spi_xfer_tx_buf, SPI_XFER_TX_SIZE);
}

RTOS_SPI_SLAVE_CALLBACK_ATTR
void device_control_spi_xfer_done_cb(rtos_spi_slave_t *ctx,
                                     device_control_t *device_control_ctx)
{
    uint8_t *rx_buf, *tx_buf;
    size_t rx_len, tx_len;
    size_t read_response_size = 0;

    if (spi_slave_xfer_complete(ctx, (void **)&rx_buf, &rx_len, (void **)&tx_buf, &tx_len, 0) != 0) {
        return;
    }

    if(rx_buf == &spi_xfer_rx_default_buf[0])
    {
        // xfer completed in default buffer. Ignore
        return;
    }

    if ((rx_len >= SPI_REQUEST_HEADER_SIZE) && (rx_buf[0] == 0) && (rx_buf[1] == 0) && (rx_buf[2] == 0)) {
        /*
         * The response currently staged in spi_xfer_tx_buf was clocked during
         * this transfer. A zero header is always a NOP, including while a read
         * payload is pending, so do not dispatch it as special resource 0.
         */
        spi_stage_status_response(device_control_ctx, CONTROL_SUCCESS);
        spi_slave_xfer_prepare(ctx, spi_xfer_rx_buf, SPI_XFER_RX_SIZE, spi_xfer_tx_buf, SPI_XFER_TX_SIZE);
        return;
    }

    control_ret_t ret;
    if (rx_len < SPI_REQUEST_HEADER_SIZE) {
        ret = CONTROL_MALFORMED_PACKET;
    } else {
        ret = device_control_request(device_control_ctx,
                                     rx_buf[0], rx_buf[1], rx_buf[2]);
        if (ret == CONTROL_SUCCESS) {
            size_t response_size = sizeof(spi_xfer_tx_buf) - SPI_READ_MARKER_SIZE;
            control_ret_t transfer_status = device_control_payload_transfer_bidir(
                    device_control_ctx,
                    &rx_buf[SPI_REQUEST_HEADER_SIZE], rx_len - SPI_REQUEST_HEADER_SIZE,
                    &spi_xfer_tx_buf[SPI_READ_MARKER_SIZE], &response_size);
            /* The SPI write frame acknowledges request acceptance. The
             * command result is available via GET_LAST_COMMAND_STATUS. */
            if (IS_CONTROL_CMD_READ(rx_buf[1])) {
                ret = transfer_status;
                read_response_size = response_size;
            }
        }
    }

    if (read_response_size == 0) {
        spi_stage_status_response(device_control_ctx, ret);
    } else {
        spi_xfer_tx_buf[0] = CONTROL_RET_STATUS_PAYLOAD_AVAIL;
        size_t frame_size = SPI_READ_MARKER_SIZE + read_response_size;
        memset(&spi_xfer_tx_buf[frame_size], 0, sizeof(spi_xfer_tx_buf) - frame_size);
    }
    spi_slave_xfer_prepare(ctx, spi_xfer_rx_buf, SPI_XFER_RX_SIZE, spi_xfer_tx_buf, SPI_XFER_TX_SIZE);
}
