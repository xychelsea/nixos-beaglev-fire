"""Compare observed Linux metadata with the stock BeagleV Fire design."""
import json
from copy import deepcopy
from pathlib import Path

BASELINE = json.loads(Path(__file__).with_name("baseline.json").read_text())


def validate_report(report):
    """Accept saved inventories from the original inspector and the extended one."""
    def fields(obj, **types):
        if not isinstance(obj, dict):
            raise ValueError("expected an inventory object")
        for name, kind in types.items():
            if name not in obj or not isinstance(obj[name], kind):
                raise ValueError(f"missing or invalid inventory field {name}")

    def strings(items):
        if not all(isinstance(item, str) for item in items):
            raise ValueError("expected a list of strings")

    fields(report, model=str, kernel=str, overlays=dict, fabric=dict, classes=dict,
           pci=dict, kernelConfig=(dict, type(None)))
    strings(report["overlays"].values())
    strings((report["kernelConfig"] or {}).values())
    for bus in report["fabric"].values():
        fields(bus, devices=dict, ranges=(list, type(None)))
        for region in bus["ranges"] or []:
            fields(region, child=str, parent=str, size=str)
        for device in bus["devices"].values():
            fields(device, status=str, driver=(str, type(None)), compatible=list, registers=list)
            strings(device["compatible"])
            for reg in device["registers"]:
                fields(reg, address=str, size=str)
            if device.get("clock") is not None:
                fields(device["clock"], path=str, frequencyHz=int)
    for device in report["pci"].values():
        fields(device, vendor=str, device=str, driver=(str, type(None)))
    for devices in report["classes"].values():
        if devices is not None:
            fields(devices)
            strings(devices.values())
    for key in ("gpio", "gpioHogs", "pwmChannels", "platform"):
        if key in report:
            fields(report, **{key: dict})
    for binding in report.get("platform", {}).values():
        fields(binding, device=str, driver=(str, type(None)))
    for chip in report.get("gpio", {}).values():
        fields(chip, count=(int, type(None)), lines=list)
        strings(chip["lines"])
        ranges = chip.get("reservedRanges", [])
        if not isinstance(ranges, list) or any(
            not isinstance(pair, list) or len(pair) != 2 or
            any(type(n) is not int or n < 0 for n in pair) for pair in ranges
        ):
            raise ValueError("invalid GPIO reserved ranges")
    for hog in report.get("gpioHogs", {}).values():
        fields(hog, name=str, line=int, flags=int, states=list)
        strings(hog["states"])
    if any(type(n) is not int or n < 0 for n in report.get("pwmChannels", {}).values()):
        raise ValueError("invalid PWM channel count")
    # Saved reports are displayed on a terminal. Reject embedded control codes.
    if any(not value.isprintable() for value in _strings(report)):
        raise ValueError("non-printable text in inventory")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        if isinstance(value, dict):
            yield from value.keys()
            value = value.values()
        for item in value:
            yield from _strings(item)


def compare(report, *, gpio_compatibility=False):
    """Ignore enumeration order and Linux-assigned chip numbers."""
    ref = deepcopy(BASELINE)
    cape = ref["cape"]
    if gpio_compatibility:
        for name in cape["gpio"]:
            ref["fabric"][cape["bus"]][name].update(
                compatible="microchip,coregpio-rtl-v3", driver="microchip,mpfs-gpio")
        del ref["vioHogs"]["/soc/gpio@20122000/vio_enable"]
        ref["classCounts"]["gpio"] += 2
    result = {"matches": [], "limitations": [], "unavailable": [], "differences": []}

    def check(label, actual, expected):
        if actual == expected:
            result["matches"].append(label)
            return True
        result["differences"].append(f"{label} expected {expected}, found {actual}")
        return False

    check("Board", report["model"], ref["model"])
    check("Linux release", report["kernel"], ref["kernel"])
    check("Gateware overlays", report["overlays"],
          {key: ref["design"]["gatewareVersion"] for key in ref["overlays"]})
    fabric = report["fabric"]
    check("Fabric buses", sorted(fabric), sorted(ref["fabric"]))
    for path, expected in ref["fabric"].items():
        if path not in fabric:
            continue
        devices = fabric[path]["devices"]
        check(path, sorted(devices), sorted(expected))
        ranges = fabric[path]["ranges"]
        if ranges is None:
            result["unavailable"].append(path + " address ranges")
        else:
            check(path + " address ranges", [[r["child"], r["parent"], r["size"]] for r in ranges],
                  ref["ranges"][path])
        for name, spec in expected.items():
            if name not in devices:
                continue
            node = devices[name]
            label = path + "/" + name
            check(name + " registers", [[r["address"], r["size"]] for r in node["registers"]],
                  spec["registers"])
            actual = (node["status"], node["compatible"], node["driver"])
            reference = (spec.get("status", "okay"), [spec["compatible"]], spec["driver"])
            if check(label, actual, reference) and name in cape["gpio"] and not gpio_compatibility:
                result["limitations"].append(f"{name} uses microchip,core-gpio and has no bound driver")
            if path != cape["bus"] or (name not in cape["gpio"] and name not in cape["pwmChannels"]):
                continue
            if "clock" in node:
                check(name + " clock", node["clock"], cape["clock"])
            else:
                result["unavailable"].append(name + " clock")
            if name in cape["gpio"]:
                lines = cape["gpio"][name]
                if "gpio" in report:
                    expected_chip = dict(count=len(lines), lines=lines)
                    if gpio_compatibility and name == "gpio@41200000":
                        expected_chip["reservedRanges"] = [[0, 1], [2, 2], [5, 5], [11, 1],
                                                           [13, 1], [15, 2], [18, 1], [20, 1]]
                    check(name + " line map", report["gpio"].get(label), expected_chip)
                else:
                    result["unavailable"].append(name + " line map")
            else:
                count = report.get("pwmChannels", {}).get(label)
                if count is None:
                    result["unavailable"].append(name + " channel count")
                else:
                    check(name + " channels", count, cape["pwmChannels"][name])

    if "gpioHogs" in report:
        vio = {key: hog for key, hog in report["gpioHogs"].items()
               if key.startswith("/soc/gpio@20122000/") and hog["line"] == 30}
        if check("GPIO2 line 30", vio, ref["vioHogs"]) and not gpio_compatibility:
            result["limitations"].append("VIO_ENABLE is requested twice. Linux ignores the output_high spelling.")
    else:
        result["unavailable"].append("GPIO hogs")
    for name, expected in ref["classCounts"].items():
        entries = report["classes"].get(name)
        if entries is None:
            result["unavailable"].append(name + " class")
        else:
            check(name + " registrations", len(entries), expected)
    if report["kernelConfig"] is None:
        result["unavailable"].append("Kernel configuration")
    else:
        for name in ref["kernelOptions"]:
            check(name, report["kernelConfig"].get(name), "y")
    if gpio_compatibility:
        result["limitations"].append(
            "Metadata only. GPIO direction and electrical release are unverified. "
            "Keep P8 and P9 disconnected.")
    if gpio_compatibility and result["unavailable"]:
        result["differences"].append("Insufficient metadata to confirm GPIO compatibility")
    return result
