#pragma once

#include <stdbool.h>
#include "xmath/xmath.h"

typedef struct {
    const char *argument;
    bool used;
} replay_arg_t;

typedef struct {
    replay_arg_t *args;
    int count;
} replay_options_t;

typedef struct {
    const char *key;
    enum { REPLAY_BOOL, REPLAY_U8, REPLAY_INT, REPLAY_UINT, REPLAY_FLOAT, REPLAY_Q30 } type;
    void *destination;
    double min, max;
} replay_setting_t;

#define SETTING(name, type, field, lo, hi) {name, REPLAY_##type, &(field), lo, hi}
#define CONFIGURE(options, settings) replay_configure(options, settings, sizeof(settings) / sizeof((settings)[0]))

void replay_configure(replay_options_t *options, const replay_setting_t *settings, unsigned count);
bool replay_has(const replay_options_t *options, const char *key);
void replay_bad_option(const char *key, const char *reason);
