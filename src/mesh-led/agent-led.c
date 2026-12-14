#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <sys/file.h>
#include "led-control-io.h"
#define EXPORT __attribute__((visibility("default")))

/* The pinned publisher receives 52 bytes: event type at 0 and light switch at 36. */
EXPORT int TopoDevNotifyPub(const void *notification, void *callback, void *context)
{
    int (*real)(const void *, void *, void *) = dlsym(RTLD_NEXT, "TopoDevNotifyPub");
    uint32_t type;
    if (!notification) return -9;
    if (!real) return -3;
    memcpy(&type, notification, sizeof(type));
    int original = real(notification, callback, context);
    if (type != 2 || callback || context || !led_control_ready()) return original;
    unsigned on = ((const unsigned char *)notification)[36];
    if (on > 1) return -9;
    int fd = open(LED_CONTROL_DIR "/lock", O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    struct stat info;
    if (fd < 0) return -3;
    if (led_fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_uid != 0 || (info.st_mode & 022) ||
        flock(fd, LOCK_EX | LOCK_NB)) { close(fd); return -3; }
    static unsigned long serial;
    struct timespec now;
    struct led_request request = { .on = on };
    char text[96];
    int result = -3;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) goto done;
    snprintf(request.id, sizeof(request.id), "%ld-%ld-%ld-%lu", (long)getpid(), (long)now.tv_sec,
             now.tv_nsec, __sync_add_and_fetch(&serial, 1));
    snprintf(text, sizeof(text), "request=%s\non=%u\n", request.id, request.on);
    if (led_write_file(LED_CONTROL_DIR "/request", text)) goto done;
    for (unsigned i = 0; i < 100 && led_control_ready(); i++) {
        struct led_observation observation;
        if (!led_observe(&observation) && !strcmp(observation.request.id, request.id) &&
            observation.request.on == request.on) {
            /* The original reporter reads the enable byte of its 32-byte LED structure. */
            void (*report)(const void *) = dlsym(RTLD_NEXT, "LEDReportStatus2TopoDev");
            unsigned char config[32] = {0};
            config[2] = 1; config[28] = (unsigned char)on;
            if (report) { report(config); result = 0; }
            break;
        }
        struct timespec delay = { .tv_sec = 0, .tv_nsec = 100000000 };
        while (nanosleep(&delay, &delay) && errno == EINTR) {}
    }
done:
    flock(fd, LOCK_UN);
    close(fd);
    return result;
}
