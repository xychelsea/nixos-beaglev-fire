// Link-time replacement for the two Linux interfaces used by the worker.
// Test chips are empty regular files created in a private working directory.
#include <assert.h>
#include <linux/gpio.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

static int chips[2], requests[2], count, level, reads;
static bool driving[2];

static bool scenario(const char *name)
{
    return !strcmp(getenv("SCENARIO"), name);
}

int __wrap_nanosleep(const struct timespec *delay, struct timespec *remaining)
{
    (void)remaining;
    assert(delay->tv_sec == 0);
    assert(delay->tv_nsec == 50000000 || delay->tv_nsec == 40000000 || delay->tv_nsec == 10000000);
    if (scenario("timeout"))
        raise(SIGALRM);
    return 0;
}

int __wrap_ioctl(int fd, unsigned long op, ...)
{
    va_list args;
    va_start(args, op);
    void *arg = va_arg(args, void *);
    va_end(args);
    if (op == GPIO_GET_CHIPINFO_IOCTL) {
        struct gpiochip_info *chip = arg;
        // Reverse enumeration order. Include an unrelated chip.
        int i = count++;
        if (i == 2) {
            strcpy(chip->label, scenario("duplicate") ? "41100000.gpio" : "unrelated");
            return 0;
        }
        i = 1 - i;
        chips[i] = fd;
        strcpy(chip->label, i ? "41200000.gpio" : "41100000.gpio");
        chip->lines = i ? 21 : 16;
        if (scenario("width"))
            chip->lines--;
        return 0;
    }
    int i = fd == chips[1] || fd == requests[1];
    if (op == GPIO_V2_GET_LINEINFO_IOCTL) {
        struct gpio_v2_line_info *info = arg;
        assert(fd == chips[i] && info->offset == (unsigned)i);
        strcpy(info->name, i ? "P9_12" : "P8_31");
        if (scenario("mapping"))
            strcpy(info->name, "P9_15");
        if (requests[i] || scenario("busy")) {
            strcpy(info->consumer, scenario("busy") ? "another" : "bvf-loopback");
            info->flags |= GPIO_V2_LINE_FLAG_USED;
        }
        info->flags |= driving[i] ? GPIO_V2_LINE_FLAG_OUTPUT : GPIO_V2_LINE_FLAG_INPUT;
        return 0;
    }
    if (op == GPIO_V2_GET_LINE_IOCTL) {
        struct gpio_v2_line_request *req = arg;
        assert(fd == chips[i] && req->num_lines == 1 && req->offsets[0] == (unsigned)i);
        assert(!requests[i] && req->config.flags == GPIO_V2_LINE_FLAG_INPUT);
        if (i && scenario("race"))
            return -1;
        req->fd = requests[i] = dup(fd);
        fprintf(stderr, "claim %d\n", i);
        return 0;
    }
    assert(fd == requests[i]);
    if (op == GPIO_V2_LINE_SET_CONFIG_IOCTL) {
        struct gpio_v2_line_config *config = arg;
        if (config->flags == GPIO_V2_LINE_FLAG_OUTPUT) {
            assert(!driving[1-i] && requests[1-i]);
            assert(config->num_attrs == 1 && config->attrs[0].mask == 1);
            assert(config->attrs[0].attr.id == GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES);
            assert(config->attrs[0].attr.values == 0);
            assert(access("armed", F_OK) == 0);
            fprintf(stderr, "drive %d\n", i);
            driving[i] = true;
            if (scenario("crash"))
                _exit(99);
        } else {
            assert(config->flags == GPIO_V2_LINE_FLAG_INPUT);
            if (scenario("cleanup") && driving[i])
                return -1;
            driving[i] = false;
            fprintf(stderr, "input %d\n", i);
        }
        return 0;
    }
    struct gpio_v2_line_values *bits = arg;
    assert(bits->mask == 1);
    if (op == GPIO_V2_LINE_SET_VALUES_IOCTL) {
        assert(driving[i] && !driving[1-i]);
        if (scenario("write"))
            return -1;
        level = bits->bits;
        if (scenario("signal"))
            raise(SIGTERM);
    } else {
        assert(op == GPIO_V2_LINE_GET_VALUES_IOCTL && !driving[i] && driving[1-i]);
        bits->bits = level ^ (scenario("mismatch") && reads == 5);
        reads++;
    }
    return 0;
}

int __real_close(int fd);
int __wrap_close(int fd)
{
    for (int i = 0; i < 2; i++) {
        if (fd == requests[i]) {
            assert(!driving[i] || scenario("cleanup"));
            requests[i] = 0;
            fprintf(stderr, "release %d\n", i);
        }
    }
    return __real_close(fd);
}
