#include <setjmp.h>
#include <stdlib.h>
#include <string.h>

#include "device_control.h"
#include "rtos_spi_slave.h"

void device_control_spi_start_cb(rtos_spi_slave_t *spi, device_control_t *ctx);
void device_control_spi_xfer_done_cb(rtos_spi_slave_t *spi, device_control_t *ctx);

enum { FRAME_SIZE = 256, RESOURCE = 42, READ = 0x80, WRITE = 1, EMPTY_WRITE = 2 };
static device_control_t gateway, client;
static device_control_servicer_t servicer;
static rtos_intertile_t request, reply;
static rtos_spi_slave_t spi;
static rtos_osal_entry_function_t client_entry;
static void *client_arg;
static jmp_buf client_idle;
static unsigned dispatches, reads, writes;
static int forbid_command_allocations;
static int partial_read;
static control_ret_t read_status;
static control_ret_t write_status;
static uint8_t wire[FRAME_SIZE];
static const uint8_t nop[] = {0, 0, 0};

static void assert_zero(const uint8_t *bytes, size_t size)
{
    for (size_t i = 0; i < size; ++i) {
        assert(bytes[i] == 0);
    }
}

static control_ret_t read_cb(control_resid_t resid, control_cmd_t cmd, uint8_t *data,
                             size_t size, void *arg)
{
    assert(resid == RESOURCE && cmd == READ && size > 0);
    ++reads;
    if (read_status != CONTROL_SUCCESS) {
        if (partial_read) {
            assert(size >= 2);
            data[1] = 0x5a;
        }
        return read_status;
    }
    data[0] = CONTROL_SUCCESS;
    memset(data + 1, 0x5a, size - 1);
    return CONTROL_SUCCESS;
}

static control_ret_t write_cb(control_resid_t resid, control_cmd_t cmd, const uint8_t *data,
                              size_t size, void *arg)
{
    assert(resid == RESOURCE && (cmd == WRITE || cmd == EMPTY_WRITE));
    assert(size == 0 || (size == 1 && data[0] == 0x39));
    ++writes;
    if (cmd == EMPTY_WRITE) {
        assert(size == 0);
        return CONTROL_SUCCESS;
    }
    if (size == 0) {
        return SERVICER_WRONG_COMMAND_LEN;
    }
    return write_status;
}

void *rtos_osal_malloc(size_t size)
{
    assert(!forbid_command_allocations);
    void *ptr = malloc(size);
    assert(ptr != NULL);
    memset(ptr, 0xa5, size);
    return ptr;
}

void rtos_osal_free(void *ptr) { free(ptr); }
rtos_osal_tick_t rtos_osal_tick_get(void) { return 0; }

rtos_osal_status_t rtos_osal_queue_create(rtos_osal_queue_t *queue, char *name, size_t count, size_t size)
{
    assert(count == 1 && size <= sizeof(queue->item));
    *queue = (rtos_osal_queue_t){.size = size};
    return RTOS_OSAL_SUCCESS;
}

rtos_osal_status_t rtos_osal_queue_send(rtos_osal_queue_t *queue, const void *item, unsigned timeout)
{
    assert(!queue->full);
    memcpy(queue->item, item, queue->size);
    queue->full = 1;
    if (queue == &servicer.queue) {
        assert(device_control_servicer_cmd_recv(&servicer, read_cb, write_cb, NULL, 0) == CONTROL_SUCCESS);
    }
    return RTOS_OSAL_SUCCESS;
}

rtos_osal_status_t rtos_osal_queue_receive(rtos_osal_queue_t *queue, void *item, unsigned timeout)
{
    if (!queue->full) {
        return RTOS_OSAL_TIMEOUT;
    }
    memcpy(item, queue->item, queue->size);
    queue->full = 0;
    return RTOS_OSAL_SUCCESS;
}

rtos_osal_status_t rtos_osal_thread_create(void *thread, const char *name, rtos_osal_entry_function_t entry,
                                         void *arg, unsigned stack, unsigned priority)
{
    client_entry = entry;
    client_arg = arg;
    return RTOS_OSAL_SUCCESS;
}

void rtos_intertile_tx_len(rtos_intertile_t *link, uint8_t port, size_t size)
{
    assert(!link->tx_active && link->size == 0 && size <= sizeof(link->bytes));
    link->tx_active = 1;
    link->size = size;
    link->offset = 0;
    if (link == &request) {
        ++dispatches;
    }
}

