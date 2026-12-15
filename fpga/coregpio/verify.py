"""Check the vendor-to-lab delta and map both APB ports to physical pads."""
import json
from pathlib import Path
import re
import subprocess
import sys

stock, lab = map(Path, sys.argv[1:])
cape = Path("script_support/components/CAPE/DEFAULT")
manifest = json.loads((lab / "experiment.json").read_text())
identity = manifest["project"]
assert identity == "BVF_GPIO_LAB_V1_FD28A2C"
build = (lab / "BUILD_BVF_GATEWARE.tcl").read_text()
assert f'set project_name "{identity}"\nset ONLY_CREATE_DESIGN 1' in build
assert 'if !{[info exists ONLY_CREATE_DESIGN]}' in build
overlay = cape / "device-tree-overlay/cape-gpios.dtso"


def files(root):
    return {p.relative_to(root) for p in root.rglob("*") if p.is_file()}


assert files(lab) == files(stock) | {Path("experiment.json")}
changed = {p for p in files(stock) if (lab / p).read_bytes() != (stock / p).read_bytes()}
assert changed == {Path("BUILD_BVF_GATEWARE.tcl"), overlay,
                   cape / "CoreGPIO_LCD.tcl", cape / "CoreGPIO_P9.tcl"}, changed

subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", "lab.dtbo", lab / overlay], check=True)


def prop(node, name, fmt="s"):
    return subprocess.check_output(["fdtget", "-t", fmt, "lab.dtbo", node, name], text=True).strip()


assert prop("/fragment@0/__overlay__/overlays", "DEFAULT-CAPE-GATEWARE") == identity
top = (lab / cape / "CAPE.tcl").read_text()
constraints = (lab / cape / "constraints/cape.pdc").read_text()
for slot, component, wrapper, instance, header, ball, width, reserved in [
    (1, "CoreGPIO_LCD", "P8_GPIO_LCD", "P8_GPIO_UPPER", "P8_PIN31", "D13", 16, "1 15"),
    (2, "CoreGPIO_P9", "P9_GPIO", "P9_GPIO", "P9_PIN12", "C5", 21, "0 1 2 19"),
]:
    bit = slot - 1
    path = cape / (component + ".tcl")
    original = (stock / path).read_text()
    key = f'"FIXED_CONFIG_{bit}:true"'
    assert original.count(key) == 1
    assert (lab / path).read_text() == original.replace(key, key.replace("true", "false"))
    assert f'"IO_NUM:{width}"' in original and f'"IO_VAL_{bit}:0"' in original
    assert f'APBmslave{slot}" "{instance}_0:APB_bif"' in top
    assert f'{instance}_0:GPIO_{bit}_PAD" "{header}"' in top
    io = constraints.split(f"-port_name {header}", 1)[1].split("set_io", 1)[0]
    assert re.search(rf"-pin_name {ball}\s", io) and "-DIRECTION INOUT" in io
    wrapper = (lab / cape / (wrapper + ".tcl")).read_text()
    for signal, port in (("IN", "Y"), ("OUT", "D"), ("OE", "E")):
        assert f'GPIO_{signal}[{bit}:{bit}]" "GPIO_{bit}_BIBUF:{port}"' in wrapper
    node = f"/fragment@1/__overlay__/fabric-bus@40000000/gpio@41{slot}00000"
    assert prop(node, "compatible") == "beagle,bvf-coregpio-lab-v1"
    assert prop(node, "gpio-reserved-ranges", "u") == reserved
    assert prop(node, "ngpios", "u") == str(width)
print("PASS two programmable lines, isolated project and overlay, unchanged peripheral sources")
