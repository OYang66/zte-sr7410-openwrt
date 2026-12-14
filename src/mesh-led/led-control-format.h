#ifndef SR7410_LED_CONTROL_FORMAT_H
#define SR7410_LED_CONTROL_FORMAT_H
#include <stdio.h>
#include <string.h>

struct led_request { char id[64]; unsigned on; };
struct led_observation {
    struct led_request request;
    char state[16];
    unsigned bits, readback;
    long pid;
};

static inline int led_id_valid(const char *id)
{
    int digit = 0;
    size_t n = strlen(id);
    if (!n || n >= 64) return 0;
    for (size_t i = 0; i < n; i++) {
        if (id[i] >= '0' && id[i] <= '9') digit = 1;
        else if (id[i] != '-') return 0;
    }
    return digit;
}

static inline int led_parse_request(const char *text, struct led_request *request)
{
    char canonical[96];
    int used = 0;
    memset(request, 0, sizeof(*request));
    if (sscanf(text, "request=%63[0-9-]\non=%u\n%n", request->id, &request->on, &used) != 2 ||
        !used || text[used] || !led_id_valid(request->id) || request->on > 1) return -1;
    snprintf(canonical, sizeof(canonical), "request=%s\non=%u\n", request->id, request->on);
    return strcmp(canonical, text) ? -1 : 0;
}

static inline int led_format_observation(char *text, size_t capacity, const struct led_observation *observation)
{
    const char *state = observation->state;
    unsigned on = observation->request.on, bits = observation->bits;
    if (!led_id_valid(observation->request.id) || on > 1 || observation->pid <= 0 ||
        bits > 3 || bits != observation->readback) return -1;
    if (!on) {
        if (strcmp(state, "off") || bits) return -1;
    } else if ((!strcmp(state, "white") && bits == 2) || (!strcmp(state, "red") && bits == 1) ||
               (!strcmp(state, "boot") && bits <= 1) ||
               (!strcmp(state, "pairing") && (bits == 0 || bits == 2))) {
    } else return -1;
    int n = snprintf(text, capacity, "request=%s\non=%u\nstate=%s\nbits=%u\nreadback=%u\npid=%ld\n",
                     observation->request.id, on, state, bits, observation->readback, observation->pid);
    return n < 0 || (size_t)n >= capacity ? -1 : 0;
}

static inline int led_parse_observation(const char *text, struct led_observation *observation)
{
    char canonical[192];
    int used = 0;
    memset(observation, 0, sizeof(*observation));
    if (sscanf(text, "request=%63[0-9-]\non=%u\nstate=%15[a-z]\nbits=%u\nreadback=%u\npid=%ld\n%n",
               observation->request.id, &observation->request.on, observation->state,
               &observation->bits, &observation->readback, &observation->pid, &used) != 6 ||
        !used || text[used] || led_format_observation(canonical, sizeof(canonical), observation)) return -1;
    return strcmp(canonical, text) ? -1 : 0;
}
#endif
