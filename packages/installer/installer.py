"""Host installer for an explicitly identified HSS-exported eMMC."""
import argparse
from contextlib import contextmanager, ExitStack, nullcontext
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

from storage import Storage, checksum, mounted, output, probe, read_json, run, save, tree_hashes, write_sums
from offline import OfflineManager, target_path
from manager import Manager, BUNDLE_FILES, OWNER
import export_system
import initialize

VERSION = 1
MIB = 1024 * 1024


def validate_spec(spec):
    if spec["version"] != VERSION or spec["platform"] != "riscv64-linux" or spec["encrypted"] or spec["swap"]:
        raise ValueError("Unsupported installation specification")
    settings = spec["bootSettings"]
    Manager(settings).system_id(spec["system"])
    if settings["firmwareMountPoint"] != "/boot/firmware":
        raise ValueError("Installer v1 uses /boot/firmware")
    fs = spec["fileSystems"]
    profile = fs["/"]["fsType"]
    expected = {"/", "/boot/firmware"} | ({"/nix", "/home"} if profile == "btrfs" else set())
    if profile not in ("ext4", "btrfs") or set(fs) != expected:
        raise ValueError("Only the ext4 and Btrfs reference mount layouts are supported")
    for mount, subvol in [("/", "@root"), ("/nix", "@nix"), ("/home", "@home")]:
        if mount not in fs:
            continue
        item = fs[mount]
        if item["device"] != "/dev/disk/by-label/nixos" or item["fsType"] != profile:
            raise ValueError("Reference root mounts must use the nixos filesystem label")
        options = set(item["options"])
        if profile == "btrfs":
            required = {"subvol=" + subvol, "noatime", "compress=zstd:3"}
            if not required <= options or options - required - {"defaults", "x-initrd.mount"}:
                raise ValueError("Unsupported Btrfs mount options")
            if mount != "/" and not item["neededForBoot"]:
                raise ValueError("Nix and home must mount before activation")
        elif options - {"defaults", "noatime", "x-initrd.mount"}:
            raise ValueError("Unsupported ext4 mount options")
    fat = fs["/boot/firmware"]
    if (fat["fsType"] != "vfat" or fat["device"].lower() != "/dev/disk/by-uuid/" + settings["firmwareUUID"].lower()
            or set(fat["options"]) - {"defaults", "umask=0077"} or "umask=0077" not in fat["options"]):
        raise ValueError("FAT mount must match the bootloader UUID and use umask=0077")
    credentials = spec["credentials"]
    password = credentials["passwordFile"]
    if (credentials["user"] != "nixos" or not credentials["sshKeysConfigured"]
            or not isinstance(password, str) or not password.startswith("/var/lib/nixos/secrets/")
            or ".." in Path(password).parts or Path(password).name in ("", ".")):
        raise ValueError("Configure nixos SSH keys and a password file below /var/lib/nixos/secrets before export")
    return profile


def export_bundle(spec_path, destination):
    spec = read_json(spec_path)
    validate_spec(spec)
    manager = Manager(spec["bootSettings"])
    manager.bootspec(spec["system"])
    fit = Path(spec["fit"])
    manifest = read_json(fit / "manifest.json")
    if manifest["system"] != spec["system"] or set(manifest["files"]) != BUNDLE_FILES:
        raise ValueError("FIT does not match the completed system")
    manager.memory(manifest)
    manager.verify_artifacts(spec["system"], {name: fit / name for name in BUNDLE_FILES | {"manifest.json"}})
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    save(destination / "spec.json", spec)
    shutil.copytree(fit, destination / "fit", symlinks=False)
    closure = export_system.export_closure(spec["system"], destination / "system.closure")
    files = tree_hashes(destination)
    save(destination / "bundle.json", {"version": VERSION, "files": files,
                                      "system": spec["system"], "closurePaths": closure})
    write_sums(destination, {**files, "bundle.json": checksum(destination / "bundle.json")})
    verify_bundle(destination)
    print(f"Exported installation bundle: {destination}")


