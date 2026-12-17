/* Runs the production DFU state machine against a scripted host and a fake flash.
 * SCENARIO selects one script per build. */
#include <setjmp.h>
#include <stdio.h>

#include "dfu_state_machine.h"
#include "rtos_dfu_image.h"

#define CHECK(x) do { if (!(x)) { printf("FAILED line %d: %s\n", __LINE__, #x); return 1; } } while (0)

enum { ALT_UPGRADE = 1, ALT_DATA = 2 };
enum { SECTOR = DFU_SECTOR_SIZE, UPGRADE_SECTORS = (DATA_ADDR - UPGRADE_ADDR) / DFU_SECTOR_SIZE };

typedef enum { OP_DATA, OP_FINISH, OP_STATUS, OP_ABORT, OP_CLEAR, OP_ALT } op_t;
static struct { uint8_t op, arg; } script[4096];
static unsigned script_len, script_pos;

static unsigned writes[64];
static unsigned write_count;

static uint32_t pending, requests;
static jmp_buf script_done;

/* ------------------------------------------------------------ fake platform */

void fake_flash_write(unsigned addr, unsigned len)
{
    (void)len;
    writes[write_count++] = addr;
}

uint32_t get_reference_time(void)
{
    static uint32_t now;
    return now += 100000000;
}

void xTaskNotifyGiveIndexed(TaskHandle_t task, int index) { (void)task; (void)index; ++requests; }
void xTaskNotify(TaskHandle_t task, uint32_t bits, int action) { (void)task; (void)action; pending |= bits; }

uint32_t ulTaskNotifyTakeIndexed(int index, int clear, uint32_t timeout)
{
    (void)index; (void)clear; (void)timeout;
    return requests ? requests-- : 0;
}

/* The state machine waits here, so this is where the host sends its next request. */
void xTaskNotifyWait(uint32_t entry, uint32_t exit, uint32_t *value, uint32_t timeout)
{
    static const uint8_t data[DFU_DATA_XFER_SIZE];
    dfu_int_get_status_packet_t status;
    (void)entry; (void)exit; (void)timeout;

    if (script_pos == script_len) {
        longjmp(script_done, 1);
    }
    pending = 0;
    switch (script[script_pos].op) {
    case OP_DATA: dfu_int_download(DFU_DATA_XFER_SIZE, data); break;
    case OP_FINISH: dfu_int_download(0, data); break;
    case OP_STATUS: dfu_int_get_status(&status); break;
    case OP_ABORT: dfu_int_abort(); break;
    case OP_CLEAR: dfu_int_clear_status(); break;
    case OP_ALT: dfu_int_set_alternate(script[script_pos].arg); break;
    }
    ++script_pos;
    *value = pending;
}

/* ------------------------------------------------------------- host scripts */

static void add(op_t op, unsigned arg)
{
    script[script_len].op = op;
    script[script_len++].arg = arg;
}

/* A host polls twice: once to start the work, once to see it finished. */
static void add_request(op_t op) { add(op, 0); add(OP_STATUS, 0); add(OP_STATUS, 0); }

static void add_sectors(unsigned count)
{
    for (unsigned i = 0; i < count * DFU_NUM_FRAGMENTS; ++i) {
        add_request(OP_DATA);
    }
}

static void run(void)
{
    if (!setjmp(script_done)) {
        dfu_int_state_machine(NULL);
    }
}

int main(void)
{
#if SCENARIO == 1   /* abort, then write the other partition */
    add(OP_ALT, ALT_UPGRADE); add_sectors(2); add(OP_ABORT, 0);
    add(OP_ALT, ALT_DATA); add_sectors(1); add_request(OP_FINISH);
    run();
    CHECK(write_count == 3);
    CHECK(writes[0] == UPGRADE_ADDR && writes[1] == UPGRADE_ADDR + SECTOR);
    CHECK(writes[2] == DATA_ADDR);
#elif SCENARIO == 2 /* protocol error, then write the other partition */
    add(OP_ALT, ALT_UPGRADE); add_sectors(1); add(OP_CLEAR, 0);
    add(OP_CLEAR, 0); add(OP_ALT, ALT_DATA); add_sectors(1); add_request(OP_FINISH);
    run();
    CHECK(write_count == 2);
    CHECK(writes[1] == DATA_ADDR);
#elif SCENARIO == 3 /* change partition without aborting first */
    add(OP_ALT, ALT_DATA); add_sectors(1);
    add(OP_ALT, ALT_UPGRADE); add_sectors(1); add_request(OP_FINISH);
    run();
    CHECK(write_count == 2);
    CHECK(writes[0] == DATA_ADDR && writes[1] == UPGRADE_ADDR);
#elif SCENARIO == 4 /* interrupted attempts must not use up the space */
    for (unsigned attempt = 0; attempt < 4; ++attempt) {
        add(OP_ALT, ALT_UPGRADE); add_sectors(3); add(OP_ABORT, 0);
    }
    add_sectors(3); add_request(OP_FINISH);
    run();
    CHECK(write_count == 15);
    CHECK(writes[12] == UPGRADE_ADDR && writes[14] == UPGRADE_ADDR + 2 * SECTOR);
#elif SCENARIO == 5 /* completed downloads still restart at the beginning */
    add(OP_ALT, ALT_UPGRADE); add_sectors(2); add_request(OP_FINISH);
    add_sectors(1); add_request(OP_FINISH);
    run();
    CHECK(write_count == 3);
    CHECK(writes[1] == UPGRADE_ADDR + SECTOR && writes[2] == UPGRADE_ADDR);
#elif SCENARIO == 6 /* an image that is too big is still rejected */
    add(OP_ALT, ALT_UPGRADE); add_sectors(UPGRADE_SECTORS + 1);
    run();
    CHECK(write_count == UPGRADE_SECTORS);
    CHECK(writes[UPGRADE_SECTORS - 1] == DATA_ADDR - SECTOR);
    CHECK(dfu_int_get_state() == DFU_INT_DFU_ERROR);
    printf("PASSED\n");
    return 0;
#endif
    CHECK(dfu_int_get_state() == DFU_INT_DFU_IDLE);
    printf("PASSED\n");
    return 0;
}
