#!/usr/bin/env python3
"""Check a FIT bundle against RAM/reservations measured on the actual board.

This checks supplied ranges, not their completeness: include HSS, OpenSBI,
U-Boot code/stack/heap, gateware reservations and overlay load buffers.
"""
import argparse
import hashlib
import json
from pathlib import Path


def number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("Addresses and sizes must be integers or integer strings")
    return int(value, 0) if isinstance(value, str) else int(value)


def region(name, start, size):
    start, size = number(start), number(size)
    if start < 0 or size <= 0 or start + size > 2**64:
        raise ValueError(f"Invalid range: {name}")
    return name, start, start + size


def overlaps(a, b):
    return a[1] < b[2] and b[1] < a[2]


def check(manifest, layout):
    ram = [region(f"RAM {i}", r["start"], r["size"]) for i, r in enumerate(layout["ram"])]
    reserved = [region(r["name"], r["start"], r["size"]) for r in layout["reserved"]]
    if not ram or not reserved:
        raise ValueError("Supply measured RAM banks and firmware reservations")
    for i, bank in enumerate(ram):
        if any(overlaps(bank, other) for other in ram[i + 1:]):
            raise ValueError("RAM banks overlap")
    fit_size = manifest["files"]["beaglev_fire-nixos.itb"]["bytes"]
    components = manifest["components"]
    fit_address = number(layout["fitAddress"])
    script_address = number(layout["scriptAddress"])
    dtb_size = number(layout["fdtWorkspaceBytes"])
    if fit_address % 8 or script_address % 8:
        raise ValueError("FIT and script addresses must be 8-byte aligned")
    if dtb_size < components["base_fdt"]["bytes"]:
        raise ValueError("DTB workspace is smaller than the DTB")
    for name, component in components.items():
        offset = component["fitOffset"]
        if offset < 0 or component["bytes"] <= 0 or offset + component["bytes"] > fit_size:
            raise ValueError(f"FIT payload out of bounds: {name}")
    ranges = [
        region("FIT (including in-place initrd)", fit_address, fit_size),
        region("U-Boot script", script_address, manifest["files"]["nixos_boot.scr"]["bytes"]),
        region("kernel including BSS", components["kernel"]["load"], components["kernel"]["memoryBytes"]),
        region("DTB and overlay workspace", components["base_fdt"]["load"], dtb_size),
    ]
    for i, current in enumerate(ranges):
        if not any(bank[1] <= current[1] and current[2] <= bank[2] for bank in ram):
            raise ValueError(f"{current[0]} is outside a single RAM bank")
        for other in reserved + ranges[i + 1:]:
            if overlaps(current, other):
                raise ValueError(f"{current[0]} overlaps {other[0]}")
    return ranges


def verify_files(bundle, manifest):
    for name, info in manifest["files"].items():
        if Path(name).name != name:
            raise ValueError("Manifest filenames must be basenames")
        data = (bundle / name).read_bytes()
        if len(data) != info["bytes"] or hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise ValueError(f"Bundle checksum mismatch: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("layout", type=Path)
    args = parser.parse_args()
    try:
        manifest = json.loads((args.bundle / "manifest.json").read_text())
        layout = json.loads(args.layout.read_text())
        verify_files(args.bundle, manifest)
        ranges = check(manifest, layout)
    except (ValueError, KeyError, OSError, TypeError) as error:
        parser.exit(1, f"Memory validation failed: {error}\n")
    for name, start, end in ranges:
        print(f"{name}: {start:#x}..{end:#x} (end exclusive)")
    print("Supplied ranges and bundle hashes pass. Confirm reservations and runtime addresses on serial.")
    print(f"setenv nixos_fit_addr {number(layout['fitAddress']):#x}")
    print(f"setenv nixos_fdt_size {number(layout['fdtWorkspaceBytes']):#x}")
    print(f"setenv nixos_script_addr {number(layout['scriptAddress']):#x}")


if __name__ == "__main__":
    main()
