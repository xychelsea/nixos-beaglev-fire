"""Real FITs and filesystem transactions; systemd/Nix validity are isolated here."""
import copy
import gzip
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("manager", ROOT / "packages/bootloader/manager.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
from build import script_bytes  # noqa: E402  (on sys.path via the manager)


class FixtureManager(m.Manager):
    def mount(self):
        pass

    def validate_system(self, system):
        self.system_id(system)
        if not (Path(system) / "init").exists():
            raise ValueError("Incomplete fixture")


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.fat = self.base / "fat"
        self.fat.mkdir()
        self.store = self.base / "store"
        self.store.mkdir()
        self.running = self.base / "running"
        self.booted = self.base / "booted"
        self.layout = {
            "ram": [{"start": "0x80000000", "size": "0x20000000"}],
            "reserved": [{"name": "SBI", "start": "0x80000000", "size": "0x200000"},
                         {"name": "Linux DMA", "start": "0x8e000000", "size": "0x4000000"}],
            "fitAddress": "0x8b000000", "scriptAddress": "0x8a100000",
            "fdtWorkspaceBytes": "0x10000", "bootstrapAddress": "0x8e000000",
            "bootstrapReclaimableReservedNames": ["Linux DMA"],
        }
        self.config = {"version": 1, "firmwareMountPoint": str(self.fat),
                       "firmwareUUID": "1234-ABCD", "mmcBootPartition": "0:2",
                       "configurationLimit": 2, "memoryLayout": self.layout}
        self.manager = FixtureManager(self.config, self.base / "state", self.base / "roots",
                                      self.store, self.running, self.booted)
        self.a = self.system("a")
        self.b = self.system("b")
        self.c = self.system("c")
        self.boot(self.a)
        real_command = m.command

        def command(*args, **kwargs):
            if args[0] == "systemctl":
                return subprocess.CompletedProcess(args, 0)
            return real_command(*args, **kwargs)
        self.patch_command = patch.object(m, "command", side_effect=command)
        self.patch_command.start()
        self.addCleanup(self.patch_command.stop)
        (self.fat / "boot.scr").write_bytes(b"vendor script must survive")
        self.vendor_hash = m.digest(self.fat / "boot.scr")

    def system(self, letter):
        system = self.store / (letter * 32 + "-nixos-system-fixture")
        (system / "dtbs/microchip").mkdir(parents=True)
        header = bytearray(64)
        struct.pack_into("<Q", header, 16, 4096)
        header[56:60] = b"RSC\x05"
        (system / "Image").write_bytes(header)
        (system / "initrd").write_bytes(gzip.compress(b"fixture", mtime=0))
        (system / "init").touch()
        dtb = system / "dtbs/microchip/mpfs-beaglev-fire.dtb"
        subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(dtb)],
                       input=b'/dts-v1/; / { compatible = "test,fixture"; };', check=True)
        data = {"org.nixos.bootspec.v1": {
            "system": "riscv64-linux", "toplevel": str(system), "init": str(system / "init"),
            "kernel": str(system / "Image"), "initrd": str(system / "initrd"), "kernelParams": ["root=fstab"],
        }, "org.nixos.specialisation.v1": {},
            "org.nixos.beaglev-fire.boot.v1": {"devicetree": str(dtb), "kernelRelease": "fixture"}}
        m.json_write(system / "boot.json", data)
        return system

    def boot(self, system):
        for link in (self.running, self.booted):
            link.unlink(missing_ok=True)
            link.symlink_to(system)

    def install_initial(self):
        """Mirror the installer's offline initialization, then confirm on first boot."""
        manager, system = self.manager, str(self.a)
        with manager.lock():
            state = manager.resume()
            manager.own_namespace()
            fit = f"nixos/generations/{manager.system_id(system)}/beaglev_fire-nixos.itb"
            data = manager.bootspec(system)
            with tempfile.TemporaryDirectory(dir=manager.home) as temporary:
                candidate = Path(temporary) / "bundle"
                manifest = m.build(candidate, system, data["kernel"], data["initrd"], data["devicetree"],
                                   data["kernelRelease"], data["kernelParams"], fit)
                manager.memory(manifest)
                state = manager.ensure_space(state, candidate)
                manager.stage(state, system, candidate, fit, confirmed=False)
            manager.ensure_bootstrap()
        self.confirm(self.a)

    def generation(self, system, name="beaglev_fire-nixos.itb"):
        return self.fat / "nixos/generations" / Path(system).name[:32] / name

    def confirm(self, system):
        self.boot(system)
        original = Path.read_text
        args = m.bootargs(str(system), ["root=fstab"])

        def read(path, *a, **kw):
            return args if str(path) == "/proc/cmdline" else original(path, *a, **kw)
        with patch.object(Path, "read_text", read), patch.object(m.os, "uname") as uname:
            uname.return_value.release = "fixture"
            self.manager.mark_good()

    def test_initial_install_preserves_vendor_files(self):
        self.install_initial()
        state = self.manager.state()
        self.assertEqual(state["good"], "a" * 32)
        self.assertEqual(m.digest(self.fat / "boot.scr"), self.vendor_hash)
        self.assertEqual(len(list(self.fat.rglob("*.itb"))), 1)
        self.assertTrue((self.manager.roots / ("a" * 32)).is_symlink())
        self.assertTrue((self.fat / "boot.scr.uimg").is_file())

    def test_stage_preserves_unregistered_files(self):
        self.install_initial()
        foreign = self.generation(self.b)
        foreign.parent.mkdir()
        foreign.write_bytes(b"unmanaged")
        with self.assertRaisesRegex(ValueError, "Unregistered"):
            self.manager.install(str(self.b), select=False)
        self.manager.resume()
        self.assertEqual(foreign.read_bytes(), b"unmanaged")

    def test_stage_gpio_trial_without_changing_selection(self):
        self.install_initial()
        self.manager.install(str(self.b))
        before = self.manager.state()
        recovery = (self.fat / "nixos/recovery.scr").read_bytes()
        path = self.c / "boot.json"
        spec = m.read_json(path)
        extension = spec["org.nixos.beaglev-fire.boot.v1"]
        extension["gpioCompatibility"] = "false"
        m.json_write(path, spec)
        with self.assertRaisesRegex(ValueError, "GPIO compatibility"):
            self.manager.bootspec(str(self.c))
        extension["gpioCompatibility"] = True
        m.json_write(path, spec)
        with self.assertRaisesRegex(ValueError, "evict"):
            self.manager.install(str(self.c), select=False)
        self.config["configurationLimit"] = 3
        with patch.object(self.manager, "available", return_value=0), self.assertRaisesRegex(ValueError, "evict"):
            self.manager.install(str(self.c), select=False)
        self.assertEqual(self.manager.state(), before)
        self.assertFalse((self.manager.home / "pending.json").exists())
        self.assertFalse((self.manager.roots / ("c" * 32)).is_symlink())
        self.manager.install(str(self.c), select=False)
        self.manager.install(str(self.c), select=False)
        state = self.manager.state()
        entry = state["entries"].pop("c" * 32)
        self.assertEqual(state, before)
        self.assertEqual((self.fat / "nixos/recovery.scr").read_bytes(), recovery)
        self.assertEqual((self.manager.roots / ("c" * 32)).resolve(), self.c)
        self.assertNotIn("gpio-reserved-ranges", self.generation(self.b, "nixos_boot.cmd").read_text())
        args = m.bootargs(str(self.c), ["root=fstab"])
        self.assertEqual(self.generation(self.c, "nixos_boot.cmd").read_bytes(),
                         script_bytes(args, entry["fit"], self.generation(self.c).stat().st_size, True))

    def test_actual_nix_gc_respects_lifecycle_roots(self):
        # This is a separate local store. Never run GC against the host daemon.
        isolated = self.base / "isolated-nix"
        uri = "local?root=" + str(isolated)

        def nix(*args, check=True):
            return subprocess.run(["nix-store", "--store", uri, *args],
                                  check=check, capture_output=True, text=True)

        paths = []
        for name in ("confirmed", "default", "unreferenced"):
            source = self.base / name
            source.write_text(name)
            paths.append(nix("--add", str(source)).stdout.strip())
        manager = m.Manager(self.config, self.base / "gc-state",
                            isolated / "nix/var/nix/gcroots/beaglev-fire")
        for path in paths[:2]:
            manager.root(manager.system_id(path), path)
        nix("--gc")
        for path in paths[:2]:
            nix("--check-validity", path)
        self.assertNotEqual(nix("--check-validity", paths[2], check=False).returncode, 0)
        (manager.roots / manager.system_id(paths[0])).unlink()
        nix("--gc")
        self.assertNotEqual(nix("--check-validity", paths[0], check=False).returncode, 0)
        nix("--check-validity", paths[1])

    def test_install_rollback_and_idempotence(self):
        self.install_initial()
        recovery = (self.fat / "nixos/recovery.scr").read_bytes()
        self.manager.install(str(self.b))
        self.manager.install(str(self.b))
        state = self.manager.state()
        self.assertEqual(set(state["entries"]), {"a" * 32, "b" * 32})
        self.assertEqual(state["default"], "b" * 32)
        self.assertEqual(state["good"], "a" * 32)
        self.assertEqual((self.fat / "nixos/recovery.scr").read_bytes(), recovery)
        self.manager.set_default("known-good")
        self.assertEqual(self.manager.state()["default"], "a" * 32)

    def test_protected_unconfirmed_boot_cannot_be_evicted(self):
        self.install_initial()
        self.manager.install(str(self.b))
        self.boot(self.b)
        with self.assertRaisesRegex(ValueError, "Protected generations"):
            self.manager.install(str(self.c))
        self.assertEqual(set(self.manager.state()["entries"]), {"a" * 32, "b" * 32})

    def test_confirmation_allows_older_generation_retirement(self):
        self.install_initial()
        self.manager.install(str(self.b))
        self.confirm(self.b)
        self.manager.install(str(self.c))
        state = self.manager.state()
        self.assertEqual(set(state["entries"]), {"b" * 32, "c" * 32})
        self.assertEqual(state["good"], "b" * 32)
        self.assertFalse((self.manager.roots / ("a" * 32)).exists())
        self.assertFalse(self.generation(self.a).exists())
        self.assertEqual(m.digest(self.fat / "boot.scr"), self.vendor_hash)

    def test_failed_update_after_pruning_keeps_recovery(self):
        self.install_initial()
        self.manager.install(str(self.b))
        with patch.object(self.manager, "stage", side_effect=OSError("simulated disk failure")):
            with self.assertRaises(OSError):
                self.manager.install(str(self.c))
        state = self.manager.state()
        self.assertEqual(list(state["entries"]), ["a" * 32])
        self.assertEqual(state["default"], state["good"])
        self.manager.resume()
        self.assertFalse((self.manager.roots / ("c" * 32)).exists())
        self.manager.verify(state["entries"][state["good"]])

    def test_interrupt_after_selector_publication_rolls_forward(self):
        self.install_initial()
        original = m.atomic
        state_path = self.manager.home / "state.json"

        def interrupted(path, data):
            if Path(path) == state_path:
                raise OSError("power interrupted before state publication")
            original(path, data)
        with patch.object(m, "atomic", side_effect=interrupted):
            with self.assertRaises(OSError):
                self.manager.install(str(self.b))
        self.assertTrue((self.manager.home / "transaction.json").exists())
        self.assertTrue((self.manager.roots / ("b" * 32)).exists())
        self.manager.resume()
        self.assertEqual(self.manager.state()["default"], "b" * 32)
        self.assertFalse((self.manager.home / "pending.json").exists())

    def test_space_failure_preserves_confirmed_system(self):
        self.install_initial()
        with patch.object(self.manager, "available", return_value=0):
            with self.assertRaisesRegex(ValueError, "Insufficient boot space"):
                self.manager.install(str(self.b))
        self.manager.verify(self.manager.state()["entries"]["a" * 32])

    def test_corrupt_bundle_is_never_selected(self):
        self.install_initial()
        self.manager.install(str(self.b))
        self.manager.set_default("known-good")
        entry = self.manager.state()["entries"]["b" * 32]
        self.manager.files(entry)["beaglev_fire-nixos.itb"].write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.manager.set_default("b" * 32)
        self.assertEqual(self.manager.state()["default"], "a" * 32)

    def test_bootspec_rejects_wrong_identity_and_secrets(self):
        path = self.b / "boot.json"
        original = m.read_json(path)
        for change in ("system", "secrets", "specialisations", "init"):
            data = copy.deepcopy(original)
            if change == "system": data["org.nixos.bootspec.v1"]["system"] = "x86_64-linux"
            if change == "secrets": data["org.nixos.bootspec.v1"]["initrdSecrets"] = "/secret"
            if change == "specialisations": data["org.nixos.specialisation.v1"] = {"other": {}}
            if change == "init": data["org.nixos.bootspec.v1"]["kernelParams"] = ["root=fstab init=/bad"]
            m.json_write(path, data)
            with self.assertRaises(ValueError): self.manager.bootspec(str(self.b))
        m.json_write(path, original)

    def test_bootstrap_memory_and_path_checks(self):
        self.install_initial()
        entry = self.manager.state()["entries"]["a" * 32]
        manifest = self.manager.verify(entry)
        for address in ("0x80200000", "0x8b000000", "0x1000"):
            self.manager.layout = {**self.layout, "bootstrapAddress": address}
            with self.assertRaises(ValueError): self.manager.memory(manifest)
        with self.assertRaises(ValueError): self.manager.path("../boot.scr")
        with self.assertRaises(ValueError): script_bytes("root=fstab", "../evil", 1024)

    def test_bootstrap_default_override_and_recovery(self):
        self.install_initial()
        self.manager.install(str(self.b))
        bootstrap = self.base / "bootstrap.cmd"
        bootstrap.write_text(self.manager.bootstrap())
        selection = self.base / "selection.cmd"
        selection.write_bytes((self.fat / "nixos/selection.scr").read_bytes()[72:])
        harness = ROOT / "tests/bootstrap-harness.sh"
        for choice, failure, expected in (("", "none", "b" * 32), ("known-good", "none", "a" * 32),
                                          ("a" * 32, "none", "a" * 32), ("", "generation", "recovery"),
                                          ("", "selection", "recovery")):
            result = subprocess.run(["bash", str(harness), str(bootstrap), str(selection), choice, failure],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("BOOT " + expected, result.stdout)
        for choice, failure in (("unknown", "none"), ("../boot.scr", "none"), ("", "address"), ("", "all")):
            result = subprocess.run(["bash", str(harness), str(bootstrap), str(selection), choice, failure],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("BOOT ", result.stdout)
            self.assertNotIn("UNEXPECTED_RESET", result.stdout)

    def test_retirement_interruption_retains_gc_root(self):
        self.install_initial()
        self.manager.install(str(self.b))
        self.confirm(self.b)
        original = Path.unlink
        victim = self.generation(self.a)

        def interrupted(path, *a, **kw):
            if path == victim: raise OSError("interrupted removal")
            return original(path, *a, **kw)
        with patch.object(Path, "unlink", interrupted):
            with self.assertRaises(OSError): self.manager.install(str(self.c))
        self.assertTrue((self.manager.roots / ("a" * 32)).is_symlink())
        self.assertEqual(self.manager.state()["default"], "b" * 32)
        self.manager.resume()
        self.assertFalse((self.manager.roots / ("a" * 32)).exists())
        self.manager.verify(self.manager.state()["entries"]["b" * 32])

    def test_initial_install_does_not_replace_existing_bootstrap(self):
        path = self.fat / "boot.scr.uimg"
        path.write_bytes(b"another owner")
        with self.assertRaisesRegex(ValueError, "boot.scr.uimg differs"):
            self.install_initial()
        self.assertEqual(path.read_bytes(), b"another owner")

    def test_confirmation_rejects_live_switch_without_reboot(self):
        self.install_initial()
        self.manager.install(str(self.b))
        self.running.unlink()
        self.running.symlink_to(self.b)
        with self.assertRaisesRegex(ValueError, "reboot first"):
            self.manager.mark_good()

    @unittest.skipUnless(os.environ.get("BEAGLEV_TEST_FAT"), "requires a disposable mounted FAT image")
    def test_real_fat_filesystem(self):
        target = Path(os.environ["BEAGLEV_TEST_FAT"])
        if not target.is_mount() or any(target.iterdir()):
            self.fail("FAT integration target must be an empty mount")
        shutil.copytree(self.fat, target, dirs_exist_ok=True)
        self.fat = target
        self.config["firmwareMountPoint"] = str(target)
        self.manager = FixtureManager(self.config, self.base / "state", self.base / "roots",
                                      self.store, self.running, self.booted)
        m.Manager.mount(self.manager)
        self.install_initial()
        self.manager.install(str(self.b))
        self.confirm(self.b)
        self.manager.install(str(self.c))
        self.manager.set_default("known-good")
        self.assertEqual(set(self.manager.state()["entries"]), {"b" * 32, "c" * 32})
        self.manager.verify(self.manager.state()["entries"]["b" * 32])
        self.assertEqual(m.digest(self.fat / "boot.scr"), self.vendor_hash)

    def test_mount_checks_real_findmnt_response(self):
        good = {"target": str(self.fat), "fstype": "vfat", "uuid": "1234-abcd", "options": "rw,relatime"}
        for key, bad in (("target", "/"), ("fstype", "ext4"), ("uuid", "0000-0000"), ("options", "ro")):
            result = subprocess.CompletedProcess([], 0, json.dumps({"filesystems": [{**good, key: bad}]}))
            with patch.object(m, "command", return_value=result):
                with self.assertRaises(ValueError): m.Manager.mount(self.manager)
        result = subprocess.CompletedProcess([], 0, json.dumps({"filesystems": [good]}))
        with patch.object(m, "command", return_value=result): m.Manager.mount(self.manager)

    def test_changed_managed_files_are_not_deleted(self):
        self.install_initial()
        self.manager.install(str(self.b))
        self.confirm(self.b)
        changed = self.generation(self.a, "nixos_boot.cmd")
        changed.write_text("operator change")
        with self.assertRaisesRegex(ValueError, "modified managed artifact"):
            self.manager.install(str(self.c))
        self.assertTrue((self.manager.roots / ("a" * 32)).is_symlink())
        self.assertEqual(changed.read_text(), "operator change")


if __name__ == "__main__":
    unittest.main()
