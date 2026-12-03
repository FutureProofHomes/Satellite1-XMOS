#pragma once

#include <stddef.h>
#include <stdint.h>

#define RTOS_SPI_SLAVE_CALLBACK_ATTR

typedef struct {
    uint8_t *rx;
    uint8_t *tx;
    size_t clocks;
} rtos_spi_slave_t;

void spi_slave_xfer_prepare(rtos_spi_slave_t *spi, void *rx, size_t rx_size, void *tx, size_t tx_size);
void spi_slave_xfer_prepare_default_buffers(rtos_spi_slave_t *spi, void *rx, size_t rx_size,
                                         void *tx, size_t tx_size);
void spi_slave_default_buf_xfer_ended_disable(rtos_spi_slave_t *spi);
int spi_slave_xfer_complete(rtos_spi_slave_t *spi, void **rx, size_t *rx_size, void **tx,
                           size_t *tx_size, unsigned timeout);
