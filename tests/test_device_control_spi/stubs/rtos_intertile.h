#pragma once

#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint8_t bytes[512];
    size_t size;
    size_t offset;
    unsigned tx_completions;
    int tx_active;
} rtos_intertile_t;

void rtos_intertile_tx(rtos_intertile_t *link, uint8_t port, void *data, size_t size);
void rtos_intertile_tx_len(rtos_intertile_t *link, uint8_t port, size_t size);
size_t rtos_intertile_tx_data(rtos_intertile_t *link, void *data, size_t size);
size_t rtos_intertile_rx(rtos_intertile_t *link, uint8_t port, void **data, unsigned timeout);
size_t rtos_intertile_rx_len(rtos_intertile_t *link, uint8_t port, unsigned timeout);
size_t rtos_intertile_rx_data(rtos_intertile_t *link, void *data, size_t size);
