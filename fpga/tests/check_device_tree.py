"""Replay the vendor overlays on the same processed DTB that goes into the FIT."""
import json
from pathlib import Path
import subprocess
import sys

base, overlays, baseline, linux = map(Path, sys.argv[1:])
ref = json.loads(baseline.read_text())
cape = ref["cape"]
bus = cape["bus"]


def get(tree, node, prop, fmt="s"):
    return subprocess.check_output(["fdtget", "-t", fmt, tree, node, prop], text=True).strip()


def cells(tree, node, prop):
    return [int(x) for x in get(tree, node, prop, "u").split()]


def properties(tree, node):
    return subprocess.check_output(["fdtget", "-p", tree, node], text=True).split()


def check_overlays(tree):
    for name in ref["overlays"]:
        assert get(tree, "/chosen/overlays", name) == ref["design"]["gatewareVersion"]
    for path, nodes in ref["fabric"].items():
        for name, spec in nodes.items():
            node = path + "/" + name
            assert get(tree, node, "compatible") == spec["compatible"], node
            status = get(tree, node, "status") if "status" in properties(tree, node) else "okay"
            assert status == spec.get("status", "okay"), node
            reg = bytes(int(x, 16) for x in get(tree, node, "reg", "bx").split())
            expected = b"".join(int(x, 16).to_bytes(8, "big") for pair in spec["registers"] for x in pair)
            assert reg == expected, node
    for name in cape["gpio"] | cape["pwmChannels"]:
        node = bus + "/" + name
        clock = cape["clock"]["path"]
        assert cells(tree, node, "clocks") == cells(tree, clock, "phandle")
        assert cells(tree, clock, "clock-frequency") == [cape["clock"]["frequencyHz"]]
    for name, lines in cape["gpio"].items():
        node = bus + "/" + name
        assert cells(tree, node, "ngpios") == [len(lines)]
        # A string-mode read loses the empty GPIO labels in the P9 array.
        raw = bytes(int(x, 16) for x in get(tree, node, "gpio-line-names", "bx").split())
        assert raw == ("\0".join(lines) + "\0").encode(), node
        assert get(tree, node, "compatible") == "microchip,core-gpio"
    for path, hog in ref["vioHogs"].items():
        props = properties(tree, path)
        assert "gpio-hog" in props and get(tree, path, "line-name") == hog["name"]
        assert cells(tree, path, "gpios") == [hog["line"], hog["flags"]]
        assert [s for s in ("input", "output-high", "output-low", "output_high") if s in props] == hog["states"]


gpio_driver = (linux / "drivers/gpio/gpio-mpfs.c").read_text()
gpio_parser = (linux / "drivers/gpio/gpiolib-of.c").read_text()
assert '"microchip,coregpio-rtl-v3"' in gpio_driver and '"microchip,core-gpio"' not in gpio_driver
assert '"output-high"' in gpio_parser and '"output_high"' not in gpio_parser
for name, count in [("gpio@41100000", 16), ("gpio@41200000", 20)]:
    node = bus + "/" + name
    assert get(base, node, "compatible") == "microchip,coregpio-rtl-v3"
    assert cells(base, node, "ngpios") == [count]
assert "output-high" in properties(base, "/soc/gpio@20122000/vio-enable-hog")
assert "vio_enable" not in subprocess.check_output(
    ["fdtget", "-l", base, "/soc/gpio@20122000"], text=True).split()

images = [overlays / "cape-gpios.dtbo", overlays / "pcie.dtbo"]
for order in (images, images[::-1]):
    merged = Path("combined.dtb")
    subprocess.run(["fdtoverlay", "-i", base, "-o", merged, *order], check=True)
    check_overlays(merged)
    print("PASS", *(p.name for p in order), "reproduced the cape binding and VIO_ENABLE issues")
