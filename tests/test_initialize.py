"""Initialization planning guards; disk mutations are tested on loop images."""
from contextlib import nullcontext, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'packages/installer'))
import initialize as i


class FakeDisk:
    def __init__(self, path):
        self.device = path
        self.children = []
        self.record = dict(serial='fixture', bytes=2 * 1024**3, sectorBytes=512, testOnly=True)

    def inspect(self):
        return self.record

    def recheck(self, expected):
        assert self.record == expected

    def signatures(self):
        return {str(self.device): []}


class InitializationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.image = self.base / 'disk'
        self.image.write_bytes(bytes(4096))
        self.disk = FakeDisk(self.image)
        self.fw = self.base / 'firmware'
        (self.fw / 'fat').mkdir(parents=True)
        (self.fw / 'fat/boot.scr').write_bytes(b'fixture')
        (self.fw / 'payload.bin').write_bytes(b'payload')
        i.save(self.fw / 'firmware.json', dict(version=1, board='beaglev-fire', files=i.tree_hashes(self.fw)))

    def test_blank_plan_does_not_write_and_generates_consistent_layout(self):
        before = self.image.read_bytes()
        plan = i.plan_initialize(self.disk, self.fw, self.base / 'plan')
        self.assertEqual(before, self.image.read_bytes())
        self.assertEqual(plan['partitions'][1]['size'] * 512, 512 * i.MIB)
        self.assertEqual(plan['partitions'][2]['start'] * 512, 517 * i.MIB)
        self.assertEqual(len({p['uuid'] for p in plan['partitions']}), 3)
        i.Initialization(self.base / 'plan', test_image=True)
        with self.assertRaisesRegex(ValueError, 'test|Unsupported'):
            i.Initialization(self.base / 'plan')

    def test_missing_signatures_do_not_make_unknown_contents_blank(self):
        self.image.write_bytes(bytes(2048) + b'unknown contents' + bytes(2048))
        with self.assertRaisesRegex(ValueError, 'not demonstrably blank'):
            i.plan_initialize(self.disk, self.fw, self.base / 'plan')
        with self.assertRaisesRegex(ValueError, 'requires a backup'):
            i.plan_initialize(self.disk, self.fw, self.base / 'plan', replace=True)
        i.plan_initialize(self.disk, self.fw, self.base / 'plan', replace=True, discard=True)

    def test_detectable_signatures_always_require_replacement(self):
        with patch.object(self.disk, 'signatures', return_value={'device': [{'type': 'gpt'}]}):
            with self.assertRaisesRegex(ValueError, 'not demonstrably blank'):
                i.plan_initialize(self.disk, self.fw, self.base / 'plan')

    def test_corrupt_firmware_and_unsafe_layout_rejected(self):
        (self.fw / 'payload.bin').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            i.plan_initialize(self.disk, self.fw, self.base / 'plan')
        with self.assertRaisesRegex(ValueError, 'capacity'):
            i.layout(600 * i.MIB, ['a', 'b', 'c'])

    def test_whole_backup_requires_matching_identity_size_and_hash(self):
        backup = self.base / 'backup'
        backup.mkdir()
        (backup / 'emmc.img').write_bytes(b'original')
        identity = dict(serial='device', bytes=8, sectorBytes=512, testOnly=True)
        i.save(backup / 'disk-backup.json', dict(version=1, identity=identity,
            imageSha256=hashlib.sha256(b'original').hexdigest()))
        i.backup_record(backup, identity)
        (backup / 'disk-backup.json').rename(backup / 'backup.json')
        i.backup_record(backup, identity)
        with self.assertRaisesRegex(ValueError, 'verification'):
            i.backup_record(backup, {**identity, 'serial': 'other'})
        (backup / 'emmc.img').write_bytes(b'corrupt!')
        with self.assertRaisesRegex(ValueError, 'verification'):
            i.backup_record(backup, identity)

    def test_receipt_cannot_be_claimed_by_another_installation(self):
        first, second = self.base / 'first', self.base / 'second'
        first.write_text('first plan'); second.write_text('different plan')
        receipt = self.base / 'receipt'
        i.claim_receipt(receipt, first)
        i.claim_receipt(receipt, first)
        with self.assertRaisesRegex(ValueError, 'different installation'):
            i.claim_receipt(receipt, second)

    def test_resume_refuses_formatted_root_before_writing_fat(self):
        plan_path = self.base / 'plan'
        i.plan_initialize(self.disk, self.fw, plan_path)
        operation = i.Initialization(plan_path, test_image=True)
        operation.nodes = [self.base / name for name in ('payload', 'fat', 'root')]
        i.save(operation.journal_path, dict(version=1, phase='fat', planSha256=i.checksum(plan_path)))
        with patch.object(operation.disk, 'locked', return_value=nullcontext()), \
                patch.object(operation.disk, 'recheck'), patch.object(operation, 'check_table'), \
                patch.object(i, 'probe', return_value='ext4'), \
                patch.object(i, 'run', side_effect=AssertionError('wrote to a formatted disk')):
            with self.assertRaisesRegex(ValueError, 'Root has been formatted'):
                operation.execute('fixture', resume=True)

    def test_changed_disk_is_rejected_before_partitioning(self):
        plan_path = self.base / 'plan'
        i.plan_initialize(self.disk, self.fw, plan_path)
        operation = i.Initialization(plan_path, test_image=True)
        self.image.write_bytes(b'new data')
        with patch.object(operation.disk, 'locked', return_value=nullcontext()), \
                patch.object(operation.disk, 'recheck'), \
                patch.object(operation, 'partition', side_effect=AssertionError('partitioned changed disk')):
            with self.assertRaisesRegex(ValueError, 'changed since planning'):
                operation.execute('fixture')

    def test_generated_settings_are_repeatable_and_do_not_follow_symlinks(self):
        plan_path = self.base / 'plan'
        i.plan_initialize(self.disk, self.fw, plan_path)
        operation = i.Initialization(plan_path, test_image=True)
        operation.write_settings()
        operation.write_settings()
        settings = self.base / 'plan.disk-settings.nix'
        self.assertEqual(settings.stat().st_mode & 0o777, 0o644)
        self.assertIn(operation.plan['firmwareUUID'], settings.read_text())
        settings.unlink()
        settings.symlink_to(self.image)
        before = self.image.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Refusing to overwrite'):
            operation.write_settings()
        self.assertEqual(before, self.image.read_bytes())

    def test_disk_lock_wait_is_bounded(self):
        import storage
        disk = i.Disk(self.image, test_image=True)
        with patch.object(storage.stat, 'S_ISBLK', return_value=True), \
                patch.object(storage.fcntl, 'flock', side_effect=BlockingIOError), \
                patch.object(storage.time, 'monotonic', side_effect=[0, 11]):
            with self.assertRaisesRegex(ValueError, 'Device is busy'):
                with disk.locked():
                    self.fail('busy disk lock succeeded')

    def test_partition_lookup_resolves_alias_and_checks_lock(self):
        import storage
        alias = self.base / 'usb-board-0:0'
        alias.symlink_to(self.image)
        disk = i.Disk(alias, test_image=True)
        with patch.object(storage.stat, 'S_ISBLK', return_value=True), \
                patch.object(storage, 'output', return_value='{"partitiontable": {}}') as output:
            disk.locked_rdev = self.image.stat().st_rdev
            disk.partition_table()
            output.assert_called_once_with('sfdisk', '--json', self.image.resolve())
            disk.locked_rdev += 1
            with self.assertRaisesRegex(ValueError, 'changed while locked'):
                disk.partition_table()
            self.assertEqual(output.call_count, 1)

    def test_partitioning_resume_preserves_formatted_root_on_planned_gpt(self):
        plan_path = self.base / 'plan'
        plan = i.plan_initialize(self.disk, self.fw, plan_path)
        operation = i.Initialization(plan_path, test_image=True)
        operation.nodes = [self.base / name for name in ('payload', 'fat', 'root')]
        i.save(operation.journal_path, dict(version=1, phase='partitioning', planSha256=i.checksum(plan_path)))
        with patch.object(operation.disk, 'locked', return_value=nullcontext()), \
                patch.object(operation.disk, 'recheck'), patch.object(operation, 'check_table') as check, \
                patch.object(i, 'probe', side_effect=[plan['diskUUID'].upper(), 'ext4']), \
                patch.object(operation, 'partition', side_effect=AssertionError('repartitioned existing GPT')):
            with self.assertRaisesRegex(ValueError, 'Root has been formatted'):
                operation.execute('fixture', resume=True)
            check.assert_called_once()

    def test_unknown_journal_version_is_rejected_before_writes(self):
        plan_path = self.base / 'plan'
        i.plan_initialize(self.disk, self.fw, plan_path)
        operation = i.Initialization(plan_path, test_image=True)
        i.save(operation.journal_path, dict(version=99, phase='partitioning', planSha256=i.checksum(plan_path)))
        with patch.object(operation.disk, 'locked', return_value=nullcontext()), \
                patch.object(operation.disk, 'recheck'), \
                patch.object(operation, 'partition', side_effect=AssertionError('partitioned invalid journal')):
            with self.assertRaisesRegex(ValueError, 'Invalid initialization journal'):
                operation.execute('fixture', resume=True)

    def test_cli_rejects_conflicting_installation_modes(self):
        import installer
        with patch.object(sys, 'argv', ['installer', 'plan', '--device', 'device', '--root-partuuid', 'root',
                '--firmware-partuuid', 'fat', '--bundle', 'bundle', '--output', 'out',
                '--backup', 'backup', '--initialized', 'receipt']), self.assertRaises(SystemExit) as error:
            installer.main()
        self.assertEqual(error.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
