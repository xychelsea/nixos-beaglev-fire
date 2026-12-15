"""Derive a design-only experiment from the pinned BeagleV Fire gateware."""
import json
from pathlib import Path
import shutil
import sys

vendor, dest, baseline = map(Path, sys.argv[1:])
design = json.loads(baseline.read_text())["design"]
identity = "BVF_GPIO_LAB_V1_" + design["revision"][:7].upper()
shutil.copytree(vendor, dest)
cape = dest / "script_support/components/CAPE/DEFAULT"


def replace(path, old, new, count=1):
    # Preserve vendor line endings. Refuse to patch unexpected IP revisions.
    data = path.read_bytes()
    if data.count(old.encode()) != count:
        raise ValueError(f"{path}: unexpected count for {old!r}")
    path.chmod(0o644)
    path.write_bytes(data.replace(old.encode(), new.encode()))


for name, bit in (("CoreGPIO_LCD", 0), ("CoreGPIO_P9", 1)):
    tcl = cape / (name + ".tcl")
    text = tcl.read_text()
    for value in ("CoreGPIO:3.2.102", '"APB_WIDTH:32"', '"OE_TYPE:0"', f'"IO_TYPE_{bit}:2"'):
        if value not in text:
            raise ValueError(f"Missing {value} in {tcl}")
    replace(tcl, f'"FIXED_CONFIG_{bit}:true"', f'"FIXED_CONFIG_{bit}:false"')

# The project must stop before synthesis or programming-file generation.
build = dest / "BUILD_BVF_GATEWARE.tcl"
replace(build, 'set project_name "BVF_GATEWARE_025T"',
        f'set project_name "{identity}"\nset ONLY_CREATE_DESIGN 1')
overlay = cape / "device-tree-overlay/cape-gpios.dtso"
replace(overlay, "GATEWARE_GIT_VERSION", identity)
replace(overlay, '"microchip,core-gpio"', '"beagle,bvf-coregpio-lab-v1"', 2)
for width, reserved in [(16, "1 15"), (21, "0 1 2 19")]:
    replace(overlay, f"ngpios=<{width}>;",
            f"ngpios=<{width}>;\n\t\t\tgpio-reserved-ranges = <{reserved}>;")
# Keep the base tree's existing voltage hog, as in the compatibility trial.
text = overlay.read_text()
start = text.index("\tvio_enable {")
end = text.index("};", start) + 2
if 'line-name = "VIO_ENABLE";' not in text[start:end]:
    raise ValueError("Unexpected voltage hog")
overlay.write_text(text[:start] + text[end:])
dest.chmod(0o755)
(dest / "experiment.json").write_text(json.dumps({
    "project": identity, "vendorRevision": design["revision"],
    "libero": design["liberoReference"], "coreGPIO": "3.2.102",
    "purpose": "Simulation only. No programming files or hardware acceptance.",
}, indent=2) + "\n")