def verify_bundle(directory):
    directory = Path(directory).resolve(strict=True)
    record = read_json(directory / "bundle.json")
    if record["version"] != VERSION:
        raise ValueError("Unsupported bundle version")
    required = {"spec.json", "system.closure", "fit/manifest.json"} | {"fit/" + f for f in BUNDLE_FILES}
    if set(record["files"]) != required:
        raise ValueError("Unexpected bundle file list")
    observed = tree_hashes(directory)
    if set(observed) != required | {"bundle.json", "SHA256SUMS"}:
        raise ValueError("Unexpected files in bundle")
    if any(observed[name] != value for name, value in record["files"].items()):
        raise ValueError("Bundle checksum mismatch")
    spec = read_json(directory / "spec.json")
    validate_spec(spec)
    if record["system"] != spec["system"]:
        raise ValueError("Bundle system mismatch")
    manifest = read_json(directory / "fit/manifest.json")
    if manifest["system"] != spec["system"] or set(manifest["files"]) != BUNDLE_FILES:
        raise ValueError("FIT manifest identity mismatch")
    for name, info in manifest["files"].items():
        path = directory / "fit" / name
        if checksum(path) != info["sha256"] or path.stat().st_size != info["bytes"]:
            raise ValueError("FIT bundle checksum mismatch")
    Manager(spec["bootSettings"]).memory(manifest)
    return spec, checksum(directory / "bundle.json")


