#define _GNU_SOURCE
#undef NDEBUG
#include <assert.h>
#include <linux/gpio.h>
#include <stdarg.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>
#define LED_CONTROL_DIR "gpio-fixture"
#include "../src/mesh-led/led-control-io.h"
static unsigned scenario, ioctls, reads, published, restored, owner_requests;
static unsigned long long value;
static struct led_observation last;
static int fixture_open(const char *path, int flags, ...)
{
    (void)flags;
    if (!strcmp(path, "/proc/device-tree/model")) return 100;
    if (!strcmp(path, "/dev/gpiochip1")) return 101;
    if (!strcmp(path, "/fixture/state")) return 102;
    assert(0 && "Unexpected source runtime path"); return -1;
}
static ssize_t fixture_read(int fd, void *out, size_t capacity)
{
    const char *text = fd == 100 ? (scenario == 1 ? "Other board" : "ZTE SR7410") :
                       (scenario == 6 ? "off" : "white");
    assert(fd == 100 || fd == 102);
    size_t n = strlen(text); assert(n <= capacity); memcpy(out, text, n); return (ssize_t)n;
}
static int fixture_close(int fd) { assert(fd >= 100 && fd <= 103); return 0; }
static int fixture_ioctl(int fd, unsigned long request, ...)
{
    assert(fd == 101 || fd == 103);
    va_list args; va_start(args, request); void *arg = va_arg(args, void *); va_end(args);
    ioctls++;
    if (request == GPIO_GET_CHIPINFO_IOCTL) {
        struct gpiochip_info *info = arg; strcpy(info->label, scenario == 2 ? "wrong-bank" : "10d10040.gpio"); info->lines = 16;
    } else if (request == GPIO_V2_GET_LINEINFO_IOCTL) {
        struct gpio_v2_line_info *info = arg;
        assert(info->offset == 11 || info->offset == 1); info->flags = scenario == 3 ? GPIO_V2_LINE_FLAG_USED : 0;
    } else if (request == GPIO_V2_GET_LINE_IOCTL) {
        struct gpio_v2_line_request *owner = arg;
        assert(owner->offsets[0] == 11 && owner->offsets[1] == 1 && owner->num_lines == 2);
        owner_requests++; owner->fd = 103;
    } else if (request == GPIO_V2_LINE_GET_VALUES_IOCTL) {
        struct gpio_v2_line_values *values = arg;
        values->bits = reads++ == 0 ? 3 : (scenario == 4 ? value ^ 1 : value);
    } else if (request == GPIO_V2_LINE_SET_VALUES_IOCTL) {
        struct gpio_v2_line_values *values = arg; assert(values->mask == 3); value = values->bits;
    } else if (request == GPIO_V2_LINE_SET_CONFIG_IOCTL) {
        struct gpio_v2_line_config *config = arg;
        if (config->num_attrs == 3) { assert(config->attrs[2].attr.values == 3); restored++; }
        else assert(config->flags == (GPIO_V2_LINE_FLAG_OUTPUT | GPIO_V2_LINE_FLAG_ACTIVE_LOW));
    } else assert(0 && "Unexpected GPIO request");
    return 0;
}
static int capture_unlink(const char *path)
{
    char text[192];
    if (!strcmp(path, "gpio-fixture/observed") && !led_read_file(path, text, sizeof(text), 0)) {
        assert(!led_parse_observation(text, &last)); published++;
    }
    return unlink(path);
}
static int fixture_nanosleep(const struct timespec *delay, struct timespec *remaining);
#define open fixture_open
#define read fixture_read
#define close fixture_close
#define ioctl fixture_ioctl
#define unlink capture_unlink
#define nanosleep fixture_nanosleep
#define main gpio_source_main
#include "../src/ledgpio/ledgpio.c"
#undef main
#undef nanosleep
#undef unlink
#undef ioctl
#undef close
#undef read
#undef open
static int fixture_nanosleep(const struct timespec *delay, struct timespec *remaining)
{
    (void)delay; (void)remaining; stopped = 1; return 0;
}
#define CHECK(x) do { tests++; if (!(x)) { fprintf(stderr, "FAILED line=%u\n", __LINE__); return 1; } } while (0)
int main(void)
{
    unsigned tests = 0;
    char *argv[] = {"sr7410-ledgpio", "/fixture/state", NULL};
    assert(!mkdir("gpio-fixture", 0700));
    assert(!led_write_file("gpio-fixture/ready", "slave\n"));
    for (scenario = 0; scenario <= 6; scenario++) {
        ioctls = reads = published = restored = owner_requests = 0; stopped = 0;
        assert(!led_write_file("gpio-fixture/applied", scenario == 6 ? "request=1-2\non=0\n" : "request=1-2\non=1\n"));
        int result = gpio_source_main(2, argv);
        if (scenario == 0 || scenario == 6) {
            CHECK(result == 0 && published == 1 && restored == 1 && owner_requests == 1);
            CHECK(last.bits == (scenario == 6 ? 0 : 2) && last.bits == last.readback);
            CHECK(last.request.on == (scenario == 6 ? 0 : 1) && !strcmp(last.request.id, "1-2"));
        } else if (scenario == 1) CHECK(result == 3 && ioctls == 0 && published == 0);
        else if (scenario == 2) CHECK(result == 5 && owner_requests == 0 && published == 0);
        else if (scenario == 3) CHECK(result == 6 && owner_requests == 0 && published == 0);
        else if (scenario == 4) CHECK(result == 11 && published == 0 && restored == 1);
        else CHECK(result == 0 && published == 1 && restored == 1);
    }
    printf("LED_GPIO_FIXTURE tests=%u passed=1 real_gpio_access=0\n", tests);
    return 0;
}
