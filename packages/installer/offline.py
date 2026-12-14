"""Lifecycle initialization using native tools against a mounted target store."""
from collections import deque
from pathlib import Path
import os
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bootloader"))
from manager import Manager, BUNDLE_FILES, command, read_json
from build import compile_script, script_bytes
from manifest import make_manifest


def target_path(root, logical):
    """Resolve target-absolute symlinks without ever following host /nix links."""
    root = Path(root).resolve(strict=True)
    logical = Path(logical)
    if not logical.is_absolute():
        raise ValueError("Target paths must be absolute")
    todo = deque(logical.parts[1:])
    resolved = []
    links = 0
    while todo:
        part = todo.popleft()
        if part in ("", "."):
            continue
        if part == "..":
            if not resolved:
                raise ValueError("Target path escapes root")
            resolved.pop()
            continue
        current = root.joinpath(*resolved, part)
        if current.is_symlink():
            links += 1
            if links > 40:
                raise ValueError("Too many target symlinks")
            destination = Path(os.readlink(current))
            if destination.is_absolute():
                resolved = []
                todo.extendleft(reversed(destination.parts[1:]))
            else:
                todo.extendleft(reversed(destination.parts))
        else:
            resolved.append(part)
    return root.joinpath(*resolved)


class OfflineManager(Manager):
    def __init__(self, config, target, *, read_only=False):
        self.target = Path(target).resolve(strict=True)
        self.read_only = read_only
        if self.target == Path("/"):
            raise ValueError("Offline initialization cannot target the host root")
        super().__init__(config,
                         state_dir=self.target / "var/lib/beaglev-fire",
                         roots=self.target / "nix/var/nix/gcroots/beaglev-fire")
        self.fat = self.target / config["firmwareMountPoint"].lstrip("/")

    def point(self, name):
        # Host running/booted links never describe the offline board.
        return None

    def protected(self, state):
        return {state["good"]} if state["good"] else set(state["entries"])

    def store_file(self, name):
        if not Path(name).is_relative_to(self.store):
            raise ValueError("Expected a target store path")
        path = target_path(self.target, name)
        if not path.is_relative_to(self.target / "nix/store") or not path.is_file():
            raise ValueError("Missing or escaping target store file")
        return path

    def validate_system(self, system):
        self.system_id(system)
        uri = "local?root=" + str(self.target) + ("&read-only=true" if self.read_only else "")
        flags = ["--extra-experimental-features", "read-only-local-store"] if self.read_only else []
        command("nix-store", *flags, "--store", uri, "--check-validity", system)
        for name in ("init", "boot.json", "bin/switch-to-configuration"):
            self.store_file(Path(system) / name)

    def root(self, key, system):
        self.roots.mkdir(parents=True, exist_ok=True)
        path = self.roots / key
        if path.is_symlink() and os.readlink(path) == system:
            return
        if path.exists() or path.is_symlink():
            raise ValueError("Target GC root collision")
        path.symlink_to(system)
        command("sync", "-f", self.roots)

    def initialize(self, system, bundle):
        with self.lock():
            state = self.resume()
            key = self.system_id(system)
            if state["entries"]:
                if set(state["entries"]) != {key} or state["good"] is not None:
                    raise ValueError("Offline initialization requires a fresh installation")
                self.verify(state["entries"][key])
                self.ensure_bootstrap()
                return
            if (self.fat / "boot.scr.uimg").exists():
                raise ValueError("Refusing to replace an existing bootstrap")
            data = self.bootspec(system)
            original = read_json(Path(bundle) / "manifest.json")
            if original["system"] != system:
                raise ValueError("Bundle system does not match the target")
            self.own_namespace()
            with tempfile.TemporaryDirectory(dir=self.home, prefix="initial-") as temporary:
                candidate = Path(temporary)
                for name in BUNDLE_FILES:
                    shutil.copyfile(Path(bundle) / name, candidate / name)
                fit = f"nixos/generations/{key}/beaglev_fire-nixos.itb"
                script = script_bytes(original["bootargs"], fit, (candidate / "beaglev_fire-nixos.itb").stat().st_size,
                                      data.get("gpioCompatibility", False))
                (candidate / "nixos_boot.cmd").write_bytes(script)
                compile_script(script, candidate / "nixos_boot.scr")
                manifest = make_manifest(candidate, system, data["kernelRelease"],
                                         self.store_file(data["kernel"]), original["bootargs"])
                self.memory(manifest)
                state = self.ensure_space(state, candidate)
                self.stage(state, system, candidate, fit, confirmed=False)
            self.ensure_bootstrap()
