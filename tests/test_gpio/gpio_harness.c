/* Runs the production GPIO servicer command handlers against a fake GPIO driver.
 * The handlers are static, so the source file is included directly. */
#include <stdio.h>

#include "gpio_servicer.c"

#define CHECK(x) do { if (!(x)) { printf("FAILED line %d: %s\n", __LINE__, #x); return 1; } } while (0)

static struct rtos_gpio_struct gpio;
static device_control_gpio_ctx_t gpio_ctx;

int main(void)
{
    /* Same layout as the Satellite1 board config, plus a writeable output. */
    static device_control_gpio_ports_t ports[2] = {
        { .port_id = 4, .bit_mask = 240, .bit_shift = 4, .writeable = false,
          .resource_idx = RESOURCE_IN_A, .status_register = 1 },
        { .port_id = 5, .writeable = true, .resource_idx = RESOURCE_OUT_A, .status_register = 2 },
    };
    gpio_servicer_init(&gpio_ctx, &gpio, ports, 2);
    servicer_t *servicer = gpio_ctx.servicer;
    uint8_t read[2];

    /* READ_PORT on an input: returns the port value after the status byte. */
    gpio.value[4] = 0xA5;
    CHECK(gpio_servicer_read_cmd(GPIO_CONTROLLER_RESOURCE_IN_A,
                                 CONTROL_CMD_SET_READ(GPIO_CONTROLLER_SERVICER_CMD_READ_PORT),
                                 read, sizeof(read), servicer) == CONTROL_SUCCESS);
    CHECK(read[0] == CONTROL_SUCCESS && read[1] == 0xA5);

    /* WRITE_PORT on an output. */
    const uint8_t value = 0x3C;
    CHECK(gpio_servicer_write_cmd(GPIO_CONTROLLER_RESOURCE_OUT_A, GPIO_CONTROLLER_SERVICER_CMD_WRITE_PORT,
                                  &value, 1, servicer) == CONTROL_SUCCESS);
    CHECK(gpio.value[5] == 0x3C);

    /* SET_PIN sets and clears single bits without touching the others. */
    const uint8_t set_pin[2] = { 0, 1 }, clear_pin[2] = { 2, 0 };
    CHECK(gpio_servicer_write_cmd(GPIO_CONTROLLER_RESOURCE_OUT_A, GPIO_CONTROLLER_SERVICER_CMD_SET_PIN,
                                  set_pin, 2, servicer) == CONTROL_SUCCESS);
    CHECK(gpio.value[5] == 0x3D);
    CHECK(gpio_servicer_write_cmd(GPIO_CONTROLLER_RESOURCE_OUT_A, GPIO_CONTROLLER_SERVICER_CMD_SET_PIN,
                                  clear_pin, 2, servicer) == CONTROL_SUCCESS);
    CHECK(gpio.value[5] == 0x39);

    /* Inputs still reject writes: their command map has only READ_PORT. */
    CHECK(gpio_servicer_write_cmd(GPIO_CONTROLLER_RESOURCE_IN_A, GPIO_CONTROLLER_SERVICER_CMD_WRITE_PORT,
                                  &value, 1, servicer) == SERVICER_WRONG_COMMAND_ID);
    CHECK(gpio.value[4] == 0xA5);

    CHECK(bad_context_uses == 0);
    printf("PASSED\n");
    return 0;
}
