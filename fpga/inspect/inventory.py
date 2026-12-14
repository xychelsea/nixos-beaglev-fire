"""Report BeagleV Fire fabric metadata without opening device registers."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from baseline import compare, validate_report

COLLECTOR = Path(__file__).with_name("collect.sh")
CLASSES = ("gpio", "pwm", "uio", "fpga_manager", "fpga_region")


def printable(text):
    return "".join(c if c.isprintable() else "?" for c in text)


def strings(data):
    return [printable(s.decode(errors="replace")) for s in data.rstrip(b"\0").split(b"\0") if s]


def scalar(data):
    if len(data) != 4:
        raise ValueError("expected one device-tree cell")
    return int.from_bytes(data, "big")


def gpio_properties(dt):
    controllers, hogs = {}, {}
    for path, props in dt.items():
        if "ngpios" in props or "gpio-line-names" in props:
            # Empty names are unused pin positions, including at the end.
            names = props.get("gpio-line-names", b"")
            controllers[path] = {
                "count": scalar(props["ngpios"]) if "ngpios" in props else None,
                "lines": [printable(name.decode(errors="replace"))
                          for name in names.removesuffix(b"\0").split(b"\0")] if names else [],
            }
            if "gpio-reserved-ranges" in props:
                controllers[path]["reservedRanges"] = [
                    [int(start, 16), int(count, 16)]
                    for start, count in decode_cells(props["gpio-reserved-ranges"], (1, 1))]
        if "gpio-hog" in props:
            states = ("input", "output-high", "output-low", "output_high", "output_low")
            gpios = decode_cells(props.get("gpios", b""), (1, 1))
            for i, (line, flags) in enumerate(gpios):
                hogs[path if i == 0 else f"{path}[{i}]"] = {
                    "line": int(line, 16), "flags": int(flags, 16),
                    "name": ", ".join(strings(props.get("line-name", b""))),
                    "states": [state for state in states if state in props],
                }
    return controllers, hogs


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
        return scalar(value)

    overlays = {k: ", ".join(strings(v)) for k, v in dt.get("/chosen/overlays", {}).items()
                if k != "name"}
    gpio, hogs = gpio_properties(dt)
    clocks = {props["phandle"]: dict(path=node, frequencyHz=scalar(props["clock-frequency"]))
              for node, props in dt.items()
              if node.startswith("/fabric-clk") and "phandle" in props and "clock-frequency" in props}
    buses = {}
    for path, props in sorted(dt.items()):
        if not path.startswith("/fabric") or "bus@" not in path or path.count("/") != 1:
            continue
        address, size = cells(path, "address", 2), cells(path, "size", 1)
        ranges = None
        if "ranges" in props:
            rows = decode_cells(props["ranges"], (address, cells("", "address", 2), size))
            ranges = [dict(child=a, parent=b, size=n) for a, b, n in rows]
        devices = {}
        for node, device in sorted(dt.items()):
            if not node.startswith(path + "/") or node.count("/") != 2:
                continue
            registers = decode_cells(device.get("reg", b""), (address, size))
            devices[node.split("/")[-1]] = {
                "status": ", ".join(strings(device.get("status", b"okay"))),
                "compatible": strings(device.get("compatible", b"")),
                "driver": printable(values.get("driver" + node, "")) or None,
                "clock": clocks.get(device.get("clocks")),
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
        "gpio": gpio, "gpioHogs": hogs,
        "platform": {key[8:]: dict(device=printable(value), driver=printable(values["driver" + key[8:]]) or None)
                     for key, value in values.items() if key.startswith("platform/")},
        "pwmChannels": {key[3:]: int(value) for key, value in values.items() if key.startswith("pwm/")},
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
            if device.get("clock"):
                print("    clock {path} at {frequencyHz} Hz".format(**device["clock"]))
            channels = report.get("pwmChannels", {}).get(path + "/" + name)
            if channels is not None:
                print(f"    {channels} PWM channels")
            for item in device["registers"]:
                print("    bus address {address}  size {size}".format(**item))
    for path, chip in report.get("gpio", {}).items():
        print(f"{path}  {chip['count']} GPIO lines")
        print("  " + ", ".join(f"{i}={name or '-'}" for i, name in enumerate(chip["lines"])))
        if "reservedRanges" in chip:
            print("  reserved (start, count)", chip["reservedRanges"])
    for path, hog in report.get("gpioHogs", {}).items():
        state = ", ".join(hog["states"]) or "no state"
        print(f"{path}  line {hog['line']}  {hog['name']}  {state}  flags {hog['flags']}")
    for path, binding in report.get("platform", {}).items():
        print(f"{path}  {binding['device']}  {binding['driver'] or 'no bound driver'}")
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
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--ssh", metavar="HOST", help="collect over SSH using an existing host or alias")
    source.add_argument("--from-json", metavar="FILE", type=Path, help="read a saved inventory offline")
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--check-default", action="store_true", help="compare with the default vendor design")
    checks.add_argument("--check-gpio-compatibility", action="store_true",
                        help="expect two bound cape controllers and one voltage-enable definition")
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
        if args.from_json:
            report = json.loads(args.from_json.read_text())
            validate_report(report)
            report.pop("comparison", None)
        else:
            report = inventory(subprocess.check_output(command, input=COLLECTOR.read_bytes()))
        if args.check_default or args.check_gpio_compatibility:
            report["comparison"] = compare(report, gpio_compatibility=args.check_gpio_compatibility)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"fpga-inspect: {exc}\n")
    if args.json:
        json.dump(report, sys.stdout, indent=2, sort_keys=True)
        print()
    else:
        display(report)
        if "comparison" in report:
            for category, findings in report["comparison"].items():
                print(f"{category.capitalize()} ({len(findings)})")
                for finding in findings:
                    print("  " + finding)
    if "comparison" in report and report["comparison"]["differences"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
