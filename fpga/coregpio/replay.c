// Simulate the register interface only. No device files or board are involved.
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

typedef uint8_t u8;
#define BIT(n) (1U << (n))
#define GENMASK(h, l) ((BIT((h)+1) - 1) & ~(BIT(l) - 1))
#define dev_err_ratelimited(...) (++warnings)

static unsigned warnings;
struct gpio_chip { int unused; };
struct regmap {
    unsigned config, input, output, last_read;
    bool fixed, ignore_output, reject_enable;
    int read_error, write_error;
    unsigned enables, first_value;
};
static struct regmap sim;
static struct mpfs_gpio_chip *gpiochip_get_data(struct gpio_chip *);
static int regmap_read(struct regmap *, unsigned, unsigned *);
static int regmap_update_bits(struct regmap *, unsigned, unsigned, unsigned);
static int regmap_test_bits(struct regmap *, unsigned, unsigned);
#include "driver.inc"

static struct mpfs_gpio_chip chip = { .regs = &sim };
static struct mpfs_gpio_chip *gpiochip_get_data(struct gpio_chip *gc)
{
    assert(gc == &chip.gc);
    return &chip;
}

static int regmap_read(struct regmap *r, unsigned reg, unsigned *value)
{
    r->last_read = reg;
    if (r->read_error)
        return r->read_error;
    if (reg == 4 * chip.bvf_line)
        *value = r->config;
    else if (reg == chip.offsets->inp)
        *value = r->input;
    else {
        assert(reg == chip.offsets->outp);
        *value = r->output;
    }
    return 0;
}

static int regmap_test_bits(struct regmap *r, unsigned reg, unsigned mask)
{
    unsigned value;
    int err = regmap_read(r, reg, &value);
    return err ? err : !!(value & mask);
}

static int regmap_update_bits(struct regmap *r, unsigned reg, unsigned mask, unsigned value)
{
    if (r->write_error)
        return r->write_error;
    if (reg == chip.offsets->outp) {
        assert(mask == BIT(chip.bvf_line));
        if (!r->ignore_output)
            r->output = (r->output & ~mask) | (value & mask);
    } else {
        assert(reg == 4 * chip.bvf_line && mask == 7);
        if (r->fixed || (r->reject_enable && (value & 4)))
            return 0;
        if (!(r->config & 4) && (value & 4)) {
            r->enables++;
            r->first_value = !!(r->output & BIT(chip.bvf_line));
        }
        r->config = (r->config & ~mask) | (value & mask);
    }
    return 0;
}

static void check_pin(unsigned line)
{
    struct gpio_chip *gc = &chip.gc;
    unsigned mask = BIT(line);
    chip.bvf_line = line;
    chip.offsets = &coregpio_reg_offsets;
    assert(!bvf_gpio_request(gc, line) && bvf_gpio_request(gc, line ^ 1) == -ENODEV);
    for (int level = 0; level <= 1; level++) {
        // Opposite latch and input make a wrong register selection visible.
        sim = (struct regmap){ .fixed = true, .input = level ? mask : 0,
                               .output = level ? 0 : mask };
        assert(mpfs_gpio_direction_input(gc, line) == 0);
        assert(mpfs_gpio_get(gc, line) == !level && sim.last_read == 0xa0);
        assert(bvf_gpio_input(gc, line) == -EIO);
        assert(bvf_gpio_get(gc, line) == -EIO);
        assert(bvf_gpio_output(gc, line, level) == -EIO && !sim.enables);

        sim.fixed = false;
        sim.config = 0x80;
        sim.output |= BIT(7);
        assert(!bvf_gpio_input(gc, line) && sim.config == 0x82);
        assert(bvf_gpio_get(gc, line) == level && sim.last_read == 0x90);
        assert(!bvf_gpio_output(gc, line, level));
        assert(sim.enables == 1 && sim.first_value == (unsigned)level);
        assert(sim.config == 0x85 && (sim.output & BIT(7)));
        assert(bvf_gpio_get(gc, line) == level && sim.last_read == 0xa0);
        bvf_gpio_set(gc, line, !level);
        assert(bvf_gpio_get(gc, line) == !level);
        bvf_gpio_release(gc, line);
        assert(sim.config == 0x82);
    }

    sim = (struct regmap){ .ignore_output = true };
    assert(bvf_gpio_output(gc, line, 1) == -EIO && !sim.enables && sim.config == 2);
    sim = (struct regmap){ .reject_enable = true };
    assert(bvf_gpio_output(gc, line, 1) == -EIO && !sim.enables && sim.config == 2);
    sim = (struct regmap){ .read_error = -ETIMEDOUT };
    assert(bvf_gpio_input(gc, line) == -ETIMEDOUT);
    assert(bvf_gpio_get(gc, line) == -ETIMEDOUT);
    sim = (struct regmap){ .write_error = -EACCES };
    assert(bvf_gpio_output(gc, line, 1) == -EACCES && !sim.enables);
    sim = (struct regmap){ .config = 5, .ignore_output = true };
    warnings = 0;
    bvf_gpio_set(gc, line, 1);
    assert(warnings == 1 && sim.config == 2);
    sim = (struct regmap){ .config = 5, .fixed = true };
    assert(bvf_gpio_input(gc, line) == -EIO);
    bvf_gpio_release(gc, line);
    assert(warnings == 2 && sim.config == 5);

    // Non-lab fabric GPIOs and MSS GPIOs retain their existing offsets.
    for (int mss = 0; mss < 2; mss++) {
        chip.offsets = mss ? &mpfs_reg_offsets : &coregpio_reg_offsets;
        sim = (struct regmap){ .input = mask };
        assert(!mpfs_gpio_direction_input(gc, line));
        assert(mpfs_gpio_get(gc, line) == 1 && sim.last_read == (mss ? 0x84 : 0x90));
        assert(!mpfs_gpio_direction_output(gc, line, 1));
        mpfs_gpio_set(gc, line, 0);
        assert(mpfs_gpio_get(gc, line) == 0 && sim.last_read == (mss ? 0x88 : 0xa0));
    }
}

int main(void)
{
    check_pin(0);
    check_pin(1);
    puts("PASS P8.31 and P9.12: reproduced latch reads, checked direction, data and failure paths");
}
