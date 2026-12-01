"""Validate the real generated bundle using a small non-bootable fixture."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

bundle, harness = map(Path, sys.argv[1:])
manifest = json.loads((bundle / "manifest.json").read_text())
assert manifest["components"]["kernel"]["memoryBytes"] == 4096
assert manifest["components"]["kernel"]["uncompressedBytes"] == 64
for name, info in manifest["files"].items():
    data = (bundle / name).read_bytes()
    assert len(data) == info["bytes"]
    assert hashlib.sha256(data).hexdigest() == info["sha256"]
fit = (bundle / "beaglev_fire-nixos.itb").read_bytes()
for info in manifest["components"].values():
    data = fit[info["fitOffset"]:info["fitOffset"] + info["bytes"]]
    assert hashlib.sha256(data).hexdigest() == info["sha256"]

script = bundle / "nixos_boot.cmd"
result = subprocess.run(["bash", str(harness), str(script), "none"], capture_output=True, text=True)
assert result.returncode == 0, result.stdout + result.stderr
assert result.stdout.count("RUN nixos_overlay_cmd:") == 2, result.stdout
assert "fdt apply $dtbo_image0" in result.stdout, result.stdout
assert "fdt apply $dtbo_image1" in result.stdout, result.stdout
assert "FDT set" not in result.stdout, result.stdout
assert f"ARGS {manifest['bootargs']}\n" in result.stdout, result.stdout
assert manifest["bootargs"].split().count(f"init={manifest['system']}/init") == 1
assert "init=/old/init" not in result.stdout
assert "root=/dev/mmcblk0p3" not in result.stdout
legacy = subprocess.run(["bash", str(harness), str(script), "legacy"], capture_output=True, text=True)
assert legacy.returncode == 0, legacy.stdout + legacy.stderr
assert "FDT set /soc/ethernet@20110000 mac-address" in legacy.stdout
for failure in ("missing-address", "missing-mac", "missing-overlays", "load", "start", "loados", "ramdisk", "prep", "fdt", "overlays"):
    result = subprocess.run(["bash", str(harness), str(script), failure], capture_output=True, text=True)
    assert result.returncode != 0, (failure, result.stdout)
    assert "BOOTM go" not in result.stdout, (failure, result.stdout)
print("FIT hashes, payload offsets, command line and boot-script failure gates passed")
