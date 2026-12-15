// GPIO v2 worker for the default BeagleV Fire cape. No user-selected pins.
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <linux/gpio.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#ifndef CHIP_PATTERN
#define CHIP_PATTERN "/dev/gpiochip*"
#define MARKER "/run/fpga-gpio-test/output-armed"
#endif
#define OWNER "bvf-loopback"

struct pin {
    const char *chip, *name;
    unsigned width, offset;
    int fd, request;
};

static struct pin pins[] = {
    {"41100000.gpio", "P8_31", 16, 0, -1, -1},
    {"41200000.gpio", "P9_12", 21, 1, -1, -1},
};
static volatile sig_atomic_t interrupted;
static bool armed;
static unsigned cycles[2][2], samples;
static int expected = -1, observed = -1;
static const char *stage = "discovery";
static const char *failure;

static void stop(int sig) { interrupted = sig; }

static bool fail(const char *reason)
{
    if (!failure)
        failure = reason;
    return false;
}

static bool line_info(struct pin *p, bool held, bool output)
{
    struct gpio_v2_line_info info = {.offset = p->offset};
    if (ioctl(p->fd, GPIO_V2_GET_LINEINFO_IOCTL, &info) < 0)
        return fail("line-info");
    if (strcmp(info.name, p->name))
        return fail("line-name");
    if (!held)
        return (!(info.flags & GPIO_V2_LINE_FLAG_USED) && !info.consumer[0]) || fail("busy");
    unsigned direction = output ? GPIO_V2_LINE_FLAG_OUTPUT : GPIO_V2_LINE_FLAG_INPUT;
    unsigned mask = GPIO_V2_LINE_FLAG_INPUT | GPIO_V2_LINE_FLAG_OUTPUT | GPIO_V2_LINE_FLAG_ACTIVE_LOW;
    return ((info.flags & mask) == direction && (info.flags & GPIO_V2_LINE_FLAG_USED)
            && !strcmp(info.consumer, OWNER)) || fail("direction-or-ownership");
}

