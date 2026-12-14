#define _GNU_SOURCE
#undef NDEBUG
#include <assert.h>
#include <dlfcn.h>
#include <stdio.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#define LED_CONTROL_DIR "fixture"
#include "../src/mesh-led/led-control-io.h"
static unsigned reports, fallbacks, scenario;
static int original_notify(const void *notification, void *callback, void *context)
{
    assert(notification); (void)callback; (void)context; fallbacks++; return -56;
}
static void report_led(const void *config) { assert(((const unsigned char *)config)[28] <= 1); reports++; }
static void *fixture_dlsym(void *handle, const char *name)
{
    (void)handle;
    if (!strcmp(name, "TopoDevNotifyPub")) return scenario == 9 ? NULL : original_notify;
    if (!strcmp(name, "LEDReportStatus2TopoDev")) return scenario == 8 ? NULL : report_led;
    return NULL;
}
static int fixture_sleep(const struct timespec *delay, struct timespec *remaining)
{
    (void)delay; (void)remaining;
    if (scenario == 1) return 0;
    char text[192];
    struct led_request request;
    assert(!led_read_file("fixture/request", text, sizeof(text), 0));
    assert(!led_parse_request(text, &request));
    struct led_observation observation = { .request = request, .bits = request.on ? 2 : 0,
        .readback = request.on ? 2 : 0, .pid = (long)getpid() };
    strcpy(observation.state, request.on ? "white" : "off");
    if (scenario == 2) strcpy(observation.request.id, "99-99");
    if (scenario == 3) observation.pid = 2147483647;
    assert(!led_format_observation(text, sizeof(text), &observation));
    if (scenario == 4) {
        char *value = strstr(text, "readback=2");
        if (value) value[9] = '0';
    }
    assert(!led_write_file("fixture/observed", text));
    if (scenario == 5) {
        struct timespec old[2] = {{.tv_sec = time(NULL) - 30}, {.tv_sec = time(NULL) - 30}};
        assert(!utimensat(AT_FDCWD, "fixture/observed", old, 0));
    }
    if (scenario == 6) unlink("fixture/ready");
    if (scenario == 7) {
        struct timespec future[2] = {{.tv_sec = time(NULL) + 30}, {.tv_sec = time(NULL) + 30}};
        assert(!utimensat(AT_FDCWD, "fixture/observed", future, 0));
    }
    return 0;
}
#define dlsym fixture_dlsym
#define nanosleep fixture_sleep
#include "../src/mesh-led/agent-led.c"
#undef nanosleep
#undef dlsym
#define CHECK(x) do { tests++; if (!(x)) { fprintf(stderr, "FAILED line=%u\n", __LINE__); return 1; } } while (0)
int main(void)
{
    unsigned tests = 0;
    unsigned char notification[52] = {0}; notification[0] = 2;
    struct led_observation observation;
    assert(!mkdir("fixture", 0700));
    CHECK(TopoDevNotifyPub(notification, NULL, NULL) == -56 && fallbacks == 1);
    CHECK(!led_write_file("fixture/ready", "slave\n"));
    CHECK(TopoDevNotifyPub(NULL, NULL, NULL) == -9);
    notification[0] = 3;
    CHECK(TopoDevNotifyPub(notification, NULL, NULL) == -56 && reports == 0);
    notification[0] = 2;
    CHECK(TopoDevNotifyPub(notification, (void *)1, NULL) == -56 && reports == 0);
    notification[36] = 2; CHECK(TopoDevNotifyPub(notification, NULL, NULL) == -9);
    notification[36] = 0;
    CHECK(TopoDevNotifyPub(notification, NULL, NULL) == 0 && reports == 1);
    CHECK(!led_observe(&observation) && observation.request.on == 0);
    notification[36] = 1;
    CHECK(TopoDevNotifyPub(notification, NULL, NULL) == 0 && reports == 2);
    CHECK(!led_observe(&observation) && observation.request.on == 1);
    for (scenario = 1; scenario <= 8; scenario++) {
        unlink("fixture/observed");
        assert(!led_write_file("fixture/ready", "slave\n"));
        notification[36] = 1;
        CHECK(TopoDevNotifyPub(notification, NULL, NULL) == -3 && reports == 2);
    }
    scenario = 0;
    unlink("fixture/ready"); assert(!symlink("request", "fixture/ready"));
    char text[192]; CHECK(led_read_file("fixture/ready", text, sizeof(text), 0) != 0);
    unlink("fixture/ready"); assert(!led_write_file("fixture/ready", "slave\n"));
    assert(!chmod("fixture/ready", 0666)); CHECK(!led_control_ready());
    assert(!chmod("fixture/ready", 0600));
    int fd = open("fixture/nul", O_WRONLY | O_CREAT | O_EXCL, 0600);
    assert(fd >= 0 && write(fd, "a\0b", 3) == 3); close(fd);
    CHECK(led_read_file("fixture/nul", text, sizeof(text), 0) != 0);
    assert(!mkfifo("fixture/fifo", 0600));
    CHECK(led_read_file("fixture/fifo", text, sizeof(text), 0) != 0);
    struct timespec old_ready[2] = {{.tv_sec = time(NULL) - 30}, {.tv_sec = time(NULL) - 30}};
    assert(!utimensat(AT_FDCWD, "fixture/ready", old_ready, 0));
    CHECK(!led_control_ready());
    assert(!led_write_file("fixture/ready", "slave\n"));
    scenario = 9;
    CHECK(TopoDevNotifyPub(notification, NULL, NULL) == -3 && reports == 2);
    printf("LED_AGENT_FIXTURE tests=%u passed=1 gpio_access=0 network_actions=0\n", tests);
    return 0;
}