size_t rtos_intertile_tx_data(rtos_intertile_t *link, void *data, size_t size)
{
    /* The driver releases the TX mutex when the announced length is reached. */
    assert(link->tx_active && size > 0 && link->offset + size <= link->size);
    memcpy(link->bytes + link->offset, data, size);
    link->offset += size;
    if (link->offset == link->size) {
        link->tx_active = 0;
        ++link->tx_completions;
    }
    return size;
}

void rtos_intertile_tx(rtos_intertile_t *link, uint8_t port, void *data, size_t size)
{
    rtos_intertile_tx_len(link, port, size);
    rtos_intertile_tx_data(link, data, size);
}

size_t rtos_intertile_rx(rtos_intertile_t *link, uint8_t port, void **data, unsigned timeout)
{
    /* Whole-message receive is only used for startup registration. */
    assert(link == &request && reply.size > 0 && reply.offset == reply.size);
    size_t size = reply.size;
    *data = rtos_osal_malloc(size);
    memcpy(*data, reply.bytes, size);
    reply.size = 0;
    return size;
}

size_t rtos_intertile_rx_len(rtos_intertile_t *link, uint8_t port, unsigned timeout)
{
    if (link == &reply) {
        if (request.size == 0) {
            /* Stop the real client loop once it has served the available message. */
            longjmp(client_idle, 1);
        }
        assert(request.size == request.offset);
        request.offset = 0;
        return request.size;
    }
    assert(link == &request && request.size > 0 && reply.size == 0);
    if (setjmp(client_idle) == 0) {
        client_entry(client_arg);
        abort();
    }
    assert(reply.size != 0 && reply.offset == reply.size);
    reply.offset = 0;
    return reply.size;
}

size_t rtos_intertile_rx_data(rtos_intertile_t *link, void *data, size_t size)
{
    rtos_intertile_t *incoming = link == &request ? &reply : &request;
    assert(incoming->offset + size <= incoming->size);
    memcpy(data, incoming->bytes + incoming->offset, size);
    if (link == &request && read_status != CONTROL_SUCCESS && incoming->offset == sizeof(control_ret_t)) {
        /* Inspect the intertile payload before the SPI code can sanitize it. */
        const uint8_t *payload = data;
        assert(size >= 1 && payload[0] == read_status);
        assert_zero(payload + 1, size - 1);
    }
    incoming->offset += size;
    if (incoming->offset == incoming->size) {
        incoming->size = 0;
    }
    return size;
}

void spi_slave_xfer_prepare(rtos_spi_slave_t *spi, void *rx, size_t rx_size, void *tx, size_t tx_size)
{
    assert(rx_size == FRAME_SIZE && tx_size == FRAME_SIZE);
    spi->rx = rx;
    spi->tx = tx;
}

void spi_slave_xfer_prepare_default_buffers(rtos_spi_slave_t *spi, void *rx, size_t rx_size,
                                         void *tx, size_t tx_size)
{
    assert(tx_size == FRAME_SIZE && ((uint8_t *)tx)[0] == CONTROL_COMMAND_IGNORED_IN_DEVICE);
}

void spi_slave_default_buf_xfer_ended_disable(rtos_spi_slave_t *spi) {}

int spi_slave_xfer_complete(rtos_spi_slave_t *spi, void **rx, size_t *rx_size, void **tx,
                           size_t *tx_size, unsigned timeout)
{
    *rx = spi->rx;
    *tx = spi->tx;
    *rx_size = *tx_size = spi->clocks;
    return 0;
}

static void exchange(const uint8_t *input, size_t size, size_t clocks)
{
    assert(size <= clocks && clocks <= FRAME_SIZE);
    memset(spi.rx, 0, clocks);
    memcpy(spi.rx, input, size);
    memcpy(wire, spi.tx, clocks);
    spi.clocks = clocks;
    device_control_spi_xfer_done_cb(&spi, &gateway);
}

static void expect_read(const uint8_t *payload, size_t size)
{
    assert(wire[0] == CONTROL_RET_STATUS_PAYLOAD_AVAIL);
    assert(memcmp(wire + 1, payload, size) == 0);
    assert_zero(wire + 1 + size, FRAME_SIZE - 1 - size);
}

static void expect_status(control_ret_t status)
{
    assert(wire[0] == 1 && wire[1] == status && wire[2] == 1);
    assert_zero(wire + 3, FRAME_SIZE - 3);
}

