#include "settings.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static bool matches(const char *argument, const char *key)
{
    size_t size = strlen(key);
    return !strncmp(argument, key, size) && argument[size] == '=';
}

bool replay_has(const replay_options_t *options, const char *key)
{
    for (int i = 0; i < options->count; ++i) {
        if (matches(options->args[i].argument, key)) return true;
    }
    return false;
}

void replay_bad_option(const char *key, const char *reason)
{
    fprintf(stderr, "%s: %s\n", key, reason);
    exit(2);
}

void replay_configure(replay_options_t *options, const replay_setting_t *settings, unsigned count)
{
    for (unsigned j = 0; j < count; ++j) {
        const replay_setting_t *setting = &settings[j];
        bool seen = false;
        for (int i = 0; i < options->count; ++i) {
            replay_arg_t *arg = &options->args[i];
            if (!matches(arg->argument, setting->key)) continue;
            if (seen || arg->used) replay_bad_option(setting->key, "duplicate setting");
            seen = arg->used = true;
            const char *start = strchr(arg->argument, '=') + 1;
            char *end;
            double value = strtod(start, &end);
            if (end == start || *end || !isfinite(value) || value < setting->min ||
                value > setting->max ||
                (setting->type != REPLAY_FLOAT && setting->type != REPLAY_Q30 && value != trunc(value))) {
                fprintf(stderr, "%s: expected %s in [%g, %g]\n", setting->key,
                        setting->type == REPLAY_FLOAT || setting->type == REPLAY_Q30 ? "a number" : "an integer",
                        setting->min, setting->max);
                exit(2);
            }
            switch (setting->type) {
            case REPLAY_BOOL: *(bool *)setting->destination = value != 0; break;
            case REPLAY_U8: *(uint8_t *)setting->destination = (uint8_t)value; break;
            case REPLAY_INT: *(int *)setting->destination = (int)value; break;
            case REPLAY_UINT: *(unsigned *)setting->destination = (unsigned)value; break;
            case REPLAY_FLOAT: *(float_s32_t *)setting->destination = f64_to_float_s32(value); break;
            case REPLAY_Q30: *(int32_t *)setting->destination = (int32_t)llround(value * (1LL << 30)); break;
            }
        }
    }
}
