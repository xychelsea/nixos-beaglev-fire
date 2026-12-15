"""Compile the pinned kernel callbacks with a host regmap instead of MMIO."""
import os
from pathlib import Path
import subprocess
import sys

source, patch = map(Path, sys.argv[1:])
driver = Path("drivers/gpio/gpio-mpfs.c")
driver.parent.mkdir(parents=True, exist_ok=True)
original = (source / driver).read_text()
driver.write_text(original)
subprocess.run(["patch", "-p1", "--fuzz=0", "-i", patch.resolve()], check=True)
code = driver.read_text()


def section(start, end, text=code):
    a = text.index(start)
    return text[a:text.index(end, a)]


# Exercise the original callbacks alongside the experiment. Fail if the patch
# silently changes any of the existing direction, read or write operations.
callbacks = section("static int mpfs_gpio_direction_input", "/*\n * Experimental")
assert callbacks in original
header = (source / "include/linux/gpio/driver.h").read_text()
Path("driver.inc").write_text(
    "\n".join(line for line in header.splitlines() if line.startswith("#define GPIO_LINE_DIRECTION_"))
    + "\n" + section("#define MPFS_GPIO_CTRL", "static const struct regmap_config")
    + section("static const struct mpfs_gpio_reg_offsets mpfs_reg_offsets", "static const struct of_device_id")
    + section("static int mpfs_gpio_direction_input", "static int mpfs_gpio_irq_set_type"))
subprocess.run([os.environ.get("CC", "cc"), "-Wall", "-Wextra", "-Werror", "-std=c11", "-I.",
                Path(__file__).with_name("replay.c"), "-o", "replay"], check=True)
subprocess.run(["./replay"], check=True)