static void invalid_length(void)
{
    forbid_command_allocations = 1;
    const uint8_t invalid[] = {RESOURCE, READ, 0};
    exchange(invalid, sizeof(invalid), 3);
    assert(dispatches == 0 && reads == 0);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_status(CONTROL_DATA_LENGTH_ERROR);
    assert(gateway.last_status == CONTROL_DATA_LENGTH_ERROR);

    /* A caller with less capacity than the production SPI buffer must also
     * reject a read that won't fit, without touching its output. */
    uint8_t payload[] = {0xa5};
    size_t capacity = sizeof(payload);
    assert(device_control_request(&gateway, RESOURCE, READ, 2) == CONTROL_SUCCESS);
    assert(device_control_payload_transfer_bidir(&gateway, NULL, 0, payload, &capacity)
           == CONTROL_DATA_LENGTH_ERROR);
    assert(capacity == 0 && payload[0] == 0xa5 && dispatches == 0);

    const uint8_t valid[] = {RESOURCE, READ, 1};
    exchange(valid, sizeof(valid), FRAME_SIZE);
    expect_status(CONTROL_SUCCESS);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_read((uint8_t[]){CONTROL_SUCCESS}, 1);
    assert(dispatches == 1 && reads == 1);
}

static void error_reply(void)
{
    forbid_command_allocations = 1;
    const uint8_t read[] = {RESOURCE, READ, 11};
    read_status = SERVICER_WRONG_COMMAND_LEN;
    exchange(read, sizeof(read), 3);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_read((uint8_t[11]){SERVICER_WRONG_COMMAND_LEN}, 11);
    assert(gateway.last_status == SERVICER_WRONG_COMMAND_LEN && reads == 1);

    partial_read = 1;
    exchange(read, sizeof(read), 3);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_read((uint8_t[11]){SERVICER_WRONG_COMMAND_LEN}, 11);
    assert(reads == 2);

    read_status = CONTROL_SUCCESS;
    exchange(read, sizeof(read), 3);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    assert(wire[0] == CONTROL_RET_STATUS_PAYLOAD_AVAIL && wire[1] == CONTROL_SUCCESS);
    for (size_t i = 2; i < 12; ++i) {
        assert(wire[i] == 0x5a);
    }
    assert_zero(wire + 12, FRAME_SIZE - 12);
    assert(reads == 3);
}

static void framing(void)
{
    forbid_command_allocations = 1;
    const uint8_t full_read[] = {RESOURCE, READ, FRAME_SIZE - 1};
    const uint8_t version[] = {CONTROL_SPECIAL_RESID, CONTROL_GET_VERSION, 2};
    exchange(full_read, sizeof(full_read), 3);
    exchange(version, sizeof(version), FRAME_SIZE);
    assert(wire[0] == CONTROL_RET_STATUS_PAYLOAD_AVAIL && wire[1] == CONTROL_SUCCESS);
    for (size_t i = 2; i < FRAME_SIZE; ++i) {
        assert(wire[i] == 0x5a);
    }
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_read((uint8_t[]){CONTROL_SUCCESS, CONTROL_VERSION}, 2);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_status(CONTROL_SUCCESS);
    exchange(nop, 2, 2);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_status(CONTROL_MALFORMED_PACKET);
    assert(dispatches == 1 && reads == 1);
}

static void write_request(void)
{
    const uint8_t write[] = {RESOURCE, WRITE, 1, 0x39};
    const uint8_t last[] = {CONTROL_SPECIAL_RESID, CONTROL_GET_LAST_COMMAND_STATUS, 2};
    write_status = SERVICER_QUEUE_FULL;
    exchange(write, sizeof(write), sizeof(write));
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_status(CONTROL_SUCCESS);
    exchange(last, sizeof(last), FRAME_SIZE);
    expect_status(CONTROL_SUCCESS);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_read((uint8_t[]){CONTROL_SUCCESS, SERVICER_QUEUE_FULL}, 2);
    assert(dispatches == 1 && writes == 1 && reads == 0);
}

