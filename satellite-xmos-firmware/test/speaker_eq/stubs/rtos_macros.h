#pragma once

#define RTOS_THREAD_STACK_SIZE(fn) 512
#define RTOS_MEMORY_BARRIER() __asm__ volatile("" ::: "memory")
