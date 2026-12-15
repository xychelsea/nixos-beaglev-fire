"""Replay the vendor overlays on the same processed DTB that goes into the FIT."""
import json
from pathlib import Path
import subprocess
import sys

base, overlays, baseline, linux, script, bootspec, harness, fit_tools, candidate = map(Path, sys.argv[1:])
sys.path.insert(0, str(fit_tools))
from manifest import properties as read_properties

assert json.loads(bootspec.read_text())["org.nixos.beaglev-fire.boot.v1"]["gpioCompatibility"] is True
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

def run_script(tree, failure=""):
    result = subprocess.run(["bash", harness, script, failure, tree], capture_output=True, text=True)
    if failure:
        assert result.returncode == 1 and "BOOTM go" not in result.stdout, result.stdout
        if failure == "metadata":
            assert "GPIO check failed" in result.stdout
        return
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.rindex("RUN nixos_overlay_cmd") < result.stdout.index("FDT rm ")
    assert result.stdout.index("Applied BeagleV Fire GPIO") < result.stdout.index("BOOTM go")


def contents(tree):
    return {key: value for key, (_, value) in read_properties(tree.read_bytes()).items()}


def check_trial(tree):
    p9 = bus + "/gpio@41200000"
    for mutation in [
        ["-t", "s", "/chosen/overlays", "DEFAULT-CAPE-GATEWARE", "different"],
        ["-d", p9, "clocks"],
        ["-t", "i", p9, "reg", "0", "1", "0", "4096"],
        ["-t", "s", p9, "gpio-line-names", "changed"],
        ["-t", "i", "/soc/gpio@20122000/vio-enable-hog", "gpios", "30", "0"],
    ]:
        bad = Path("mismatch.dtb")
        bad.write_bytes(tree.read_bytes())
        options = 1 if mutation[0] == "-d" else 2
        subprocess.run(["fdtput", *mutation[:options], bad, *mutation[options:]], check=True)
        before = bad.read_bytes()
        run_script(bad, "metadata")
        assert before == bad.read_bytes()
    bad.write_bytes(tree.read_bytes())
    run_script(bad, "write")

    expected = {k: v for k, v in contents(tree).items() if k[0] != "/soc/gpio@20122000/vio_enable"}
    for name in cape["gpio"]:
        expected[bus + "/" + name, "compatible"] = b"microchip,coregpio-rtl-v3\0"
    run_script(tree)
    reserved = cells(tree, p9, "gpio-reserved-ranges")
    assert len(reserved) % 2 == 0
    gaps = [i for start, count in zip(reserved[::2], reserved[1::2]) for i in range(start, start + count)]
    assert gaps == [i for i, label in enumerate(cape["gpio"]["gpio@41200000"]) if not label]
    actual = contents(tree)
    del actual[p9, "gpio-reserved-ranges"]
    assert actual == expected, "unexpected device-tree changes"


def check_candidate(order, stock):
    tree = Path("lab.dtb")
    files = [lab_overlay if item.name == "cape-gpios.dtbo" else item for item in order]
    subprocess.run(["fdtoverlay", "-i", base, "-o", tree, *files], check=True)
    expected = {k: v for k, v in contents(stock).items() if k[0] != "/soc/gpio@20122000/vio_enable"}
    identity = json.loads((candidate / "experiment.json").read_text())["project"]
    expected["/chosen/overlays", "DEFAULT-CAPE-GATEWARE"] = identity.encode() + b"\0"
    for address, ranges in [("41100000", [1, 15]), ("41200000", [0, 1, 2, 19])]:
        path = bus + "/gpio@" + address
        expected[path, "compatible"] = b"beagle,bvf-coregpio-lab-v1\0"
        expected[path, "gpio-reserved-ranges"] = b"".join(n.to_bytes(4, "big") for n in ranges)
    assert contents(tree) == expected, "unexpected lab device-tree changes"
    # The stock compatibility hook must reject the lab identity before any edit.
    before = tree.read_bytes()
    run_script(tree, "metadata")
    assert tree.read_bytes() == before
    print("PASS lab overlay isolated from the stock GPIO fixup")


lab_overlay = Path("lab.dtbo")
lab_source = candidate / "script_support/components/CAPE/DEFAULT/device-tree-overlay/cape-gpios.dtso"
subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", lab_overlay, lab_source], check=True)
images = [overlays / "cape-gpios.dtbo", overlays / "pcie.dtbo"]
for order in (images, images[::-1]):
    merged = Path("combined.dtb")
    subprocess.run(["fdtoverlay", "-i", base, "-o", merged, *order], check=True)
    check_overlays(merged)
    check_candidate(order, merged)
    check_trial(merged)
    print("PASS guarded GPIO correction and mismatch rejection")
    print("PASS", *(p.name for p in order), "reproduced the cape binding and VIO_ENABLE issues")
