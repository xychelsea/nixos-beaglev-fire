"""Install completed NixOS generations without evaluating Nix or changing firmware.

The root-filesystem journal is durable before publishing FAT selectors. Garbage
collection roots cover all installed, retired, and in-progress generations.
FAT is not a power-loss-atomic filesystem; independent recovery remains required.
"""
import argparse
from contextlib import contextmanager
import copy
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
# Installed package and source-tree layouts are both supported for tests.
sys.path.insert(0, str(HERE / "fit" if (HERE / "fit").exists() else HERE.parent / "fit-image"))
sys.path.insert(0, str(HERE))
from build import bootargs, build, compile_script, relative_path
from manifest import properties
from memory_layout import check, number, overlaps, region

VERSION = 1
OWNER = "beaglev-fire-boot-v1\n"
RESERVE = 4 * 1024 * 1024
SCRIPT_LIMIT = 65536
ID = re.compile(r"[0-9abcdfghijklmnpqrsvwxyz]{32}")
BUNDLE_FILES = {"beaglev_fire-nixos.itb", "nixos_boot.cmd", "nixos_boot.scr", "fit-info.txt"}


def command(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text())


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    with temporary.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def json_write(path, data):
    atomic(path, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode())


class Manager:
    def __init__(self, config, state_dir="/var/lib/beaglev-fire",
                 roots="/nix/var/nix/gcroots/beaglev-fire", store="/nix/store",
                 running="/run/current-system", booted="/run/booted-system"):
        self.config = config
        self.fat = Path(config["firmwareMountPoint"])
        self.home = Path(state_dir)
        self.roots = Path(roots)
        self.store = Path(store)
        self.running = Path(running)
        self.booted = Path(booted)
        self.layout = config["memoryLayout"]
        if (config.get("version") != VERSION or config["configurationLimit"] < 2
                or not re.fullmatch(r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}", config["firmwareUUID"])
                or not re.fullmatch(r"[0-9]+:[0-9]+", config["mmcBootPartition"])
                or not self.fat.is_absolute()):
            raise ValueError("Invalid lifecycle configuration")
        # Retention may change without changing boot addresses or ownership.
        identity = {k: v for k, v in config.items() if k != "configurationLimit"}
        self.identity = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    def state(self):
        path = self.home / "state.json"
        if not path.exists():
            return {"version": VERSION, "identity": self.identity,
                    "entries": {}, "retired": [], "default": None, "good": None}
        state = read_json(path)
        if state.get("version") != VERSION or state.get("identity") != self.identity:
            raise ValueError("State version or boot layout changed; explicit migration required")
        for key, entry in state["entries"].items():
            if self.system_id(entry["system"]) != key:
                raise ValueError("Invalid generation identity")
        return state

    def system_id(self, system):
        path = Path(system)
        key = path.name.split("-", 1)[0]
        if path.parent != self.store or not ID.fullmatch(key) or str(path) != system:
            raise ValueError("Expected a canonical Nix system store path")
        return key

    def validate_system(self, system):
        self.system_id(system)
        command("nix-store", "--check-validity", system)
        for name in ("init", "boot.json", "bin/switch-to-configuration"):
            if not (Path(system) / name).is_file():
                raise ValueError(f"Incomplete system: {name}")

    def store_file(self, name):
        path = Path(name).resolve(strict=True)
        if not path.is_relative_to(self.store) or not path.is_file():
            raise ValueError("Invalid store file")
        return path

    def bootspec(self, system):
        self.validate_system(system)
        document = read_json(self.store_file(Path(system) / "boot.json"))
        data = document.get("org.nixos.bootspec.v1")
        if not data or any(k.startswith("org.nixos.bootspec.") and k != "org.nixos.bootspec.v1" for k in document):
            raise ValueError("Unsupported Bootspec")
        if document.get("org.nixos.specialisation.v1") or data.get("initrdSecrets"):
            raise ValueError("Specialisations and initrd secrets are unsupported")
        if data["system"] != "riscv64-linux" or data["toplevel"] != system or data["init"] != system + "/init":
            raise ValueError("Bootspec system identity mismatch")
        extension = document.get("org.nixos.beaglev-fire.boot.v1")
        if extension is None:
            raise ValueError("Missing BeagleV Fire Bootspec extension")
        data = {**data, **extension}
        if type(data.get("gpioCompatibility", False)) is not bool:
            raise ValueError("Invalid GPIO compatibility setting in Bootspec")
        bootargs(system, data["kernelParams"])
        for key in ("kernel", "initrd", "devicetree"):
            self.store_file(data[key])
        if not re.fullmatch(r"[-a-zA-Z0-9._+]+", data["kernelRelease"]):
            raise ValueError("Invalid kernel release")
        return data

    def mount(self):
        result = command("findmnt", "--json", "--target", self.fat,
                         "--output", "TARGET,FSTYPE,UUID,OPTIONS", capture_output=True, text=True)
        mounts = json.loads(result.stdout)["filesystems"]
        if len(mounts) != 1:
            raise ValueError("Expected one firmware mount")
        mount = mounts[0]
        if (Path(mount["target"]) != self.fat or self.fat.resolve() != self.fat
                or mount["fstype"] != "vfat"
                or (mount.get("uuid") or "").lower() != self.config["firmwareUUID"].lower()
                or "ro" in mount["options"].split(",")):
            raise ValueError("Firmware is not the expected writable FAT mount")

    def protected(self, state):
        paths = {str(p.resolve()) for p in (self.running, self.booted) if p.exists()}
        return {key for key, item in state["entries"].items()
                if item["system"] in paths or key == state["good"]}

    def point(self, name):
        return str(name.resolve()) if name.exists() else None

    @contextmanager
    def lock(self):
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.home / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.mount()
            yield

    def own_namespace(self):
        root = self.fat / "nixos"
        marker = root / ".owner"
        if marker.exists():
            if marker.read_text() != OWNER:
                raise ValueError("Unrecognized firmware namespace owner")
        else:
            if root.exists() and any(root.iterdir()):
                raise ValueError("Refusing to claim existing firmware files")
            atomic(marker, OWNER.encode())

    def root(self, key, system):
        self.roots.mkdir(parents=True, exist_ok=True)
        path = self.roots / key
        if path.is_symlink() and str(path.resolve()) == system:
            return
        if path.exists() or path.is_symlink():
            raise ValueError("GC root collision")
        path.symlink_to(system)
        command("sync", "-f", self.roots)

    def path(self, relative):
        relative_path(relative)
        path = self.fat / relative
        if not path.resolve().is_relative_to(self.fat):
            raise ValueError("Artifact escapes firmware mount")
        return path

    def files(self, entry):
        directory = entry["directory"]
        key = self.system_id(entry["system"])
        if directory != f"nixos/generations/{key}":
            raise ValueError("Generation directory does not match its store identity")
        if entry.get("legacyFiles"):
            raise ValueError("Adopted pre-v1 generations are no longer supported; retire it with BSP v0.4.0-alpha.1 first")
        if entry["fit"] != directory + "/beaglev_fire-nixos.itb":
            raise ValueError("Unrecognized managed FIT location")
        return {name: self.path(entry["fit"] if name == "beaglev_fire-nixos.itb" else directory + "/" + name)
                for name in BUNDLE_FILES | {"manifest.json"}}

    def verify(self, entry):
        return self.verify_artifacts(entry["system"], self.files(entry))

    def verify_artifacts(self, system, files):
        manifest = read_json(files["manifest.json"])
        if manifest["system"] != system or set(manifest["files"]) != BUNDLE_FILES:
            raise ValueError("Manifest identity or file list mismatch")
        for name, info in manifest["files"].items():
            if files[name].stat().st_size != info["bytes"] or digest(files[name]) != info["sha256"]:
                raise ValueError(f"Artifact checksum mismatch: {name}")
        props = properties(files["beaglev_fire-nixos.itb"].read_bytes())
        if set(manifest["components"]) != {"kernel", "base_fdt", "initrd"}:
            raise ValueError("Unexpected FIT component list")
        data = self.bootspec(system)
        if manifest["bootargs"] != bootargs(system, data["kernelParams"]):
            raise ValueError("Manifest boot arguments differ from completed generation")
        for name, component in manifest["components"].items():
            offset, payload = props[(f"/images/{name}", "data")]
            if (offset != component["fitOffset"] or len(payload) != component["bytes"]
                    or hashlib.sha256(payload).hexdigest() != component["sha256"]
                    or hashlib.sha256(payload).digest() != props[(f"/images/{name}/hash-1", "value")][1]):
                raise ValueError("FIT component mismatch")
            load = props.get((f"/images/{name}", "load"))
            if (int.from_bytes(load[1], "big") if load else None) != component.get("load"):
                raise ValueError("FIT load address differs from manifest")
            expected = self.store_file(data[{"kernel": "kernel", "base_fdt": "devicetree", "initrd": "initrd"}[name]]).read_bytes()
            if (gzip.decompress(payload) if name == "kernel" else payload) != expected:
                raise ValueError("FIT payload differs from completed generation")
            if name == "kernel" and (len(expected) != component["uncompressedBytes"]
                    or struct.unpack_from("<Q", expected, 16)[0] != component["memoryBytes"]):
                raise ValueError("Kernel memory footprint differs from manifest")
        if manifest["bootargs"].split().count("init=" + system + "/init") != 1:
            raise ValueError("Wrong init argument")
        self.memory(manifest)
        return manifest

    def memory(self, manifest):
        # Bound all selector/recovery loads, not just this generation's script.
        bounded = copy.deepcopy(manifest)
        if bounded["files"]["nixos_boot.scr"]["bytes"] > SCRIPT_LIMIT:
            raise ValueError("Boot script exceeds reserved script buffer")
        bounded["files"]["nixos_boot.scr"]["bytes"] = SCRIPT_LIMIT
        ranges = check(bounded, self.layout)
        bootstrap = region("firmware bootstrap", self.layout["bootstrapAddress"], SCRIPT_LIMIT)
        if bootstrap[1] % 8:
            raise ValueError("Unaligned bootstrap address")
        banks = [region("RAM", r["start"], r["size"]) for r in self.layout["ram"]]
        if not any(b[1] <= bootstrap[1] and bootstrap[2] <= b[2] for b in banks):
            raise ValueError("Bootstrap outside RAM")
        reclaimable = set(self.layout.get("bootstrapReclaimableReservedNames", []))
        if not reclaimable <= {r["name"] for r in self.layout["reserved"]}:
            raise ValueError("Unknown bootstrap lifetime exception")
        # Only explicitly measured Linux-time reservations may overlap bootstrap:
        # it is no longer executed once bootm go hands control to Linux.
        reservations = [region(r["name"], r["start"], r["size"]) for r in self.layout["reserved"]
                        if r["name"] not in reclaimable]
        if any(overlaps(bootstrap, r) for r in reservations + ranges):
            raise ValueError("Bootstrap overlaps live payload or firmware")

    def settings_script(self):
        return (f"setenv nixos_fit_addr {number(self.layout['fitAddress']):#x}\n"
                f"setenv nixos_fdt_size {number(self.layout['fdtWorkspaceBytes']):#x}\n"
                f"setenv nixos_script_addr {number(self.layout['scriptAddress']):#x}\n"
                f"setenv nixos_bootpart {self.config['mmcBootPartition']}\n")

    def compiled(self, source):
        with tempfile.TemporaryDirectory(dir=self.home, prefix="script-") as temporary:
            path = Path(temporary) / "script.scr"
            compile_script(source.encode(), path)
            data = path.read_bytes()
        if len(data) > SCRIPT_LIMIT:
            raise ValueError("Selector exceeds script buffer")
        return data

    def bootstrap(self):
        address = number(self.layout["bootstrapAddress"])
        return self.settings_script() + f'''# Disable unsafe automatic distro fallbacks in this RAM-only session.
setenv boot_a_script 'false'
setenv scan_dev_for_scripts 'false'
setenv scan_dev_for_extlinux 'false'
setenv scan_dev_for_efi 'false'
setenv bootcmd_dhcp 'false'
if test "${{scriptaddr}}" != "{address:#x}"; then
  echo Unexpected bootstrap address; exit 1
fi
setenv nixos_default
setenv nixos_good
setenv nixos_entries
if load mmc ${{nixos_bootpart}} ${{nixos_script_addr}} nixos/selection.scr 0x10000 && source ${{nixos_script_addr}}; then
  if test -z "${{nixos_generation}}"; then setenv nixos_selected ${{nixos_default}}; else setenv nixos_selected ${{nixos_generation}}; fi
  if test "${{nixos_selected}}" = known-good; then setenv nixos_selected ${{nixos_good}}; fi
  setenv nixos_allowed no
  for nixos_entry in ${{nixos_entries}}; do
    if test "${{nixos_selected}}" = "${{nixos_entry}}"; then setenv nixos_allowed yes; fi
  done
  if test "${{nixos_allowed}}" != yes; then echo Unknown NixOS generation; exit 1; fi
  echo Booting NixOS ${{nixos_selected}}
  if load mmc ${{nixos_bootpart}} ${{nixos_script_addr}} nixos/generations/${{nixos_selected}}/nixos_boot.scr 0x10000; then source ${{nixos_script_addr}}; fi
  echo Selected generation failed before Linux; trying confirmed recovery
else
  echo Selection metadata unavailable; trying confirmed recovery
fi
if load mmc ${{nixos_bootpart}} ${{nixos_script_addr}} nixos/recovery.scr 0x10000; then source ${{nixos_script_addr}}; fi
echo NixOS recovery failed; use serial or HSS recovery
exit 1
'''

    @staticmethod
    def selection_script(state):
        return (f"setenv nixos_default {state['default']}\n"
                f"setenv nixos_good {state['good'] or ''}\n"
                f"setenv nixos_entries '{' '.join(sorted(state['entries']))}'\n")

    def recovery_script(self, entry):
        return self.settings_script() + self.files(entry)["nixos_boot.cmd"].read_text()

    def publish(self, desired):
        initial = desired["good"] is None and len(desired["entries"]) == 1 and not desired["retired"]
        if (not initial and desired["good"] not in desired["entries"]) or desired["default"] not in desired["entries"]:
            raise ValueError("Missing default or confirmed generation")
        for key, entry in desired["entries"].items():
            self.verify(entry)
            self.root(key, entry["system"])
        # Recovery has no dependency on selection.scr or the new default.
        recovery_path = self.fat / "nixos/recovery.scr"
        if initial:
            if recovery_path.exists():
                raise ValueError("Unconfirmed installation must not have a recovery script")
        else:
            recovery_data = self.compiled(self.recovery_script(desired["entries"][desired["good"]]))
            if not recovery_path.exists() or recovery_path.read_bytes() != recovery_data:
                atomic(recovery_path, recovery_data)
        atomic(self.fat / "nixos/selection.scr", self.compiled(self.selection_script(desired)))
        command("sync", "-f", self.fat)
        json_write(self.home / "state.json", desired)

    def commit(self, desired):
        json_write(self.home / "transaction.json", desired)
        self.publish(desired)
        (self.home / "transaction.json").unlink()

    def ensure_bootstrap(self):
        path = self.fat / "boot.scr.uimg"
        data = self.compiled(self.bootstrap())
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError("Existing boot.scr.uimg differs; explicit bootstrap migration required")
        else:
            atomic(path, data)
            command("sync", "-f", self.fat)

    def resume(self):
        transaction = self.home / "transaction.json"
        if transaction.exists():
            desired = read_json(transaction)
            if desired.get("version") != VERSION or desired.get("identity") != self.identity:
                raise ValueError("Cannot resume incompatible installation journal")
            self.publish(desired)
            transaction.unlink()
        state = self.state()
        pending = self.home / "pending.json"
        if pending.exists():
            item = read_json(pending)
            key = self.system_id(item["system"])
            if key not in state["entries"]:
                if item["system"] in {self.point(self.running), self.point(self.booted)}:
                    raise ValueError("Unpublished generation is running; manual reconciliation required")
                # Only paths recorded before staging are eligible for cleanup.
                for relative in (f"nixos/generations/.staging-{key}", f"nixos/generations/{key}"):
                    directory = self.path(relative)
                    if directory.exists():
                        for child in directory.iterdir():
                            if child.name not in BUNDLE_FILES | {"manifest.json"} or not child.is_file():
                                raise ValueError("Unexpected file in interrupted staging directory")
                        for child in directory.iterdir():
                            child.unlink()
                        directory.rmdir()
                (self.roots / key).unlink(missing_ok=True)
            pending.unlink()
        self.collect_retired(state)
        return self.state()

    def collect_retired(self, state):
        for entry in list(state["retired"]):
            if entry["system"] in {self.point(self.running), self.point(self.booted)}:
                raise ValueError("Retired generation is running; refusing cleanup")
            paths = self.files(entry)
            for name, path in paths.items():
                if path.exists():
                    expected = entry["owned"][name]
                    if digest(path) != expected:
                        raise ValueError("Refusing to delete a modified managed artifact")
                    path.unlink()
            directory = self.path(entry["directory"])
            if directory.exists():
                directory.rmdir()  # Refuse unexpected files; never recursive deletion.
            command("sync", "-f", self.fat)
            key = self.system_id(entry["system"])
            (self.roots / key).unlink(missing_ok=True)
            state["retired"].remove(entry)
            json_write(self.home / "state.json", state)

    def retire(self, state, key):
        if key in self.protected(state):
            raise ValueError("Cannot retire a running or confirmed generation")
        desired = copy.deepcopy(state)
        desired["retired"].append(desired["entries"].pop(key))
        if desired["default"] == key:
            desired["default"] = desired["good"]
        self.commit(desired)
        self.collect_retired(desired)
        return self.state()

    def available(self):
        stat = os.statvfs(self.fat)
        return stat.f_bavail * stat.f_frsize

    def ensure_space(self, state, candidate, *, allow_retirement=True):
        stat = os.statvfs(self.fat)
        unit = stat.f_frsize
        size = sum(((p.stat().st_size + unit - 1) // unit) * unit
                   for p in candidate.iterdir())
        required = size + RESERVE + 4 * SCRIPT_LIMIT
        while (self.available() < required
               or len(state["entries"]) + 1 > self.config["configurationLimit"]):
            if not allow_retirement:
                raise ValueError("Staging would evict a generation or exceed available boot space")
            protected = self.protected(state)
            victims = sorted((k for k in state["entries"] if k not in protected),
                             key=lambda k: state["entries"][k]["created"])
            if not victims:
                raise ValueError("Insufficient boot space/retention slots; confirm the booted generation or remove other files explicitly. Protected generations were preserved.")
            state = self.retire(state, victims[0])
        return state

    def stage(self, state, system, candidate, fit, confirmed=True, *, select=True):
        key = self.system_id(system)
        directory = f"nixos/generations/{key}"
        final = self.path(directory)
        if final.exists():
            raise ValueError("Unregistered generation directory already exists")
        json_write(self.home / "pending.json", {"system": system})
        self.root(key, system)
        staging = self.path(f"nixos/generations/.staging-{key}")
        staging.mkdir(parents=True)
        for source in candidate.iterdir():
            with source.open("rb") as src, (staging / source.name).open("wb") as dst:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            if digest(source) != digest(staging / source.name):
                raise ValueError("FAT read-back verification failed")
        os.rename(staging, final)
        command("sync", "-f", self.fat)
        entry = {"system": system, "directory": directory, "fit": fit, "created": time.time_ns()}
        entry["owned"] = {name: digest(path) for name, path in self.files(entry).items()}
        self.verify(entry)
        desired = copy.deepcopy(state)
        desired["entries"][key] = entry
        if select:
            desired["default"] = key
        if desired["good"] is None and confirmed:
            desired["good"] = key
        self.commit(desired)
        (self.home / "pending.json").unlink()
        return desired

    def install(self, system, *, select=True):
        with self.lock():
            state = self.resume()
            if not state["good"]:
                raise ValueError("First confirm the booted installation with mark-good")
            self.own_namespace()
            self.ensure_bootstrap()
            data = self.bootspec(system)
            key = self.system_id(system)
            if key in state["entries"]:
                self.verify(state["entries"][key])
                if not select:
                    return
                state["default"] = key
                self.commit(state)
                return
            fit = f"nixos/generations/{key}/beaglev_fire-nixos.itb"
            # Recovery may remove both paths once pending.json exists.
            for name in (key, f".staging-{key}"):
                if self.path(f"nixos/generations/{name}").exists():
                    raise ValueError("Unregistered generation directory already exists")
            json_write(self.home / "pending.json", {"system": system})
            self.root(key, system)
            with tempfile.TemporaryDirectory(dir=self.home, prefix="candidate-") as temporary:
                candidate = Path(temporary) / "bundle"
                manifest = build(candidate, system, data["kernel"], data["initrd"], data["devicetree"],
                                 data["kernelRelease"], data["kernelParams"], fit,
                                 data.get("gpioCompatibility", False))
                self.memory(manifest)
                if select:
                    state = self.ensure_space(state, candidate)
                else:
                    try:
                        self.ensure_space(state, candidate, allow_retirement=False)
                    except ValueError:
                        self.resume()
                        raise
                self.stage(state, system, candidate, fit, select=select)

    def set_default(self, key):
        with self.lock():
            state = self.resume()
            key = state["good"] if key == "known-good" else key
            if key not in state["entries"]:
                raise ValueError("Unknown retained generation")
            self.verify(state["entries"][key])
            state["default"] = key
            self.commit(state)

    def mark_good(self):
        with self.lock():
            state = self.resume()
            system = self.point(self.booted)
            if system is None or self.point(self.running) != system:
                raise ValueError("Running system must match the booted generation; reboot first")
            key = self.system_id(system)
            if key not in state["entries"]:
                raise ValueError("Booted generation is not retained")
            manifest = self.verify(state["entries"][key])
            if Path("/proc/cmdline").read_text().split() != manifest["bootargs"].split():
                raise ValueError("Boot command line differs from manifest")
            if os.uname().release != manifest["kernelRelease"]:
                raise ValueError("Running kernel differs from manifest")
            self.validate_system(system)
            command("systemctl", "is-system-running")
            state["good"] = key
            self.commit(state)

    def status(self):
        state = self.state()
        profiles = {}
        # On real Nix installations profiles is /nix/var/nix/profiles.
        directory = Path("/nix/var/nix/profiles")
        for path in directory.glob("system-*-link"):
            profiles.setdefault(str(path.resolve()), []).append(path.name)
        state["running"] = self.point(self.running)
        state["booted"] = self.point(self.booted)
        state["profile"] = self.point(directory / "system")
        state["defaultSystem"] = state["entries"].get(state["default"], {}).get("system")
        state["profileMatchesDefault"] = state["profile"] == state["defaultSystem"]
        state["transactionPending"] = (self.home / "transaction.json").exists() or (self.home / "pending.json").exists()
        state["confirmationRequired"] = bool(state["entries"]) and state["good"] is None
        for entry in state["entries"].values():
            entry["profiles"] = profiles.get(entry["system"], [])
        print(json.dumps(state, indent=2, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("install").add_argument("system")
    commands.add_parser("stage", help="retain a trial without selecting or evicting generations").add_argument("system")
    commands.add_parser("set-default").add_argument("generation")
    for name in ("mark-good", "status"):
        commands.add_parser(name)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run with sudo; credentials and firmware remain root-owned")
    try:
        manager = Manager(read_json(args.config))
        if args.action in ("install", "stage"):
            manager.install(str(Path(args.system).resolve(strict=True)), select=args.action == "install")
        elif args.action == "set-default":
            manager.set_default(args.generation)
        elif args.action == "mark-good":
            manager.mark_good()
        else:
            manager.status()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"beaglev-fire-boot: {error}", file=sys.stderr)
        print("Boot selection may differ from the NixOS profile after a failed rebuild; inspect status before rebooting.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
