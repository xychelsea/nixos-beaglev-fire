"""Explicit whole-user-area initialization; never called by rebuild activation."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import stat
import sys
import time
import uuid

from storage import Storage, checksum, copy_range, mounted, output, probe, read_json, run, save, tree_hashes, write_sums

MIB = 1024 * 1024
PAYLOAD_TYPE = '21686148-6449-6e6f-744e-656564454649'
FAT_TYPE = 'ebd0a0a2-b9e5-4433-87c0-68b6b72699c7'
ROOT_TYPE = '0fc63daf-8483-4772-8e79-3d69d8477de4'


@contextmanager
def file_lock(path):
    with Path(str(path) + '.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Disk(Storage):
    def __init__(self, device, *, test_image=False):
        super().__init__(device, 'unused-root', 'unused-fat', test_image=test_image)

    def inspect(self):
        disk, serial = self.inspect_device()
        if disk['log-sec'] != 512 or disk['size'] % 512:
            raise ValueError('Only 512-byte logical sectors are supported')
        self.record = dict(serial=serial, bytes=disk['size'], sectorBytes=512, testOnly=self.test_image)
        self.children = [p['path'] for p in disk.get('children', [])]
        return self.record

    def signatures(self):
        self.inspect()
        return {p: json.loads(output('wipefs', '--json', '--no-act', p))['signatures']
                for p in [str(self.device), *self.children]}


def disk_digest(path):
    """No signatures is not proof of blank media: inspect all bytes as well."""
    digest = hashlib.sha256()
    erased = True
    with Path(path).open('rb') as source:
        while block := source.read(4 * MIB):
            digest.update(block)
            if erased and block.strip(b'\x00\xff'):
                erased = False
    return digest.hexdigest(), erased


def firmware(directory):
    directory = Path(directory).resolve(strict=True)
    record = read_json(directory / 'firmware.json')
    observed = tree_hashes(directory)
    observed.pop('firmware.json')
    if (record.get('version') != 1 or record.get('board') != 'beaglev-fire'
            or observed != record['files'] or not {'payload.bin', 'fat/boot.scr'} <= observed.keys()):
        raise ValueError('Invalid boot firmware manifest or checksum')
    if not 0 < (directory / 'payload.bin').stat().st_size <= 4 * MIB:
        raise ValueError('Boot payload does not fit its partition')
    if any('/' in name[4:] for name in observed if name.startswith('fat/')):
        raise ValueError('Boot foundation FAT files must be flat')
    if any(name.startswith('fat/nixos') or name == 'fat/boot.scr.uimg' for name in observed):
        raise ValueError('Boot foundation must not contain a NixOS generation')
    return record


def backup_record(directory, identity):
    directory = Path(directory).resolve(strict=True)
    metadata = directory / 'disk-backup.json'
    if not metadata.exists():
        metadata = directory / 'backup.json'  # Existing full eMMC backups remain usable.
    record = read_json(metadata)
    image = directory / 'emmc.img'
    if (record.get('version') != 1 or any(record['identity'].get(k) != v for k, v in identity.items())
            or image.is_symlink() or not image.is_file() or image.stat().st_size != identity['bytes']
            or checksum(image) != record['imageSha256']):
        raise ValueError('Full-device backup verification failed')
    return record


def backup_disk(disk, directory):
    identity = disk.inspect()
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=False, mode=0o700)
    if shutil.disk_usage(directory).free < identity['bytes'] + 256 * MIB:
        raise ValueError('Insufficient host backup space')
    image = directory / 'emmc.img'
    with image.open('xb') as destination, disk.device.open('rb') as source:
        os.chmod(image, 0o600)
        shutil.copyfileobj(source, destination, 4 * MIB)
        destination.flush()
        os.fsync(destination.fileno())
    digest = checksum(image)
    if image.stat().st_size != identity['bytes'] or digest != checksum(disk.device):
        raise ValueError('Independent backup read-back mismatch')
    disk.recheck(identity)
    save(directory / 'disk-backup.json', dict(version=1, identity=identity, imageSha256=digest))
    write_sums(directory, {'emmc.img': digest})


def restore_disk(disk, directory, confirm, *, resume=False):
    identity = disk.inspect()
    if confirm != identity['serial']:
        raise ValueError('Confirmation must match device serial')
    record = backup_record(directory, identity)
    image = Path(directory) / 'emmc.img'
    disk.recheck(identity)
    # A retry verifies each bounded range; never trust a progress counter alone.
    for offset in range(0, identity['bytes'], 4 * MIB):
        length = min(4 * MIB, identity['bytes'] - offset)
        expected = checksum(image, offset, length)
        if not resume or checksum(disk.device, offset, length) != expected:
            copy_range(image, disk.device, offset, length, offset)
    run('blockdev', '--flushbufs', disk.device)
    if checksum(disk.device) != record['imageSha256']:
        raise ValueError('Whole-device restoration read-back mismatch')
    run('blockdev', '--rereadpt', disk.device)
    disk.recheck(identity)
    print('Full eMMC user area restored and verified, including GPT. Hardware boot areas were not written.')


def wait_nodes(nodes):
    # Global udev settle deadlocks with udev workers waiting on our disk flock.
    # sfdisk re-reads GPT synchronously; use kernel device nodes, not udev aliases.
    deadline = time.monotonic() + 10
    while not all(p.exists() and stat.S_ISBLK(p.stat().st_mode) for p in nodes):
        if time.monotonic() >= deadline:
            raise ValueError('Partition device nodes did not appear')
        time.sleep(0.05)


def layout(capacity, identifiers):
    end = (capacity // 512 - 33) // 2048 * 2048
    if end - 517 * 2048 < 1024 * 2048:
        raise ValueError('Insufficient capacity: require at least 1 GiB for root')
    return [dict(start=2048, size=4 * 2048, type=PAYLOAD_TYPE, uuid=identifiers[0], name='uboot'),
            dict(start=5 * 2048, size=512 * 2048, type=FAT_TYPE, uuid=identifiers[1], name='firmware', attrs='LegacyBIOSBootable'),
            dict(start=517 * 2048, size=end - 517 * 2048, type=ROOT_TYPE, uuid=identifiers[2], name='nixos')]


def plan_initialize(disk, boot_firmware, destination, *, replace=False, backup=None, discard=False):
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError('Use a new initialization plan filename')
    fw = Path(boot_firmware).resolve(strict=True)
    firmware(fw)
    identity = disk.inspect()
    signatures = disk.signatures()
    print('Checking the entire eMMC for existing data. This can take several minutes.', file=sys.stderr, flush=True)
    digest, erased = disk_digest(disk.device)
    blank = erased and not any(signatures.values()) and not disk.children
    if not blank and not replace:
        raise ValueError('Device is not demonstrably blank; explicit --replace is required')
    if (backup and discard) or (not replace and (backup or discard)):
        raise ValueError('Use --replace with exactly one of --backup or --discard-existing-data')
    if replace and bool(backup) == bool(discard):
        raise ValueError('Replacement requires a backup or explicit --discard-existing-data')
    if backup and backup_record(backup, identity)['imageSha256'] != digest:
        raise ValueError('Backup differs from the current device')
    disk.recheck(identity)
    ids = [str(uuid.uuid4()) for _ in range(3)]
    fat_id = uuid.uuid4().hex[:8].upper()
    plan = dict(version=1, kind='initialize', device=str(disk.device), identity=identity,
                beforeSha256=digest, signatures=signatures, replace=replace, discard=discard,
                backup=str(Path(backup).resolve()) if backup else None,
                firmware=str(fw), firmwareSha256=checksum(fw / 'firmware.json'),
                diskUUID=str(uuid.uuid4()), partitions=layout(identity['bytes'], ids),
                firmwareUUID=fat_id[:4] + '-' + fat_id[4:],
                erases='Entire exposed eMMC user area may be replaced; not a secure erase',
                preserves='Existing HSS, gateware, SPI flash and hardware boot areas')
    save(destination, plan)
    print(json.dumps(plan, indent=2))
    return plan


class Initialization:
    def __init__(self, plan, *, test_image=False):
        self.path = Path(plan).resolve(strict=True)
        self.plan = p = read_json(self.path)
        if p.get('version') != 1 or p.get('kind') != 'initialize' or p['identity']['testOnly'] != test_image:
            raise ValueError('Unsupported initialization plan')
        if len(p['partitions']) != 3:
            raise ValueError('Expected three planned partitions')
        ids = [str(uuid.UUID(part['uuid'])) for part in p['partitions']]
        if p['partitions'] != layout(p['identity']['bytes'], ids) or len(set(ids)) != 3:
            raise ValueError('Invalid planned partition layout')
        uuid.UUID(p['diskUUID'])
        if not re.fullmatch(r'[0-9A-F]{4}-[0-9A-F]{4}', p['firmwareUUID']):
            raise ValueError('Invalid planned FAT UUID')
        self.disk = Disk(p['device'], test_image=test_image)
        self.storage = Storage(p['device'], ids[2], ids[1], test_image=test_image)
        self.firmware = Path(p['firmware'])
        firmware(self.firmware)
        if checksum(self.firmware / 'firmware.json') != p['firmwareSha256']:
            raise ValueError('Firmware changed after planning')
        self.journal_path = Path(str(self.path) + '.journal.json')
        self.receipt_path = Path(str(self.path) + '.receipt.json')

    def checkpoint(self, phase):
        self.journal['phase'] = phase
        save(self.journal_path, self.journal)

    def partition(self):
        p = self.plan
        self.disk.inspect()
        for child in self.disk.children:
            run('wipefs', '--all', '--force', child)
        run('wipefs', '--all', '--force', self.disk.device)
        script = f"label: gpt\nlabel-id: {p['diskUUID']}\nunit: sectors\n"
        for part in p['partitions']:
            script += ', '.join(f'{k}="{v}"' for k, v in part.items()) + '\n'
        run('sfdisk', '--wipe', 'always', '--wipe-partitions', 'always', self.disk.kernel_device(), input=script.encode())
        self.check_table()
        # Remove detectable old root signatures even on an explicitly replaced disk.
        run('wipefs', '--all', '--force', self.nodes[2])

    def check_table(self):
        table = self.disk.partition_table()
        if table['label'] != 'gpt' or table['id'].lower() != self.plan['diskUUID'] or table['sectorsize'] != 512:
            raise ValueError('Initialized GPT differs from the plan')
        actual = [{k: v for k, v in item.items() if k != 'node'} for item in table['partitions']]
        for item in actual:
            item['type'] = item['type'].lower()
            item['uuid'] = item['uuid'].lower()
        if actual != self.plan['partitions']:
            raise ValueError('Initialized partitions differ from the plan')
        self.nodes = [Path(part['node']) for part in table['partitions']]
        wait_nodes(self.nodes)
        device = self.disk.kernel_device()
        for node, part in zip(self.nodes, actual):
            sysfs = (Path('/sys/class/block') / node.name).resolve(strict=True)
            if (sysfs.parent.name != device.name or int((sysfs / 'start').read_text()) != part['start']
                    or int((sysfs / 'size').read_text()) != part['size']):
                raise ValueError('Kernel partition mapping differs from the plan')
        run('sfdisk', '--verify', device)

    def execute(self, confirm, *, resume=False, verify_only=False):
        with file_lock(self.path), self.disk.locked():
            self.disk.recheck(self.plan['identity'])
            if confirm != self.plan['identity']['serial']:
                raise ValueError('Confirmation must match device serial')
            if Path(str(self.receipt_path) + '.claim.json').exists():
                raise ValueError('NixOS installation has started; initialization cannot be replayed')
            if self.journal_path.exists():
                self.journal = read_json(self.journal_path)
                if not (resume or verify_only):
                    raise ValueError('Initialization already started; use --resume or verify-initialization')
                if self.journal.get('version') != 1 or self.journal.get('planSha256') != checksum(self.path) or self.journal.get('phase') not in {
                        'prepared', 'partitioning', 'payload', 'fat', 'complete'}:
                    raise ValueError('Invalid initialization journal')
            else:
                if resume or verify_only:
                    raise ValueError('No initialization journal')
                self.journal = dict(version=1, planSha256=checksum(self.path), phase='prepared')
            phase = self.journal['phase']
            if verify_only and phase != 'complete':
                raise ValueError('Initialization incomplete; resume explicitly')
            if phase == 'prepared':
                print('Rechecking the entire eMMC against the plan before partitioning.', flush=True)
                if checksum(self.disk.device) != self.plan['beforeSha256']:
                    raise ValueError('Device contents changed since planning')
                if self.plan['backup']:
                    if backup_record(self.plan['backup'], self.plan['identity'])['imageSha256'] != self.plan['beforeSha256']:
                        raise ValueError('Backup changed since planning')
                if self.plan['replace'] and not (self.plan['backup'] or self.plan['discard']):
                    raise ValueError('Missing replacement acknowledgment')
                self.checkpoint('partitioning')
            if self.journal['phase'] == 'partitioning':
                # An interruption can leave a complete GPT before the checkpoint.
                # Never wipe the partitions again if our disk ID is already present.
                if resume and probe(self.disk.device, 'PTUUID').lower() == self.plan['diskUUID']:
                    self.check_table()
                else:
                    self.partition()
                self.checkpoint('payload')
            else:
                self.check_table()
            if self.journal['phase'] in ('payload', 'fat') and probe(self.nodes[2], 'TYPE'):
                raise ValueError('Root has been formatted; refusing to replay initialization')
            # A receipt can survive a crash immediately before the final checkpoint.
            if self.receipt_path.exists() and self.journal['phase'] != 'complete':
                validate_receipt(self.storage, self.receipt_path, pristine=True)
                self.checkpoint('complete')
            if self.journal['phase'] == 'payload':
                self.disk.recheck(self.plan['identity'])
                payload = (self.firmware / 'payload.bin').read_bytes()
                with self.nodes[0].open('r+b', buffering=0) as stream:
                    data = memoryview(payload + bytes(4 * MIB - len(payload)))
                    while data:
                        count = stream.write(data)
                        if not count:
                            raise OSError('Short payload write')
                        data = data[count:]
                    os.fsync(stream.fileno())
                self.checkpoint('fat')
            payload = (self.firmware / 'payload.bin').read_bytes()
            expected_payload = hashlib.sha256(payload + bytes(4 * MIB - len(payload))).hexdigest()
            # The partition and its parent have separate block caches. The
            # receipt hashes the parent, so verify that view of the payload too.
            if self.journal['phase'] == 'fat':
                run('blockdev', '--flushbufs', self.nodes[0])
                run('blockdev', '--flushbufs', self.disk.kernel_device())
            offset = self.plan['partitions'][0]['start'] * self.plan['identity']['sectorBytes']
            if (checksum(self.nodes[0], 0, 4 * MIB) != expected_payload
                    or checksum(self.disk.device, offset, 4 * MIB) != expected_payload):
                raise ValueError('Payload read-back mismatch')
            if self.journal['phase'] == 'fat':
                self.disk.recheck(self.plan['identity'])
                run('mkfs.vfat', '-F', '32', '-i', self.plan['firmwareUUID'].replace('-', ''), '-n', 'FIRMWARE', self.nodes[1])
                with mounted(self.nodes[1], 'vfat', 'umask=0077') as fat:
                    for source in (self.firmware / 'fat').iterdir():
                        shutil.copyfile(source, fat / source.name)
                    run('sync', '-f', fat)
            self.storage.inspect()
            with mounted(self.nodes[1], 'vfat', 'ro') as fat:
                if tree_hashes(fat) != tree_hashes(self.firmware / 'fat'):
                    raise ValueError('Initialized FAT read-back mismatch')
            if self.storage.record['firmwareUUID'] != self.plan['firmwareUUID'] or probe(self.nodes[2], 'TYPE'):
                raise ValueError('FAT identity or unformatted root changed')
            if self.journal['phase'] != 'complete':
                print('Recording the unformatted root checksum. This reads the entire partition.', flush=True)
                receipt = dict(version=1, kind='initialized-device', planSha256=checksum(self.path),
                               identity=self.storage.record, protected=self.storage.protected(),
                               fatFiles=tree_hashes(self.firmware / 'fat'), rootSha256=checksum(self.nodes[2]))
                save(self.receipt_path, receipt)
                self.checkpoint('complete')
            elif phase == 'complete':
                validate_receipt(self.storage, self.receipt_path, pristine=True)
            if not verify_only:
                self.write_settings()
            print('Boot foundation verified. Inspect U-Boot over serial, then build and install NixOS.')
            print('Initialization receipt:', self.receipt_path)


    def write_settings(self):
        settings = self.path.parent / (self.path.name + '.disk-settings.nix')
        content = '{\n  firmwareUUID = ' + json.dumps(self.plan['firmwareUUID']) + ';\n}\n'
        if settings.is_symlink() or (settings.exists() and settings.read_text() != content):
            raise ValueError('Refusing to overwrite generated disk settings')
        if not settings.exists():
            with settings.open('x') as stream:
                os.fchmod(stream.fileno(), 0o644)  # Public UUID; readable by the Nix evaluator.
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())



def validate_receipt(storage, path, *, pristine=False, install_plan=None):
    path = Path(path).resolve(strict=True)
    record = read_json(path)
    if record.get('version') != 1 or record.get('kind') != 'initialized-device':
        raise ValueError('Invalid initialization receipt')
    storage.recheck(record['identity'])
    if storage.protected() != record['protected']:
        raise ValueError('Initialized boot payload or partition table changed')
    if pristine:
        claim = Path(str(path) + '.claim.json')
        if claim.exists() and (install_plan is None or read_json(claim) != dict(planSha256=checksum(install_plan))):
            raise ValueError('Initialization receipt is already claimed by an installation')
        print('Checking the entire root partition against the initialization receipt. This can take several minutes.',
              file=sys.stderr, flush=True)
        if probe(storage.nodes[storage.root_uuid], 'TYPE') or checksum(storage.nodes[storage.root_uuid]) != record['rootSha256']:
            raise ValueError('Initialized root contents changed')
        with mounted(storage.nodes[storage.fat_uuid], 'vfat', 'ro') as fat:
            if tree_hashes(fat) != record['fatFiles']:
                raise ValueError('Initialized FAT contents changed')
    return record


def claim_receipt(path, install_plan):
    path = Path(str(Path(path).resolve()) + '.claim.json')
    record = dict(planSha256=checksum(install_plan))
    if path.exists():
        if read_json(path) != record:
            raise ValueError('Receipt belongs to a different installation')
    else:
        save(path, record)