static void zero_length_write(void)
{
    const uint8_t empty_write[] = {RESOURCE, WRITE, 0};
    const uint8_t allowed_empty[] = {RESOURCE, EMPTY_WRITE, 0};
    const uint8_t write[] = {RESOURCE, WRITE, 1, 0x39};
    const uint8_t last[] = {CONTROL_SPECIAL_RESID, CONTROL_GET_LAST_COMMAND_STATUS, 2};
    const uint8_t read[] = {RESOURCE, READ, 2};

    exchange(empty_write, sizeof(empty_write), sizeof(empty_write));
    assert(request.tx_completions == 1 && !request.tx_active && writes == 1);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_status(CONTROL_SUCCESS);
    exchange(last, sizeof(last), FRAME_SIZE);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_read((uint8_t[]){CONTROL_SUCCESS, SERVICER_WRONG_COMMAND_LEN}, 2);

    exchange(allowed_empty, sizeof(allowed_empty), sizeof(allowed_empty));
    assert(request.tx_completions == 2 && !request.tx_active && writes == 2);
    assert(gateway.last_status == CONTROL_SUCCESS);
    exchange(write, sizeof(write), sizeof(write));
    assert(request.tx_completions == 3 && !request.tx_active && writes == 3);
    assert(gateway.last_status == CONTROL_SUCCESS);
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_status(CONTROL_SUCCESS);

    exchange(read, sizeof(read), sizeof(read));
    exchange(nop, sizeof(nop), FRAME_SIZE);
    expect_read((uint8_t[]){CONTROL_SUCCESS, 0x5a}, 2);
    assert(request.tx_completions == 4 && dispatches == 4 && reads == 1);
}

static void unidirectional_read(void)
{
    enum { PAYLOAD_LENGTH = FRAME_SIZE + 1 };
    uint8_t payload[PAYLOAD_LENGTH + 1];
    size_t size = sizeof(payload);
    memset(payload, 0xa5, size);
    assert(device_control_request(&gateway, RESOURCE, READ, PAYLOAD_LENGTH) == CONTROL_SUCCESS);
    assert(device_control_payload_transfer(&gateway, payload, &size, CONTROL_HOST_TO_DEVICE)
           == CONTROL_SUCCESS);
    assert(dispatches == 0 && size == sizeof(payload));
    assert(device_control_payload_transfer(&gateway, payload, &size, CONTROL_DEVICE_TO_HOST)
           == CONTROL_SUCCESS);
    assert(dispatches == 1 && reads == 1 && size == sizeof(payload));
    assert(payload[0] == CONTROL_SUCCESS && payload[PAYLOAD_LENGTH - 1] == 0x5a);
    assert(payload[PAYLOAD_LENGTH] == 0xa5);

    read_status = SERVICER_WRONG_COMMAND_LEN;
    partial_read = 1;
    assert(device_control_payload_transfer(&gateway, payload, &size, CONTROL_DEVICE_TO_HOST)
           == CONTROL_SUCCESS);
    assert(dispatches == 2 && reads == 2 && size == sizeof(payload));
    assert(payload[0] == SERVICER_WRONG_COMMAND_LEN && payload[PAYLOAD_LENGTH] == 0xa5);
    assert_zero(payload + 1, PAYLOAD_LENGTH - 1);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    int same_tile = strcmp(argv[1], "same_tile") == 0;
    assert(device_control_init(&gateway, DEVICE_CONTROL_HOST_MODE, 1,
                               (rtos_intertile_t *[]){&request}, !same_tile) == CONTROL_SUCCESS);
    assert(device_control_init(&client, DEVICE_CONTROL_CLIENT_MODE, 0,
                               (rtos_intertile_t *[]){&reply}, 1) == CONTROL_SUCCESS);
    assert(device_control_start(&gateway, 0, 0) == CONTROL_SUCCESS);
    assert(device_control_start(&client, 0, 0) == CONTROL_SUCCESS);
    assert(device_control_servicer_register(&servicer, (device_control_t *[]){same_tile ? &gateway : &client}, 1,
                                           (control_resid_t[]){RESOURCE}, 1) == CONTROL_SUCCESS);
    device_control_spi_start_cb(&spi, &gateway);
    /* On xcore the status and the startup registration pointer are both
     * 32-bit queue items; use the status size for commands on the host. */
    gateway.gateway_queue.size = sizeof(control_ret_t);
    gateway.status_buffer[0] = 1;
    exchange(nop, sizeof(nop), 3); /* Refresh the initial frame with the ready flag. */

    if (strcmp(argv[1], "invalid_length") == 0) {
        invalid_length();
    } else if (same_tile || strcmp(argv[1], "error_reply") == 0) {
        error_reply();
        assert(dispatches == (same_tile ? 0 : reads));
    } else if (strcmp(argv[1], "framing") == 0) {
        framing();
    } else if (strcmp(argv[1], "unidirectional_read") == 0) {
        unidirectional_read();
    } else if (strcmp(argv[1], "zero_length_write") == 0) {
        zero_length_write();
    } else {
        assert(strcmp(argv[1], "write") == 0);
        write_request();
    }

    assert(request.size == 0 && reply.size == 0);
    free(gateway.status_buffer);
    free(gateway.servicer_table);
    free(gateway.resource_table);
}
