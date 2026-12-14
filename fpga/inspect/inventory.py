"""Report BeagleV Fire fabric metadata without opening device registers."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

COLLECTOR = Path(__file__).with_name("collect.sh")
CLASSES = ("gpio", "pwm", "uio", "fpga_manager", "fpga_region")


def printable(text):
    return "".join(c if c.isprintable() else "?" for c in text)


def strings(data):
    return [printable(s.decode(errors="replace")) for s in data.rstrip(b"\0").split(b"\0") if s]


def decode_cells(data, widths):
    """Decode a sequence of big-endian device-tree tuples, keeping 64-bit values exact."""
    if not all(1 <= n <= 4 for n in widths):
        raise ValueError("unsupported cell width")
    if len(data) % (4 * sum(widths)):
        raise ValueError("truncated device-tree property")
    rows = []
    pos = 0
    while pos < len(data):
        row = []
        for width in widths:
            end = pos + width * 4
            row.append(hex(int.from_bytes(data[pos:end], "big")))
            pos = end
        rows.append(row)
    return rows


def inventory(raw):
    fields = raw.split(b"\0")
    if fields[-1] or len(fields) % 2 != 1:
        raise ValueError("incomplete collector output")
    values = dict(zip((printable(k.decode()) for k in fields[:-1:2]),
                      (v.decode() for v in fields[1::2])))
    if not values.get("kernel"):
        raise ValueError("missing kernel information")
    dt = {}
    for key, value in values.items():
        if key.startswith("dt/"):
            node, prop = key[2:].rsplit("/", 1)
            dt.setdefault(node, {})[prop] = bytes.fromhex(value)

    def cells(node, key, default):
        value = dt.get(node, {}).get("#" + key + "-cells")
        if value is None:
            return default
        if len(value) != 4:
            raise ValueError("invalid device-tree cell count")
        return int.from_bytes(value, "big")

    overlays = {k: ", ".join(strings(v)) for k, v in dt.get("/chosen/overlays", {}).items()
                if k != "name"}
    buses = {}
    for path, props in sorted(dt.items()):
        if not path.startswith("/fabric") or path.count("/") != 1:
            continue
        address, size = cells(path, "address", 2), cells(path, "size", 1)
        ranges = None
        if "ranges" in props:
            rows = decode_cells(props["ranges"], (address, cells("", "address", 2), size))
            ranges = [dict(child=a, parent=b, size=n) for a, b, n in rows]
        devices = {}
        for node, device in sorted(dt.items()):
            if not node.startswith(path + "/"):
                continue
            registers = decode_cells(device.get("reg", b""), (address, size))
            devices[node.split("/")[-1]] = {
                "status": ", ".join(strings(device.get("status", b"okay"))),
                "compatible": strings(device.get("compatible", b"")),
                "driver": printable(values.get("driver" + node, "")) or None,
                "registers": [dict(address=a, size=n) for a, n in registers],
            }
        buses[path] = {"ranges": ranges, "devices": devices}

    pci = {}
    for key, value in values.items():
        if key.startswith("pci/"):
            vendor, device, driver = printable(value).split(" ", 2)
            pci[key[4:]] = dict(vendor=vendor, device=device, driver=driver or None)
    classes = {}
    for name in CLASSES:
        prefix = "class/" + name
        classes[name] = {k.split("/")[-1]: printable(v) for k, v in values.items()
                         if k.startswith(prefix + "/")} if prefix in values else None
    config = {}
    for line in values.get("config", "").splitlines():
        key, _, value = line.removeprefix("# ").removesuffix(" is not set").partition("=")
        config[printable(key)] = printable(value) or "n"
    return {
        "model": ", ".join(strings(dt.get("", {}).get("model", b""))),
        "kernel": printable(values["kernel"]), "overlays": overlays, "fabric": buses,
        "pci": pci, "classes": classes, "kernelConfig": config or None,
    }


def display(report):
    print(report["model"] or "BeagleV Fire", "— Linux", report["kernel"])
    print("Gateware overlays")
    for name, version in report["overlays"].items():
        print(f"  {name}  {version}")
    if not report["overlays"]:
        print("  none reported")
    if not report["fabric"]:
        print("No fabric buses reported")
    for path, bus in report["fabric"].items():
        print(path)
        if bus["ranges"] is None:
            print("  ranges unavailable")
        elif not bus["ranges"]:
            print("  identity mapping")
        for item in bus["ranges"] or []:
            print("  {child} -> {parent}  size {size}".format(**item))
        for name, device in bus["devices"].items():
            driver = device["driver"] or "no bound driver"
            print(f"  {name}  {device['status']}  {driver}")
            for item in device["registers"]:
                print("    bus address {address}  size {size}".format(**item))
    print("PCI devices")
    for name, pci in report["pci"].items():
        print(f"  {name}  {pci['vendor']}:{pci['device']}  {pci['driver'] or 'no bound driver'}")
    if not report["pci"]:
        print("  none reported")
    for name, devices in report["classes"].items():
        entries = [f"{key} {label}".rstrip() for key, label in (devices or {}).items()]
        summary = ", ".join(entries) or ("unavailable" if devices is None else "none registered")
        print(f"{name}  {summary}")
    config = report["kernelConfig"]
    if config:
        print("Kernel options (enabled or modular)")
        for key, value in config.items():
            if value in ("y", "m"):
                print(f"  {key}={value}")
    else:
        print("Kernel configuration unavailable")


def main():
    parser = argparse.ArgumentParser(prog="fpga-inspect", description=__doc__)
    parser.add_argument("--ssh", metavar="HOST", help="collect over SSH using an existing host or alias")
    parser.add_argument("-F", "--ssh-config", metavar="FILE", help="SSH configuration file")
    parser.add_argument("--json", action="store_true", help="print machine-readable output")
    args = parser.parse_args()
    if args.ssh_config and not args.ssh:
        parser.error("--ssh-config requires --ssh")
    command = ["bash", "-s"]
    if args.ssh:
        ssh = ["ssh", "-T", "-o", "BatchMode=yes"]
        if args.ssh_config:
            ssh.extend(["-F", args.ssh_config])
        command = ssh + ["--", args.ssh] + command
    try:
        report = inventory(subprocess.check_output(command, input=COLLECTOR.read_bytes()))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"fpga-inspect: {exc}\n")
    if args.json:
        json.dump(report, sys.stdout, indent=2, sort_keys=True)
        print()
    else:
        display(report)


if __name__ == "__main__":
    main()
