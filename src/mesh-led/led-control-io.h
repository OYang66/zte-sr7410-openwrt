#ifndef SR7410_LED_CONTROL_IO_H
#define SR7410_LED_CONTROL_IO_H
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "led-control-format.h"
#if defined(__GLIBC__) && defined(__arm__)
/* The pinned ARM32 glibc exports the version-3 stat entry point, not fstat. */
extern int __fxstat(int, int, struct stat *);
#define led_fstat(fd, info) __fxstat(3, (fd), (info))
#else
#define led_fstat(fd, info) fstat((fd), (info))
#endif
#ifndef LED_CONTROL_DIR
#define LED_CONTROL_DIR "/run/zte-mesh/led-control"
#endif

static inline int led_read_file(const char *path, char *text, size_t capacity, time_t max_age)
{
    struct stat info;
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK), status = -1;
    if (fd < 0) return -1;
    if (led_fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_uid != 0 || (info.st_mode & 022) ||
        info.st_size <= 0 || (size_t)info.st_size >= capacity) goto done;
    /* Freshness relies on wall-clock mtime; periodic writers recover after NTP step-back. */
    time_t age = time(NULL) - info.st_mtime;
    if (max_age && (age < 0 || age > max_age)) goto done;
    size_t used = 0;
    while (used < (size_t)info.st_size) {
        ssize_t n = read(fd, text + used, (size_t)info.st_size - used);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) goto done;
        used += (size_t)n;
    }
    if (memchr(text, 0, used)) goto done;
    text[used] = 0;
    status = 0;
done:
    close(fd);
    return status;
}

static inline int led_write_file(const char *path, const char *text)
{
    static unsigned long serial;
    char temporary[256];
    int fd = -1;
    for (unsigned attempt = 0; attempt < 8; attempt++) {
        unsigned long id = __sync_add_and_fetch(&serial, 1);
        int n = snprintf(temporary, sizeof(temporary), "%s.%ld.%lu.tmp", path, (long)getpid(), id);
        if (n < 0 || (size_t)n >= sizeof(temporary)) return -1;
        fd = open(temporary, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (fd >= 0) break;
        if (errno != EEXIST) return -1;
    }
    if (fd < 0) return -1;
    size_t used = 0, length = strlen(text);
    while (used < length) {
        ssize_t count = write(fd, text + used, length - used);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) { close(fd); unlink(temporary); return -1; }
        used += (size_t)count;
    }
    if (close(fd) || rename(temporary, path)) { unlink(temporary); return -1; }
    return 0;
}

static inline int led_control_ready(void)
{
    char text[16];
    return !led_read_file(LED_CONTROL_DIR "/ready", text, sizeof(text), 10) && !strcmp(text, "slave\n");
}

static inline int led_observe(struct led_observation *observation)
{
    char text[192];
    return led_read_file(LED_CONTROL_DIR "/observed", text, sizeof(text), 3) ||
           led_parse_observation(text, observation) || kill((pid_t)observation->pid, 0) ? -1 : 0;
}
#endif