static bool discover(void)
{
    glob_t paths = {0};
    if (glob(CHIP_PATTERN, 0, NULL, &paths))
        return fail("no-chips");
    for (size_t i = 0; i < paths.gl_pathc && !failure; i++) {
        int fd = open(paths.gl_pathv[i], O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
        struct gpiochip_info chip = {0};
        if (fd < 0 || ioctl(fd, GPIO_GET_CHIPINFO_IOCTL, &chip) < 0) {
            if (fd >= 0)
                close(fd);
            fail("chip-info");
            break;
        }
        for (struct pin *p = pins; p < pins + 2; p++) {
            if (strcmp(chip.label, p->chip))
                continue;
            if (p->fd >= 0 || chip.lines != p->width)
                fail("duplicate-chip-or-width");
            else {
                p->fd = fd;
                fd = -1;
            }
            break;
        }
        if (fd >= 0)
            close(fd);
    }
    globfree(&paths);
    if (failure || pins[0].fd < 0 || pins[1].fd < 0)
        return fail("missing-chip");
    return line_info(&pins[0], false, false) && line_info(&pins[1], false, false);
}

static bool acquire(struct pin *p)
{
    struct gpio_v2_line_request req = {
        .offsets = {p->offset}, .num_lines = 1, .consumer = OWNER,
        .config.flags = GPIO_V2_LINE_FLAG_INPUT,
    };
    if (ioctl(p->fd, GPIO_V2_GET_LINE_IOCTL, &req) < 0)
        return fail("request-input");
    p->request = req.fd;
    return line_info(p, true, false);
}

static bool direction(struct pin *p, bool output)
{
    struct gpio_v2_line_config config = {.flags = GPIO_V2_LINE_FLAG_INPUT};
    if (output) {
        config.flags = GPIO_V2_LINE_FLAG_OUTPUT;
        config.num_attrs = 1;
        config.attrs[0].mask = 1;
        config.attrs[0].attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES;
        config.attrs[0].attr.values = 0;
    }
    if (ioctl(p->request, GPIO_V2_LINE_SET_CONFIG_IOCTL, &config) < 0)
        return fail("configure");
    return line_info(p, true, output);
}

static bool wait_ms(long ms)
{
    struct timespec delay = {.tv_nsec = ms * 1000000L};
    return !interrupted && nanosleep(&delay, NULL) == 0;
}

static bool level(struct pin *tx, struct pin *rx, int value, bool slow)
{
    struct gpio_v2_line_values bits = {.mask = 1, .bits = value};
    expected = value;
    observed = -1;
    if (interrupted || ioctl(tx->request, GPIO_V2_LINE_SET_VALUES_IOCTL, &bits) < 0)
        return fail("write");
    if (!wait_ms(slow ? 50 : 10))
        return fail("settling");
    for (int i = 0; i < (slow ? 5 : 1); i++) {
        struct gpio_v2_line_values input = {.mask = 1};
        if (interrupted || ioctl(rx->request, GPIO_V2_LINE_GET_VALUES_IOCTL, &input) < 0)
            return fail("read");
        samples++;
        observed = input.bits & 1;
        if (observed != expected)
            return fail("mismatch");
        if (!wait_ms(slow ? 40 : 10))
            return fail("hold");
    }
    return true;
}

static bool run_direction(int index)
{
    struct pin *tx = &pins[index], *rx = &pins[1 - index];
    stage = index ? "P9_12-to-P8_31" : "P8_31-to-P9_12";
    if (!line_info(rx, true, false) || !line_info(tx, true, false)
        || interrupted || !direction(tx, true))
        return false;
    for (int speed = 0; speed < 2; speed++) {
        for (int n = 0; n < (speed ? 100 : 10); n++) {
            if (!level(tx, rx, 0, !speed) || !level(tx, rx, 1, !speed))
                return false;
            cycles[index][speed]++;
        }
    }
    return level(tx, rx, 0, false) && direction(tx, false) && line_info(rx, true, false);
}

static bool exercise(void)
{
    stage = "arm";
    // ExecStopPost reclaims both inputs if the worker dies while driving.
    int fd = open(MARKER, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (fd < 0)
        return fail("arm");
    close(fd);
    armed = true;
    return run_direction(0) && run_direction(1);
}

static bool release_lines(bool active)
{
    bool ok = true;
    for (struct pin *p = pins; p < pins + 2; p++) {
        if (p->request >= 0 && !direction(p, false))
            ok = false;
    }
    for (struct pin *p = pins; p < pins + 2; p++) {
        if (p->request >= 0) {
            if (close(p->request) < 0 || !line_info(p, false, false))
                ok = false;
        }
        if (p->fd >= 0)
            close(p->fd);
    }
    if (active && ok && unlink(MARKER) && errno != ENOENT)
        ok = false;
    return ok;
}

int main(int argc, char **argv)
{
    bool inspect = argc >= 2 && !strcmp(argv[1], "--inspect");
    bool inputs = argc >= 2 && !strcmp(argv[1], "--inputs");
    bool cleanup = argc == 2 && !strcmp(argv[1], "--cleanup");
    bool loopback = argc >= 3 && !strcmp(argv[1], "--loopback") && !strcmp(argv[2], "--confirm-wiring");
    int end = loopback ? 3 : 2;
    bool json = argc == end + 1 && !strcmp(argv[end], "--json");
    if (!(inspect || inputs || cleanup || loopback) || (!json && argc != end))
        return 2;
#ifndef GPIO_TEST_FAKE
    // Line metadata cannot establish that the FPGA will release an output.
    // Only the host simulation may request lines, including for cleanup.
    if (!inspect) {
        fprintf(stderr, "Electrical tests suspended: GPIO direction control is unverified.\n");
        if (json)
            puts("{\"passed\":false,\"error\":\"direction-unverified\"}");
        return 1;
    }
#endif
    if (cleanup && access(MARKER, F_OK) != 0)
        return errno == ENOENT ? 0 : 1;

    struct sigaction sa = {.sa_handler = stop};
    sigemptyset(&sa.sa_mask);
    if (sigaction(SIGINT, &sa, NULL) || sigaction(SIGTERM, &sa, NULL) ||
        sigaction(SIGHUP, &sa, NULL) || sigaction(SIGALRM, &sa, NULL))
        return 2;
    alarm(25);
    bool ok = discover();
    if (ok && !inspect) {
        stage = "inputs";
        ok = acquire(&pins[0]) && acquire(&pins[1]);
        if (ok && loopback)
            ok = exercise();
    }
    bool released = release_lines(armed || (cleanup && ok));
    alarm(0);
    ok = ok && released && !interrupted;
    const char *reason = interrupted ? "interrupted" : failure ? failure : !released ? "cleanup" : "none";
    if (cleanup) {
        fprintf(stderr, "Emergency input reset %s\n", ok ? "completed" : "FAILED");
        return ok ? 0 : 1;
    }
    if (json)
        printf("{\"mode\":\"%s\",\"passed\":%s,\"stage\":\"%s\",\"error\":\"%s\","
               "\"released\":%s,\"P8_31\":{\"slow\":%u,\"repeated\":%u},"
               "\"P9_12\":{\"slow\":%u,\"repeated\":%u},\"samples\":%u,"
               "\"expected\":%d,\"observed\":%d}\n", argv[1]+2, ok ? "true" : "false",
               stage, reason, released ? "true" : "false", cycles[0][0], cycles[0][1],
               cycles[1][0], cycles[1][1], samples, expected, observed);
    else
        printf("%s %s (%s), P8_31 (41100000.gpio offset 0) %u/%u, "
               "P9_12 (41200000.gpio offset 1) %u/%u slow/repeated cycles, "
               "%u samples, released=%s\n", ok ? "PASS" : "FAIL", stage, reason,
               cycles[0][0], cycles[0][1], cycles[1][0], cycles[1][1],
               samples, released ? "yes" : "NO");
    return ok ? 0 : 1;
}
