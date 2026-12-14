#include <stdio.h>
#include <string.h>
#include "../src/mesh-led/led-control-format.h"
#define CHECK(x) do { tests++; if (!(x)) { fprintf(stderr, "FAILED line=%u\n", __LINE__); return 1; } } while (0)
int main(void)
{
    unsigned tests = 0;
    struct led_request request;
    struct led_observation observation;
    const char *invalid[] = {
        "", "request=\non=0\n", "request=---\non=0\n", "request=1/2\non=0\n",
        "request=1\non=2\n", "request=1\non=-1\n", "request=1\non=01\n",
        "request=1\non=0", "request=1\non=0\nextra=1\n", "on=0\nrequest=1\n",
        "request=1\non=0\nrequest=2\n", "request=1\non=0\n\n"
    };
    CHECK(!led_parse_request("request=1-2-3\non=0\n", &request));
    CHECK(!strcmp(request.id, "1-2-3") && request.on == 0);
    CHECK(!led_parse_request("request=0\non=1\n", &request));
    for (unsigned i = 0; i < sizeof(invalid) / sizeof(invalid[0]); i++) CHECK(led_parse_request(invalid[i], &request));
    char oversized[160];
    memset(oversized, '1', sizeof(oversized)); oversized[70] = 0;
    char text[192]; snprintf(text, sizeof(text), "request=%s\non=0\n", oversized);
    CHECK(led_parse_request(text, &request));
    CHECK(!led_parse_observation("request=1-2\non=0\nstate=off\nbits=0\nreadback=0\npid=12\n", &observation));
    CHECK(!led_parse_observation("request=1-2\non=1\nstate=white\nbits=2\nreadback=2\npid=12\n", &observation));
    CHECK(!led_parse_observation("request=1-2\non=1\nstate=boot\nbits=0\nreadback=0\npid=12\n", &observation));
    const char *bad_observation[] = {
        "request=1\non=0\nstate=white\nbits=2\nreadback=2\npid=12\n",
        "request=1\non=1\nstate=off\nbits=0\nreadback=0\npid=12\n",
        "request=1\non=1\nstate=white\nbits=1\nreadback=1\npid=12\n",
        "request=1\non=1\nstate=white\nbits=2\nreadback=0\npid=12\n",
        "request=1\non=1\nstate=white\nbits=2\nreadback=2\npid=0\n",
        "request=1\non=1\nstate=unknown\nbits=2\nreadback=2\npid=12\n",
        "request=1\non=1\nstate=white\nbits=2\nreadback=2\npid=12\nextra=1\n"
    };
    for (unsigned i = 0; i < sizeof(bad_observation) / sizeof(bad_observation[0]); i++) CHECK(led_parse_observation(bad_observation[i], &observation));
    printf("LED_CONTROL_CODEC tests=%u passed=1 gpio_access=0\n", tests);
    return 0;
}
