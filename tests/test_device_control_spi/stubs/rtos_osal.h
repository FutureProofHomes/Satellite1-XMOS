#pragma once

#include <assert.h>
#include <stddef.h>

#define xassert assert
#define RTOS_OSAL_WAIT_FOREVER (~0u)
#define RTOS_THREAD_STACK_SIZE(fn) 0

typedef enum { RTOS_OSAL_SUCCESS, RTOS_OSAL_TIMEOUT } rtos_osal_status_t;
typedef unsigned rtos_osal_tick_t;
typedef void (*rtos_osal_entry_function_t)(void *);

typedef struct {
    size_t size;
    int full;
    unsigned char item[sizeof(void *)];
} rtos_osal_queue_t;

void *rtos_osal_malloc(size_t size);
void rtos_osal_free(void *ptr);
rtos_osal_tick_t rtos_osal_tick_get(void);
rtos_osal_status_t rtos_osal_queue_create(rtos_osal_queue_t *queue, char *name, size_t count, size_t size);
rtos_osal_status_t rtos_osal_queue_send(rtos_osal_queue_t *queue, const void *item, unsigned timeout);
rtos_osal_status_t rtos_osal_queue_receive(rtos_osal_queue_t *queue, void *item, unsigned timeout);
rtos_osal_status_t rtos_osal_thread_create(void *thread, const char *name, rtos_osal_entry_function_t entry,
                                         void *arg, unsigned stack, unsigned priority);
