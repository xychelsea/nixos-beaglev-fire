"""Identified HSS storage, verified backups, and bounded partition restoration."""
from contextlib import contextmanager
import hashlib
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def output(*args):
    return run(*args, capture_output=True, text=True).stdout


def read_json(path):
    return json.loads(Path(path).read_text())


def save(path, value):
    path = Path(path)
    data = (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as stream:
        temporary = Path(stream.name)
        os.chmod(temporary, 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def checksum(path, offset=0, length=None):
    result = hashlib.sha256()
    with Path(path).open("rb") as source:
        source.seek(offset)
        while length is None or length:
            block = source.read(4 * 1024 * 1024 if length is None else min(length, 4 * 1024 * 1024))
            if not block:
                if length:
                    raise ValueError("Unexpected end of device or image")
                break
            result.update(block)
            if length is not None:
                length -= len(block)
    return result.hexdigest()


def write_sums(directory, hashes):
    """Write a sha256sum-compatible SHA256SUMS file for {name: hex digest}."""
    (Path(directory) / "SHA256SUMS").write_text("".join(f"{value}  {name}\n" for name, value in sorted(hashes.items())))


def copy_range(source, destination, offset, length, destination_offset=0):
    with Path(source).open("rb") as src, Path(destination).open("r+b", buffering=0) as dst:
        src.seek(offset)
        dst.seek(destination_offset)
        while length:
            block = src.read(min(length, 4 * 1024 * 1024))
            if not block:
                raise ValueError("Unexpected end of backup")
            pending = memoryview(block)
            while pending:
                written = dst.write(pending)
                if not written:
                    raise OSError("Short write while restoring partition")
                pending = pending[written:]
            length -= len(block)
        os.fsync(dst.fileno())


def probe(path, field):
    result = subprocess.run(["blkid", "-p", "-s", field, "-o", "value", str(path)],
                            capture_output=True, text=True)
    if result.returncode not in (0, 2):
        raise ValueError("Filesystem probing failed")
    return result.stdout.strip()


@contextmanager
def mounted(device, fs_type, options, mountpoint=None):
    # nixos-install requires traversable ancestors of its target root. A root
    # shell inside nix develop can inherit a private (0700) TMPDIR. Do not
    # weaken that directory: allocate mount points directly below /tmp instead.
    with tempfile.TemporaryDirectory(prefix="beaglev-mount-", dir="/tmp") as temporary:
        target = Path(mountpoint or temporary)
        run("mount", "-t", fs_type, "-o", options, device, target)
        try:
            yield target
        finally:
            run("umount", target)


def tree_hashes(directory):
    result = {}
    for path in sorted(Path(directory).rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Unexpected filesystem entry")
        if path.is_file():
            result[str(path.relative_to(directory))] = checksum(path)
    return result


class Storage:
    def __init__(self, device, root_partuuid, firmware_partuuid, *, test_image=False):
        self.device = Path(device)
        self.root_uuid = root_partuuid.lower()
        self.fat_uuid = firmware_partuuid.lower()
        self.test_image = test_image
        if self.root_uuid == self.fat_uuid:
            raise ValueError("Root and FAT must be different partitions")
        if not test_image and not str(self.device).startswith("/dev/disk/by-id/"):
            raise ValueError("Use an explicit /dev/disk/by-id device")

    @contextmanager
    def locked(self):
        with self.device.open("rb") as handle:
            if not stat.S_ISBLK(os.fstat(handle.fileno()).st_mode):
                raise ValueError("Expected a block device")
            # udev briefly locks newly discovered/repartitioned devices. Wait
            # for that work, but never wait indefinitely on another installer.
            deadline = time.monotonic() + 10
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise ValueError("Device is busy; retry after the other operation finishes") from None
                    time.sleep(0.05)
            self.locked_rdev = os.fstat(handle.fileno()).st_rdev
            try:
                yield
            finally:
                del self.locked_rdev

    def kernel_device(self):
        device = self.device.resolve(strict=True)
        info = device.stat()
        if not stat.S_ISBLK(info.st_mode):
            raise ValueError("Expected a block device")
        if hasattr(self, 'locked_rdev') and info.st_rdev != self.locked_rdev:
            raise ValueError("Device node changed while locked")
        return device

    def partition_table(self):
        # sfdisk derives partition paths from its input path. udev can only
        # publish by-id partition links after we release the whole-disk lock.
        return json.loads(output("sfdisk", "--json", self.kernel_device()))["partitiontable"]

    def inspect_device(self):
        device = self.kernel_device()
        raw = json.loads(output("lsblk", "--bytes", "--json", "--tree", "--output",
                                "NAME,PATH,TYPE,TRAN,SERIAL,SIZE,LOG-SEC,MOUNTPOINTS", device))
        if len(raw["blockdevices"]) != 1:
            raise ValueError("Ambiguous device")
        disk = raw["blockdevices"][0]
        if self.test_image:
            if disk["type"] != "loop":
                raise ValueError("Tests may only use loop devices")
            serial = output("losetup", "--noheadings", "--output", "BACK-FILE", device).strip()
        else:
            if disk["type"] != "disk" or disk["tran"] != "usb" or not disk.get("serial"):
                raise ValueError("Expected identified HSS USB storage")
            serial = disk["serial"]
        children = disk.get("children", [])
        if any(p.get("mountpoints") and any(p["mountpoints"]) for p in [disk, *children]):
            raise ValueError("Device partitions must all be unmounted")
        if any(p.get("children") or p["type"] != "part" for p in children):
            raise ValueError("Device has active holders or unsupported mappings")
        for path in [device, *(Path(p["path"]) for p in children)]:
            if any((Path('/sys/class/block') / path.name / 'holders').iterdir()):
                raise ValueError("Device has active holders")
        return disk, serial

    def inspect(self):
        disk, serial = self.inspect_device()
        table = self.partition_table()
        if table["label"] != "gpt" or table["unit"] != "sectors":
            raise ValueError("Only existing GPT layouts are supported")
        sector = table["sectorsize"]
        if sector != disk["log-sec"]:
            raise ValueError("Conflicting sector sizes")
        partitions = []
        self.nodes = {}
        for entry in table["partitions"]:
            item = {k: v for k, v in entry.items() if k != "node"}
            item["uuid"] = item["uuid"].lower()
            self.nodes[item["uuid"]] = Path(entry["node"])
            partitions.append(item)
        if len(partitions) != 3 or len(self.nodes) != 3 or not {self.root_uuid, self.fat_uuid} <= self.nodes.keys():
            raise ValueError("Expected explicit root and FAT partitions in a three-partition GPT")
        # No overlap, zero lengths, or out-of-device ranges are accepted.
        end = 0
        for part in sorted(partitions, key=lambda p: p["start"]):
            if part["start"] < end or part["size"] <= 0:
                raise ValueError("Invalid partition bounds")
            end = part["start"] + part["size"]
        if end * sector >= disk["size"]:
            raise ValueError("Partition extends beyond the GPT backup area")
        if probe(self.nodes[self.fat_uuid], "TYPE") != "vfat":
            raise ValueError("Firmware partition must already be FAT")
        self.record = {"serial": serial, "bytes": disk["size"], "sectorBytes": sector,
                       "gptId": table["id"], "partitions": partitions,
                       "rootPartuuid": self.root_uuid, "firmwarePartuuid": self.fat_uuid,
                       "firmwareUUID": probe(self.nodes[self.fat_uuid], "UUID"),
                       "testOnly": self.test_image}
        return self.record

    def recheck(self, expected):
        if self.inspect() != expected:
            raise ValueError("Device identity or partition layout changed")

    def region(self, uuid):
        part = next(p for p in self.record["partitions"] if p["uuid"] == uuid)
        sector = self.record["sectorBytes"]
        return part["start"] * sector, part["size"] * sector

    def protected(self, source=None):
        """Hash everything except the two explicitly writable partitions."""
        cursor = 0
        regions = []
        for start, length in sorted(self.region(u) for u in (self.root_uuid, self.fat_uuid)):
            if start > cursor:
                regions.append((cursor, start - cursor))
            cursor = start + length
        regions.append((cursor, self.record["bytes"] - cursor))
        return [{"offset": a, "bytes": b, "sha256": checksum(source or self.device, a, b)} for a, b in regions if b]

    def backup(self, directory):
        identity = self.inspect()
        directory = Path(directory).resolve()
        directory.mkdir(parents=True, exist_ok=False, mode=0o700)
        if shutil.disk_usage(directory).free < identity["bytes"] + 256 * 1024 * 1024:
            raise ValueError("Insufficient host backup space")
        image = directory / "emmc.img"
        with image.open("xb") as destination:
            os.chmod(image, 0o600)
            with self.device.open("rb") as source:
                shutil.copyfileobj(source, destination, 4 * 1024 * 1024)
            destination.flush()
            os.fsync(destination.fileno())
        if image.stat().st_size != identity["bytes"]:
            raise ValueError("Backup size mismatch")
        print("Backup written; verifying a second complete device read.", flush=True)
        image_hash = checksum(image)
        if image_hash != checksum(self.device):
            raise ValueError("Backup and independent device read differ")
        self.recheck(identity)
        with mounted(self.nodes[self.fat_uuid], "vfat", "ro") as fat:
            fat_files = tree_hashes(fat)
            run("tar", "-C", fat, "-cf", directory / "firmware.tar", ".")
            os.chmod(directory / "firmware.tar", 0o600)
        record = {"version": 1, "identity": identity, "imageSha256": image_hash,
                  "protected": self.protected(), "fatFiles": fat_files,
                  "firmwareArchiveSha256": checksum(directory / "firmware.tar")}
        save(directory / "backup.json", record)
        write_sums(directory, {"emmc.img": image_hash, "firmware.tar": record["firmwareArchiveSha256"]})
        return record

    def validate_backup(self, directory, *, current=False):
        directory = Path(directory)
        record = read_json(directory / "backup.json")
        self.recheck(record["identity"])
        image = directory / "emmc.img"
        if record["version"] != 1 or image.stat().st_size != self.record["bytes"] or checksum(image) != record["imageSha256"]:
            raise ValueError("Backup image verification failed")
        if checksum(directory / "firmware.tar") != record["firmwareArchiveSha256"]:
            raise ValueError("Firmware archive verification failed")
        if self.protected() != record["protected"] or self.protected(image) != record["protected"]:
            raise ValueError("Protected firmware or partition-table bytes changed")
        if current and checksum(self.device) != record["imageSha256"]:
            raise ValueError("Backup no longer matches the offline device; take a fresh backup")
        return record

    def restore(self, directory, confirm, *, resume=False):
        record = self.validate_backup(directory)
        if confirm != record["identity"]["serial"]:
            raise ValueError("Confirmation must match the recorded device serial")
        self.recheck(record["identity"])
        for uuid in (self.root_uuid, self.fat_uuid):
            offset, length = self.region(uuid)
            expected = checksum(Path(directory) / "emmc.img", offset, length)
            label = "root" if uuid == self.root_uuid else "FAT"
            if resume:
                print(f"Verifying existing {label} partition before resuming restoration.", flush=True)
                if checksum(self.nodes[uuid], 0, length) == expected:
                    print(f"{label} partition already matches the backup; no rewrite needed.", flush=True)
                    continue
            print(f"Restoring {label} partition.", flush=True)
            copy_range(Path(directory) / "emmc.img", self.nodes[uuid], offset, length)
            print(f"Verifying restored {label} partition.", flush=True)
            if checksum(self.nodes[uuid], 0, length) != expected:
                raise ValueError("Restored partition read-back mismatch")
        run("blockdev", "--flushbufs", self.device)
        if self.protected() != record["protected"]:
            raise ValueError("Protected regions changed during restoration")
        print("Root and FAT restored and verified; GPT and boot payload unchanged.")