def password_file(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError("Password hash must be a private regular file (0600)")
    data = path.read_bytes()
    if not re.fullmatch(rb"\$[A-Za-z0-9][^\s:]{10,2048}\n?", data):
        raise ValueError("Expected one password hash, not a plaintext password")
    return path


def safe_directory(root, relative):
    root = Path(root)
    for part in Path(relative).parts:
        if part in ("", ".", "..", "/"):
            raise ValueError("Invalid target directory")
        root = root / part
        if root.is_symlink():
            raise ValueError("Refusing a target directory symlink")
        root.mkdir(exist_ok=True)
    return root


@contextmanager
def root_mount(storage, profile, *, readonly=False):
    options = "ro,noload" if readonly and profile == "ext4" else "noatime"
    if profile == "btrfs":
        options = "subvol=@root," + ("ro,rescue=nologreplay" if readonly else "noatime,compress=zstd:3")
    with mounted(storage.nodes[storage.root_uuid], profile, options) as root, ExitStack() as stack:
        if profile == "btrfs":
            for name in ("nix", "home"):
                target = root / name
                if not readonly:
                    safe_directory(root, name)
                if target.is_symlink() or not target.is_dir():
                    raise ValueError("Invalid subvolume mount directory")
                opts = f"subvol=@{name}," + ("ro,rescue=nologreplay" if readonly else "noatime,compress=zstd:3")
                stack.enter_context(mounted(storage.nodes[storage.root_uuid], "btrfs", opts, target))
        yield root


def audit_fat(storage, settings):
    """Prove ownership from the old target, not the host's store."""
    with mounted(storage.nodes[storage.fat_uuid], "vfat", "ro") as fat:
        files = tree_hashes(fat)
        if "nixos/.owner" not in files:
            reserved = ("nixos", "boot.scr.uimg", "beaglev_fire-nixos.itb", "manifest.json", "nixos_boot.scr", "nixos_boot.cmd")
            if any((fat / name).exists() for name in reserved):
                raise ValueError("Unknown boot ownership; reconcile existing NixOS files explicitly")
            return {"managed": {}, "preserved": files}
        profile = probe(storage.nodes[storage.root_uuid], "TYPE")
        if profile not in ("ext4", "btrfs"):
            raise ValueError("Cannot audit the old managed root filesystem")
        with root_mount(storage, profile, readonly=True) as root:
            manager = OfflineManager(settings, root, read_only=True)
            manager.fat = fat
            state = manager.state()
            if not state["entries"] or state["retired"] or any((manager.home / name).exists() for name in ("pending.json", "transaction.json")):
                raise ValueError("Old lifecycle transaction must be reconciled before replacement")
            if (fat / "nixos/.owner").read_text() != OWNER:
                raise ValueError("Unknown FAT namespace owner")
            owned = {"nixos/.owner": files["nixos/.owner"]}
            for entry in state["entries"].values():
                manager.verify(entry)
                for name, path in manager.files(entry).items():
                    relative = str(path.relative_to(fat))
                    if files[relative] != entry["owned"][name]:
                        raise ValueError("Modified managed boot file")
                    owned[relative] = files[relative]
            with tempfile.TemporaryDirectory() as temporary:
                manager.home = Path(temporary)
                scripts = {
                    "boot.scr.uimg": manager.bootstrap(),
                    "nixos/selection.scr": manager.selection_script(state),
                }
                if state["good"]:
                    scripts["nixos/recovery.scr"] = manager.recovery_script(state["entries"][state["good"]])
                for name, source in scripts.items():
                    if (fat / name).read_bytes() != manager.compiled(source):
                        raise ValueError("Modified selector, recovery script, or bootstrap")
                    owned[name] = files[name]
            if any(n.startswith("nixos/") and n not in owned for n in files):
                raise ValueError("Foreign files in the managed boot namespace")
            allowed_dirs = {str(parent) for name in owned for parent in Path(name).parents if str(parent) != '.'}
            if any(str(path.relative_to(fat)) not in allowed_dirs for path in (fat / 'nixos').rglob('*') if path.is_dir()):
                raise ValueError("Foreign directories in the managed boot namespace")
            return {"managed": owned, "preserved": {n: h for n, h in files.items() if n not in owned}, "oldState": state}


@contextmanager
def trusted_source(spec, bundle):
    """Import and validate before writes; protect source paths from host GC."""
    with tempfile.TemporaryDirectory(prefix="beaglev-source-") as temporary:
        with (Path(bundle) / "system.closure").open("rb") as stream:
            run("nix-store", "--import", stdin=stream, stdout=subprocess.DEVNULL)
        run("nix-store", "--realise", spec["system"], "--add-root", Path(temporary) / "system", "--indirect", stdout=subprocess.DEVNULL)
        manager = Manager(spec["bootSettings"])
        manager.verify_artifacts(spec["system"], {name: Path(bundle) / 'fit' / name for name in BUNDLE_FILES | {"manifest.json"}})
        yield


def make_plan(storage, bundle, backup, destination, *, reuse_backup=False, initialized=None):
    spec, bundle_hash = verify_bundle(bundle)
    if initialized:
        if backup or reuse_backup:
            raise ValueError("Initialization receipt and backup are separate installation modes")
        record = initialize.validate_receipt(storage, initialized, pristine=True)
    else:
        record = storage.validate_backup(backup, current=not reuse_backup)
    if not initialized and probe(storage.nodes[storage.root_uuid], "TYPE") not in ("ext4", "btrfs"):
        raise ValueError("Select the existing ext4 or Btrfs root partition, not the boot payload")
    if storage.record["firmwareUUID"].lower() != spec["bootSettings"]["firmwareUUID"].lower():
        raise ValueError("Bundle FAT UUID does not match this board")
    ownership = audit_fat(storage, spec["bootSettings"])
    if {**ownership["managed"], **ownership["preserved"]} != record["fatFiles"]:
        raise ValueError("FAT differs from the verified backup")
    with trusted_source(spec, bundle):
        info = json.loads(output("nix", "path-info", "--json", "--closure-size", spec["system"]))
    item = info[0] if isinstance(info, list) else info[spec["system"]]
    closure_bytes = item["closureSize"]
    if storage.region(storage.root_uuid)[0] <= storage.region(storage.fat_uuid)[0]:
        raise ValueError("The supported layout has the root partition after the FAT partition")
    if storage.region(storage.root_uuid)[1] < closure_bytes + 512 * MIB:
        raise ValueError("Insufficient target root capacity")
    with mounted(storage.nodes[storage.fat_uuid], "vfat", "ro") as fat:
        stat = os.statvfs(fat)
        available = stat.f_bavail * stat.f_frsize
        reclaimed = sum(((fat / n).stat().st_size + stat.f_frsize - 1) // stat.f_frsize * stat.f_frsize for n in ownership["managed"])
        required = sum((Path(bundle) / 'fit' / n).stat().st_size for n in BUNDLE_FILES | {"manifest.json"}) + 8 * MIB
        if available + reclaimed < required:
            raise ValueError("Insufficient FAT space without deleting preserved files")
    plan = {"version": VERSION, "device": str(storage.device), "identity": storage.record,
            "bundle": str(Path(bundle).resolve()), "bundleSha256": bundle_hash,
            "backup": str(Path(backup).resolve()) if backup else None,
            "backupSha256": checksum(Path(backup) / "backup.json") if backup else None,
            "reuseBackup": reuse_backup,
            "profile": validate_spec(spec), "newRootUUID": str(uuid.uuid4()), "ownership": ownership,
            "erases": "Only the selected root filesystem; verified BSP-owned boot files are replaced",
            "preserves": "GPT, other partitions, vendor FAT files, and eMMC boot0/boot1"}
    if initialized:
        plan["initialized"] = str(Path(initialized).resolve())
        plan["initializedSha256"] = checksum(initialized)
    destination = Path(destination)
    if destination.exists():
        raise ValueError("Use a new plan filename")
    save(destination, plan)
    print(json.dumps(plan, indent=2))
    return plan


class Installation:
    def __init__(self, plan_path, *, test_image=False):
        self.path = Path(plan_path).resolve(strict=True)
        self.plan = read_json(self.path)
        p = self.plan
        if p["version"] != VERSION or p["identity"]["testOnly"] != test_image:
            raise ValueError("Unsupported plan or test-only device")
        if not isinstance(p.get("reuseBackup", False), bool):
            raise ValueError("Invalid backup reuse setting")
        self.storage = Storage(p["device"], p["identity"]["rootPartuuid"], p["identity"]["firmwarePartuuid"], test_image=test_image)
        self.bundle = Path(p["bundle"])
        self.spec, bundle_hash = verify_bundle(self.bundle)
        if bundle_hash != p["bundleSha256"]:
            raise ValueError("Plan inputs have changed")
        if p.get("initialized"):
            if p.get("backup") or p.get("reuseBackup") or checksum(p["initialized"]) != p["initializedSha256"]:
                raise ValueError("Initialization receipt changed or conflicting backup mode")
            backup = read_json(p["initialized"])
        else:
            if checksum(Path(p["backup"]) / "backup.json") != p["backupSha256"]:
                raise ValueError("Plan inputs have changed")
            backup = read_json(Path(p["backup"]) / "backup.json")
        if p["identity"] != backup["identity"] or p["profile"] != validate_spec(self.spec):
            raise ValueError("Plan does not match its backup or filesystem specification")
        if str(uuid.UUID(p["newRootUUID"])) != p["newRootUUID"]:
            raise ValueError("Invalid planned root UUID")
        self.journal_path = self.path.with_name(self.path.name + ".journal.json")

    def checkpoint(self, phase):
        self.journal["phase"] = phase
        save(self.journal_path, self.journal)

    def format_root(self):
        s, p = self.storage, self.plan
        root = s.nodes[s.root_uuid]
        self.checkpoint("formatting")
        if p["profile"] == "ext4":
            run("mkfs.ext4", "-F", "-E", "nodiscard", "-L", "nixos", "-U", p["newRootUUID"], root)
        else:
            run("mkfs.btrfs", "-f", "-K", "-L", "nixos", "-U", p["newRootUUID"], root)
            with mounted(root, "btrfs", "subvolid=5") as top:
                for name in ("@root", "@nix", "@home"):
                    run("btrfs", "subvolume", "create", top / name)
                    os.chmod(top / name, 0o755)
                for name in ("nix", "home"):
                    (top / "@root" / name).mkdir(mode=0o755)
        run("sync")
        self.checkpoint("formatted")

    def provision(self, root, password):
        for directory in ("etc/ssh", "var/lib/nixos/secrets", "boot/firmware"):
            safe_directory(root, directory)
        secret = root / self.spec["credentials"]["passwordFile"].lstrip("/")
        safe_directory(root, str(secret.parent.relative_to(root)))
        os.chmod(secret.parent, 0o700)
        if secret.is_symlink():
            raise ValueError("Invalid credential destination")
        run("install", "-m", "0600", password, secret)
        key = root / "etc/ssh/ssh_host_ed25519_key"
        if not key.exists():
            run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
        if key.is_symlink() or not key.is_file() or key.stat().st_mode & 0o077:
            raise ValueError("Invalid target host key")
        # Only the public host key leaves the target filesystem.
        self.journal["hostPublicKey"] = output("ssh-keygen", "-y", "-f", key).strip()
        print(output("ssh-keygen", "-lf", key).strip())

    def replace_boot(self, root):
        ownership = self.plan["ownership"]
        fat = root / "boot/firmware"
        for name, value in ownership["preserved"].items():
            if checksum(fat / name) != value:
                raise ValueError("Preserved FAT file changed")
        if self.journal["phase"] == "populated":
            observed = tree_hashes(fat)
            if observed != {**ownership["managed"], **ownership["preserved"]}:
                raise ValueError("FAT changed before boot publication")
            self.checkpoint("removing-old-boot")
        if self.journal["phase"] == "removing-old-boot":
            for name, value in ownership["managed"].items():
                path = fat / name
                if path.exists():
                    if checksum(path) != value:
                        raise ValueError("Refusing to remove modified owned boot file")
                    path.unlink()
            namespace = fat / "nixos"
            if namespace.exists():
                owned_dirs = {parent for name in ownership['managed'] for parent in Path(name).parents if str(parent) != '.'}
                for directory in sorted(owned_dirs, key=lambda p: len(p.parts), reverse=True):
                    path = fat / directory
                    if path.exists():
                        path.rmdir()  # Any foreign file or directory prevents removal.
            run("sync", "-f", fat)
            self.checkpoint("initializing")
        OfflineManager(self.spec["bootSettings"], root).initialize(self.spec["system"], self.bundle / "fit")
        self.checkpoint("initialized")

    def verify_target(self, root, *, readonly=False):
        manager = OfflineManager(self.spec["bootSettings"], root, read_only=readonly)
        state = manager.state()
        key = manager.system_id(self.spec["system"])
        if set(state["entries"]) != {key} or state["default"] != key or state["good"] is not None:
            raise ValueError("Unexpected initial boot state")
        if any((manager.home / name).exists() for name in ("pending.json", "transaction.json")):
            raise ValueError("Unfinished boot publication")
        manager.verify(state["entries"][key])
        expected_files = set(self.plan["ownership"]["preserved"]) | {
            str(path.relative_to(manager.fat)) for path in manager.files(state["entries"][key]).values()
        } | {"nixos/.owner", "nixos/selection.scr", "boot.scr.uimg"}
        if set(tree_hashes(manager.fat)) != expected_files or (manager.fat / "nixos/.owner").read_text() != OWNER:
            raise ValueError("Unexpected files in the installed boot namespace")
        with tempfile.TemporaryDirectory() as temporary:
            manager.home = Path(temporary)
            if (manager.fat / "boot.scr.uimg").read_bytes() != manager.compiled(manager.bootstrap()):
                raise ValueError("Bootstrap verification failed")
            selection = manager.selection_script({"default": key, "good": None, "entries": {key: None}})
            if (manager.fat / "nixos/selection.scr").read_bytes() != manager.compiled(selection):
                raise ValueError("Selector verification failed")
        if (manager.fat / "nixos/recovery.scr").exists():
            raise ValueError("Unconfirmed generation has a recovery script")
        if os.readlink(manager.roots / key) != self.spec["system"]:
            raise ValueError("Target GC root mismatch")
        profile = target_path(root, "/nix/var/nix/profiles/system")
        if profile != root / self.spec["system"].lstrip("/"):
            raise ValueError("Target system profile mismatch")
        for name, value in self.plan["ownership"]["preserved"].items():
            if checksum(manager.fat / name) != value:
                raise ValueError("Vendor FAT checksum mismatch")
        uri = "local?root=" + str(root) + ("&read-only=true" if readonly else "")
        # The legacy --verify command takes a writable GC lock even for reads.
        run("nix", "--extra-experimental-features", "nix-command read-only-local-store",
            "store", "verify", "--store", uri, "--all", "--no-trust")
        return state

    def execute(self, password, confirm, *, resume=False, verify_only=False):
        p, s = self.plan, self.storage
        if confirm != p["identity"]["serial"]:
            raise ValueError("Confirmation must match the recorded device serial")
        if not verify_only:
            password = password_file(password)
        source = nullcontext() if verify_only else trusted_source(self.spec, self.bundle)
        with source, s.locked(), self.path.with_name(self.path.name + ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # The prepared phase checks the full device immediately before
            # formatting. Do not read the entire HSS device twice in one run.
            backup = (initialize.validate_receipt(s, p["initialized"]) if p.get("initialized")
                      else s.validate_backup(p["backup"]))
            if self.journal_path.exists():
                if not (resume or verify_only):
                    raise ValueError("Installation already started; use resume or verify")
                self.journal = read_json(self.journal_path)
                phases = {'prepared', 'formatting', 'formatted', 'populating', 'populated', 'removing-old-boot', 'initializing', 'initialized', 'complete'}
                if self.journal.get('version') != VERSION or self.journal.get('phase') not in phases:
                    raise ValueError("Invalid installation journal")
                if self.journal["planSha256"] != checksum(self.path):
                    raise ValueError("Installation plan changed")
                if self.journal["phase"] == "formatting":
                    raise ValueError("Formatting was interrupted; restore the backup or explicitly reinitialize before a new installation")
                if verify_only and self.journal["phase"] != "complete":
                    raise ValueError("Installation is not complete; use resume")
            else:
                if resume or verify_only:
                    raise ValueError("No installation journal")
                self.journal = {"version": VERSION, "planSha256": checksum(self.path), "phase": "prepared"}
                self.checkpoint("prepared")
            if self.journal["phase"] == "prepared":
                if p.get("initialized"):
                    initialize.validate_receipt(s, p["initialized"], pristine=True, install_plan=self.path)
                    initialize.claim_receipt(p["initialized"], self.path)
                else:
                    s.validate_backup(p["backup"], current=not p.get("reuseBackup", False))
                if audit_fat(s, self.spec["bootSettings"]) != p["ownership"]:
                    raise ValueError("Boot ownership differs from the reviewed plan")
                s.recheck(p["identity"])
                self.format_root()
            if probe(s.nodes[s.root_uuid], "UUID") != p["newRootUUID"] or probe(s.nodes[s.root_uuid], "TYPE") != p["profile"]:
                raise ValueError("Formatted root identity changed")
            with root_mount(s, p["profile"], readonly=verify_only) as root:
                if not verify_only and self.journal["phase"] in ("formatted", "populating"):
                    self.checkpoint("populating")
                    run("nixos-install", "--root", root, "--system", self.spec["system"],
                        "--no-bootloader", "--no-root-password", "--no-channel-copy")
                    self.provision(root, password)
                    self.checkpoint("populated")
                firmware = root / "boot/firmware" if verify_only else safe_directory(root, "boot/firmware")
                if firmware.is_symlink() or not firmware.is_dir():
                    raise ValueError("Invalid firmware mount directory")
                with mounted(s.nodes[s.fat_uuid], "vfat", "ro" if verify_only else "umask=0077", firmware):
                    if not verify_only and self.journal["phase"] != "complete":
                        self.replace_boot(root)
                    self.verify_target(root, readonly=verify_only)
                    if not verify_only:
                        secret = root / self.spec["credentials"]["passwordFile"].lstrip("/")
                        if checksum(secret) != checksum(password) or secret.stat().st_mode & 0o077:
                            raise ValueError("Credential provisioning verification failed")
            run("blockdev", "--flushbufs", s.device)
            s.recheck(p["identity"])
            if s.protected() != backup["protected"]:
                raise ValueError("Protected regions changed")
            if not verify_only:
                self.checkpoint("complete")
            print("Installation verified and unmounted. Boot normally, validate, then run beaglev-fire-boot mark-good.")
            print("SSH host public key: " + self.journal["hostPublicKey"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    export = commands.add_parser("export", help="Export a trusted completed system and matching FIT")
    export.add_argument("--spec", required=True)
    export.add_argument("--output", required=True)
    update = commands.add_parser("export-update", help="Export a completed lifecycle system for an existing installation")
    update.add_argument("--system", required=True)
    update.add_argument("--output", required=True)
    for action in ("inspect", "backup", "plan", "restore"):
        sub = commands.add_parser(action)
        sub.add_argument("--device", required=True)
        sub.add_argument("--root-partuuid", required=True)
        sub.add_argument("--firmware-partuuid", required=True)
        if action in ("backup", "plan"):
            sub.add_argument("--output", required=True)
        if action == "restore":
            sub.add_argument("--backup", required=True)
        if action == "plan":
            source = sub.add_mutually_exclusive_group(required=True)
            source.add_argument("--backup")
            source.add_argument("--initialized", help="Receipt from verified fresh initialization")
        if action == "plan":
            sub.add_argument("--bundle", required=True)
            sub.add_argument("--reuse-backup", action="store_true",
                             help="Use an existing verified recovery point even if root contents changed")
        if action == "restore":
            sub.add_argument("--confirm-device", required=True)
            sub.add_argument("--resume", action="store_true", help="Verify and skip partitions already restored")
    for action in ("install", "resume", "verify"):
        sub = commands.add_parser(action)
        sub.add_argument("--plan", required=True)
        sub.add_argument("--confirm-device", required=True)
        if action != "verify":
            sub.add_argument("--password-hash-file", required=True)
    for action in ("plan-initialize", "backup-disk", "restore-disk"):
        sub = commands.add_parser(action)
        sub.add_argument("--device", required=True)
        if action != "restore-disk":
            sub.add_argument("--output", required=True)
        if action == "plan-initialize":
            sub.add_argument("--firmware", required=True)
            sub.add_argument("--replace", action="store_true")
            policy = sub.add_mutually_exclusive_group()
            policy.add_argument("--backup")
            policy.add_argument("--discard-existing-data", action="store_true")
        if action == "restore-disk":
            sub.add_argument("--backup", required=True)
            sub.add_argument("--confirm-device", required=True)
            sub.add_argument("--resume", action="store_true")
    for action in ("initialize", "verify-initialization"):
        sub = commands.add_parser(action)
        sub.add_argument("--plan", required=True)
        sub.add_argument("--confirm-device", required=True)
        if action == "initialize":
            sub.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.action not in ("export", "export-update") and os.geteuid() != 0:
        os.execvp("sudo", ["sudo", "-n", "env", "PATH=" + os.environ["PATH"], sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]])
    os.umask(0o077)
    try:
        if args.action == "export":
            export_bundle(args.spec, args.output)
        elif args.action == "export-update":
            export_system.export_update(args.system, args.output)
        elif args.action in ("initialize", "verify-initialization"):
            initialize.Initialization(args.plan).execute(args.confirm_device,
                resume=getattr(args, "resume", False), verify_only=args.action == "verify-initialization")
        elif args.action in ("plan-initialize", "backup-disk", "restore-disk"):
            disk = initialize.Disk(args.device)
            with disk.locked():
                if args.action == "plan-initialize":
                    initialize.plan_initialize(disk, args.firmware, args.output,
                        replace=args.replace, backup=args.backup, discard=args.discard_existing_data)
                elif args.action == "backup-disk":
                    initialize.backup_disk(disk, args.output)
                else:
                    initialize.restore_disk(disk, args.backup, args.confirm_device, resume=args.resume)
        elif args.action in ("install", "resume", "verify"):
            Installation(args.plan).execute(getattr(args, "password_hash_file", None), args.confirm_device,
                                           resume=args.action == "resume", verify_only=args.action == "verify")
        else:
            storage = Storage(args.device, args.root_partuuid, args.firmware_partuuid)
            with storage.locked():
                if args.action == "inspect":
                    print(json.dumps(storage.inspect(), indent=2))
                elif args.action == "backup":
                    storage.backup(args.output)
                elif args.action == "plan":
                    make_plan(storage, args.bundle, args.backup, args.output, reuse_backup=args.reuse_backup, initialized=args.initialized)
                else:
                    storage.restore(args.backup, args.confirm_device, resume=args.resume)
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"beaglev-fire-installer: {error}\n")


if __name__ == "__main__":
    main()
