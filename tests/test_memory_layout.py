import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "layout", Path(__file__).parents[1] / "tools/check-memory-layout.py"
)
layout_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layout_tool)


class MemoryLayoutTests(unittest.TestCase):
    def setUp(self):
        # Synthetic addresses: these are deliberately not a board boot recipe.
        self.manifest = {
            "files": {"beaglev_fire-nixos.itb": {"bytes": 4096}, "nixos_boot.scr": {"bytes": 512}},
            "components": {
                "kernel": {"load": 0x2000, "memoryBytes": 8192, "bytes": 1000, "fitOffset": 128},
                "base_fdt": {"load": 0x5000, "bytes": 256, "fitOffset": 1128},
                "initrd": {"bytes": 2048, "fitOffset": 1384},
            },
        }
        self.layout = {
            "ram": [{"start": "0x1000", "size": "0x10000"}],
            "reserved": [{"name": "firmware", "start": "0x1000", "size": "0x1000"}],
            "fitAddress": "0x8000", "scriptAddress": "0xa000", "fdtWorkspaceBytes": 4096,
        }

    def test_disjoint_regions_and_hex_values(self):
        self.assertEqual(len(layout_tool.check(self.manifest, self.layout)), 4)

    def test_non_integer_addresses_are_rejected(self):
        for value in (True, False, 32768.5, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                layout_tool.check(self.manifest, {**self.layout, "fitAddress": value})

    def test_kernel_bss_overlap(self):
        self.layout["fitAddress"] = "0x3000"
        with self.assertRaisesRegex(ValueError, "overlaps"):
            layout_tool.check(self.manifest, self.layout)

    def test_script_cannot_be_overwritten_by_fit(self):
        self.layout["scriptAddress"] = "0x8000"
        with self.assertRaisesRegex(ValueError, "overlaps"):
            layout_tool.check(self.manifest, self.layout)

    def test_firmware_overlap(self):
        self.layout["fitAddress"] = "0x1000"
        with self.assertRaisesRegex(ValueError, "firmware"):
            layout_tool.check(self.manifest, self.layout)

    def test_ram_hole(self):
        self.layout["ram"] = [{"start": "0x1000", "size": "0x1800"},
                              {"start": "0x3000", "size": "0xe000"}]
        with self.assertRaisesRegex(ValueError, "single RAM bank"):
            layout_tool.check(self.manifest, self.layout)

    def test_small_dtb_workspace(self):
        self.layout["fdtWorkspaceBytes"] = 128
        with self.assertRaisesRegex(ValueError, "smaller"):
            layout_tool.check(self.manifest, self.layout)

    def test_initrd_must_stay_inside_fit(self):
        self.manifest["components"]["initrd"]["bytes"] = 8192
        with self.assertRaisesRegex(ValueError, "out of bounds"):
            layout_tool.check(self.manifest, self.layout)

    def test_incomplete_reservations(self):
        self.layout["reserved"] = []
        with self.assertRaisesRegex(ValueError, "reservations"):
            layout_tool.check(self.manifest, self.layout)


if __name__ == "__main__":
    unittest.main()
