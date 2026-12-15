"""Offline comparison tests. No board, SSH server or private capture required."""
import json
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, sys.argv.pop(1))
from baseline import BASELINE, compare, validate_report

inspector = sys.argv.pop(1)
source = Path(sys.argv.pop(1))


def fixture():
    ref = BASELINE
    cape = ref["cape"]
    fabric = {}
    for path, specs in ref["fabric"].items():
        devices = {}
        for key, spec in specs.items():
            devices[key] = dict(
                compatible=[spec["compatible"]], driver=spec["driver"],
                registers=[dict(address=a, size=b) for a, b in spec["registers"]],
                status=spec.get("status", "okay"), clock=cape["clock"])
        ranges = [dict(child=a, parent=b, size=n) for a, b, n in ref["ranges"][path]]
        fabric[path] = dict(devices=devices, ranges=ranges)
    return dict(
        model=ref["model"], kernel=ref["kernel"], fabric=fabric, pci={},
        overlays={name: ref["design"]["gatewareVersion"] for name in ref["overlays"]},
        classes={k: {f"chip{i}": "" for i in range(n)} for k, n in ref["classCounts"].items()},
        kernelConfig={key: "y" for key in ref["kernelOptions"]},
        gpio={cape["bus"] + "/" + key: dict(count=len(lines), lines=lines.copy())
              for key, lines in cape["gpio"].items()},
        gpioHogs=ref["vioHogs"].copy(),
        pwmChannels={cape["bus"] + "/" + k: n for k, n in cape["pwmChannels"].items()})


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.report = fixture()

    def cli(self, status, *args, mode="--check-default"):
        with tempfile.TemporaryDirectory() as tmp:
            capture = Path(tmp) / "inventory.json"
            capture.write_text(json.dumps(self.report))
            result = subprocess.run([inspector, "--from-json", capture, mode, *args],
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, status, result.stderr)
            return result

    def test_source_and_design(self):
        design = BASELINE["design"]
        self.assertTrue(design["revision"].startswith(design["name"].split("_")[-1].lower()))
        self.assertTrue(design["revision"].startswith(design["gatewareVersion"].split("-g")[-1]))
        for name, script in [("gpio@41100000", "CoreGPIO_LCD.tcl"), ("gpio@41200000", "CoreGPIO_P9.tcl")]:
            text = (source / "script_support/components/CAPE/DEFAULT" / script).read_text()
            count = len(BASELINE["cape"]["gpio"][name])
            self.assertIn("CoreGPIO:3.2.102", text)
            self.assertIn(f'"IO_NUM:{count}"', text)
        wiring = (source / "script_support/components/CAPE/DEFAULT/P9_GPIO.tcl").read_text()
        connected = {i for i, label in enumerate(BASELINE["cape"]["gpio"]["gpio@41200000"]) if label}
        for signal, pin in [("IN", "Y"), ("OE", "E"), ("OUT", "D")]:
            pattern = rf'CoreGPIO_P9_0:GPIO_{signal}\[(\d+):\1\]" "GPIO_\1_BIBUF:{pin}"'
            self.assertEqual({int(i) for i in re.findall(pattern, wiring)}, connected)

    def test_known_limitations(self):
        self.report["comparison"] = {"differences": ["stale saved comparison"]}
        result = json.loads(self.cli(0, "--json").stdout)["comparison"]
        self.assertEqual(result["differences"], [])
        self.assertEqual(result["unavailable"], [])
        self.assertEqual(len(result["limitations"]), 3)
        self.assertIn("VIO_ENABLE", self.cli(0).stdout)

    def test_gpio_compatibility_is_a_separate_strict_check(self):
        mode = "--check-gpio-compatibility"
        self.cli(1, mode=mode)
        self.cli(2, mode)
        bus = BASELINE["cape"]["bus"]
        for name in BASELINE["cape"]["gpio"]:
            self.report["fabric"][bus]["devices"][name].update(
                compatible=["microchip,coregpio-rtl-v3"], driver="microchip,mpfs-gpio")
            self.report["classes"]["gpio"][name] = ""
        del self.report["gpioHogs"]["/soc/gpio@20122000/vio_enable"]
        chip = self.report["gpio"][bus + "/gpio@41200000"]
        self.cli(1, mode=mode)
        chip["reservedRanges"] = [[0, 1], [2, 2], [5, 5], [11, 1], [13, 1], [15, 2], [18, 1], [20, 1]]
        limits = json.loads(self.cli(0, "--json", mode=mode).stdout)["comparison"]["limitations"]
        self.assertIn("electrical release", limits[0])
        self.assertIn("Metadata only", self.cli(0, mode=mode).stdout)
        self.cli(1)
        del self.report["pwmChannels"]
        self.cli(1, mode=mode)
        chip["reservedRanges"] = [[-1, 1]]
        self.cli(2, mode=mode)

    def test_legacy_fields_and_missing_optional_classes(self):
        for key in ("pwmChannels", "gpio", "gpioHogs"):
            del self.report[key]
        for bus in self.report["fabric"].values():
            for node in bus["devices"].values():
                del node["clock"]
        self.report["kernelConfig"] = None
        self.report["classes"]["uio"] = None
        comparison = json.loads(self.cli(0, "--json").stdout)["comparison"]
        self.assertIn("GPIO hogs", comparison["unavailable"])
        self.assertIn("uio class", comparison["unavailable"])
        self.assertEqual(len(comparison["limitations"]), 2)

    def test_real_differences(self):
        self.report["overlays"].clear()
        self.report["classes"]["uio"]["uio0"] = "new device"
        self.report["fabric"]["/fabric-bus@40000000"]["devices"]["gpio@41100000"]["driver"] = "other"
        self.report["gpio"]["/fabric-bus@40000000/gpio@41200000"]["lines"].pop(0)
        self.report["gpioHogs"].clear()
        self.report["pwmChannels"]["/fabric-bus@40000000/pwm@41400000"] = 8
        result = json.loads(self.cli(1, "--json").stdout)["comparison"]
        self.assertEqual(len(result["limitations"]), 1)
        self.assertEqual(len(result["differences"]), 6)

    def test_missing_device_and_changed_ranges(self):
        bus = self.report["fabric"]["/fabric-bus@40000000"]
        del bus["devices"]["gpio@41100000"]
        bus["ranges"][-1]["size"] = "0x0"
        self.assertEqual(len(compare(self.report)["differences"]), 2)

    def test_malformed_and_conflicting_sources(self):
        self.assertIn("not allowed", self.cli(2, "--ssh", "ignored").stderr)
        self.report["gpio"] = []
        self.assertIn("invalid inventory field", self.cli(2).stderr)
        for value in ({}, None, fixture() | {"model": "bad\x1b[0m"}):
            with self.assertRaises(ValueError):
                validate_report(value)


if __name__ == "__main__":
    unittest.main()
