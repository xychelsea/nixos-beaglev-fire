"""Exercise the read-only collector with disposable Linux filesystem fixtures."""
import gzip
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, sys.argv.pop(1))
from inventory import COLLECTOR, inventory


class InventoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dt = self.root / "sys/firmware/devicetree/base"
        self.dt.mkdir(parents=True)
        (self.root / "proc").mkdir()
        (self.root / "proc/device-tree").symlink_to(self.dt)
        (self.dt / "compatible").write_bytes(b"beagle,beaglev-fire\0microchip,mpfs\0")

    def collect(self):
        return subprocess.run(["bash", COLLECTOR, self.root], capture_output=True)

    def report(self):
        result = self.collect()
        self.assertEqual(result.returncode, 0, result.stderr)
        return inventory(result.stdout)

    def test_fabric(self):
        overlays = self.dt / "chosen/overlays"
        overlays.mkdir(parents=True)
        (overlays / "DEFAULT-CAPE-GATEWARE").write_bytes(b"test-version\0")
        bus = self.dt / "fabric-pcie-bus@3000000000"
        device = bus / "pcie@3000000000"
        device.mkdir(parents=True)
        for item in [self.dt / "#address-cells", bus / "#address-cells", bus / "#size-cells"]:
            item.write_bytes(struct.pack(">I", 2))
        (bus / "ranges").write_bytes(struct.pack(">QQQ", 0x3000000000, 0x2000000000, 0x1000000000))
        (device / "reg").write_bytes(struct.pack(">QQQQ", 0x3000000000, 0x8000000, 0x43004000, 0x2000))
        (device / "compatible").write_bytes(b"vendor,host\0generic\0")
        platform = self.root / "sys/bus/platform/devices/pcie"
        platform.mkdir(parents=True)
        (platform / "of_node").symlink_to(device)
        (platform / "driver").symlink_to("../../drivers/microchip-pcie")
        report = self.report()
        self.assertEqual(report["overlays"], {"DEFAULT-CAPE-GATEWARE": "test-version"})
        fabric = report["fabric"]["/" + bus.name]
        self.assertEqual(fabric["ranges"], [
            dict(child="0x3000000000", parent="0x2000000000", size="0x1000000000")])
        node = fabric["devices"][device.name]
        self.assertEqual(node["driver"], "microchip-pcie")
        self.assertEqual(node["compatible"], ["vendor,host", "generic"])
        self.assertEqual(node["status"], "okay")
        self.assertEqual(node["registers"], [
            dict(address="0x3000000000", size="0x8000000"),
            dict(address="0x43004000", size="0x2000")])

    def test_disabled_and_empty_ranges(self):
        bus = self.dt / "fabric-bus@0"
        node = bus / "gpio@0"
        node.mkdir(parents=True)
        (node / "status").write_bytes(b"disabled\0")
        self.assertIsNone(self.report()["fabric"]["/fabric-bus@0"]["ranges"])
        (bus / "ranges").touch()
        fabric = self.report()["fabric"]["/fabric-bus@0"]
        self.assertEqual(fabric["ranges"], [])
        self.assertEqual(fabric["devices"]["gpio@0"]["status"], "disabled")
        self.assertIsNone(fabric["devices"]["gpio@0"]["driver"])

    def test_optional_classes_pci_and_config(self):
        self.assertIsNone(self.report()["kernelConfig"])
        chip = self.root / "sys/class/gpio/gpiochip0"
        chip.mkdir(parents=True)
        (chip / "label").write_text("test GPIO\n")
        (self.root / "sys/class/uio").mkdir()
        pci = self.root / "sys/bus/pci/devices/0000:00:00.0"
        pci.mkdir(parents=True)
        (pci / "vendor").write_text("0x11aa\n")
        (pci / "device").write_text("0x1556\n")
        (self.root / "proc/config.gz").write_bytes(gzip.compress(
            b"CONFIG_UIO=m\n# CONFIG_FPGA is not set\nCONFIG_OTHER=y\n"))
        report = self.report()
        self.assertIsNone(report["classes"]["fpga_manager"])
        self.assertEqual(report["classes"]["uio"], {})
        self.assertEqual(report["classes"]["gpio"], {"gpiochip0": "test GPIO"})
        self.assertEqual(report["pci"][pci.name], dict(vendor="0x11aa", device="0x1556", driver=None))
        self.assertEqual(report["kernelConfig"], {"CONFIG_UIO": "m", "CONFIG_FPGA": "n"})

    def test_reject_wrong_board(self):
        (self.dt / "compatible").write_bytes(b"beagle,beaglev-fire-other\0")
        self.assertNotEqual(self.collect().returncode, 0)

    def test_cape_metadata(self):
        clock = self.dt / "fabric-clk3"
        clock.mkdir()
        (clock / "phandle").write_bytes(struct.pack(">I", 59))
        (clock / "clock-frequency").write_bytes(struct.pack(">I", 50000000))
        bus = self.dt / "fabric-bus@40000000"
        chip = bus / "gpio@41200000"
        hog = chip / "vio_enable"
        hog.mkdir(parents=True)
        (chip / "ngpios").write_bytes(struct.pack(">I", 4))
        (chip / "gpio-line-names").write_bytes(b"\0P9_12\0\0\0")
        (chip / "gpio-reserved-ranges").write_bytes(struct.pack(">4I", 0, 1, 2, 2))
        (chip / "clocks").write_bytes(struct.pack(">I", 59))
        (hog / "gpio-hog").touch()
        (hog / "gpios").write_bytes(struct.pack(">II", 1, 0))
        (hog / "output_high").touch()
        pwm = bus / "pwm@41000000"
        pwm.mkdir()
        device = self.root / "sys/class/pwm/pwmchip9"
        (device / "device").mkdir(parents=True)
        (device / "device/of_node").symlink_to(pwm)
        (device / "npwm").write_text("16\n")
        report = self.report()
        path = "/" + bus.name + "/" + chip.name
        self.assertEqual(report["gpio"][path], dict(count=4, lines=["", "P9_12", "", ""],
                                                     reservedRanges=[[0, 1], [2, 2]]))
        self.assertEqual(report["gpioHogs"][path + "/vio_enable"]["states"], ["output_high"])
        devices = report["fabric"]["/" + bus.name]["devices"]
        self.assertNotIn("vio_enable", devices)
        self.assertEqual(devices[chip.name]["clock"], dict(path="/fabric-clk3", frequencyHz=50000000))
        self.assertEqual(report["pwmChannels"], {"/fabric-bus@40000000/pwm@41000000": 16})

    def test_reject_truncated_data(self):
        with self.assertRaises(ValueError):
            inventory(b"kernel\0something")
        bus = self.dt / "fabric-bus@0"
        bus.mkdir()
        (bus / "ranges").write_bytes(b"\0")
        with self.assertRaises(ValueError):
            self.report()


if __name__ == "__main__":
    unittest.main()
