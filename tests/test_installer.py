"""Non-destructive installer checks; real disk tests live in run-installer.py."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
from contextlib import nullcontext

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packages/installer"))
import installer as i
from offline import OfflineManager, target_path
from storage import Storage, checksum, copy_range, mounted, save
from manager import build, read_json


def specification():
    return {
        "version": 1, "platform": "riscv64-linux", "encrypted": False, "swap": False,
        "system": "/nix/store/" + "a" * 32 + "-nixos-system-fixture", "fit": "unused",
        "bootSettings": {"version": 1, "firmwareMountPoint": "/boot/firmware",
                         "firmwareUUID": "1234-ABCD", "mmcBootPartition": "0:2", "configurationLimit": 2,
                         "memoryLayout": read_json(ROOT / "tests/lifecycle-memory-layout.json")},
        "fileSystems": {
            "/": {"fsType": "ext4", "device": "/dev/disk/by-label/nixos", "options": ["x-initrd.mount"], "neededForBoot": True},
            "/boot/firmware": {"fsType": "vfat", "device": "/dev/disk/by-uuid/1234-ABCD", "options": ["umask=0077"], "neededForBoot": False},
        },
        "credentials": {"user": "nixos", "sshKeysConfigured": True, "passwordFile": "/var/lib/nixos/secrets/password"},
    }


class OfflineFixture(OfflineManager):
    def mount(self):
        pass

    def validate_system(self, system):
        self.system_id(system)
        for name in ("init", "boot.json", "bin/switch-to-configuration"):
            self.store_file(Path(system) / name)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def test_update_export_does_not_request_root(self):
        with patch.object(sys, 'argv', ['installer', 'export-update', '--system', 'system', '--output', 'destination']), \
                patch.object(i.os, 'geteuid', return_value=1000), \
                patch.object(i.os, 'execvp', side_effect=AssertionError('export requested sudo')), \
                patch.object(i.export_system, 'export_update') as export:
            i.main()
        export.assert_called_once_with('system', 'destination')

    def test_mountpoint_does_not_inherit_private_shell_tmpdir(self):
        self.base.chmod(0o700)
        with patch.object(tempfile, 'tempdir', str(self.base)), patch('storage.run'):
            with mounted('/dev/fixture', 'ext4', 'defaults') as target:
                self.assertEqual(target.parent, Path('/tmp'))
                self.assertEqual(self.base.stat().st_mode & 0o777, 0o700)
        self.assertFalse(target.exists())

    def test_update_export_rejects_non_system_before_creating_destination(self):
        destination = self.base / 'export'
        with self.assertRaisesRegex(ValueError, 'completed NixOS system'):
            i.export_system.export_update(self.base, destination)
        self.assertFalse(destination.exists())

    def test_target_absolute_symlinks_stay_inside_target(self):
        root = self.base / "target"
        (root / "nix/store/object").mkdir(parents=True)
        (root / "nix/store/object/file").write_text("target contents")
        (root / "nix/store/link").symlink_to('/nix/store/object')
        self.assertEqual(target_path(root, '/nix/store/link/file').read_text(), 'target contents')
        (root / "nix/store/cycle").symlink_to('/nix/store/cycle')
        with self.assertRaisesRegex(ValueError, 'Too many'):
            target_path(root, '/nix/store/cycle')
        with self.assertRaises(ValueError):
            target_path(root, '/../../etc/passwd')
        manager = OfflineFixture(specification()['bootSettings'], root)
        (root / 'nix/store/escape').symlink_to('/etc/passwd')
        with self.assertRaises(ValueError):
            manager.store_file('/nix/store/escape')

    def test_unsupported_layouts_and_credentials_are_rejected(self):
        spec = specification()
        self.assertEqual(i.validate_spec(spec), 'ext4')
        for mutate in (lambda s: s.update(encrypted=True),
                       lambda s: s['credentials'].update(sshKeysConfigured=False),
                       lambda s: s['credentials'].update(passwordFile='/etc/shadow'),
                       lambda s: s['fileSystems']['/'].update(device='/dev/sda3'),
                       lambda s: s['fileSystems']['/'].update(options=['discard']),
                       lambda s: s['fileSystems']['/boot/firmware'].update(device='/dev/disk/by-uuid/9999-AAAA')):
            candidate = copy.deepcopy(spec)
            mutate(candidate)
            with self.assertRaises(ValueError):
                i.validate_spec(candidate)

    def test_private_password_file_and_no_symlink_destination(self):
        password = self.base / 'password'
        password.write_bytes(b'$6$fixture$' + b'x' * 86 + b'\n')
        password.chmod(0o600)
        self.assertEqual(i.password_file(password), password)
        password.chmod(0o644)
        with self.assertRaises(ValueError):
            i.password_file(password)
        link = self.base / 'link'
        link.symlink_to(self.base)
        with self.assertRaises(ValueError):
            i.safe_directory(self.base, 'link/unsafe')

    def test_partition_copy_is_bounded(self):
        image, disk = self.base / 'image', self.base / 'disk'
        image.write_bytes(b'HEADER' + b'root contents' + b'TAIL')
        disk.write_bytes(b'x' * 30)
        copy_range(image, disk, 6, 13, 4)
        self.assertEqual(disk.read_bytes(), b'x' * 4 + b'root contents' + b'x' * 13)

    def test_changed_device_refused_and_no_implicit_disk_choice(self):
        with self.assertRaises(ValueError):
            Storage('/dev/sda', 'root', 'fat')
        s = Storage('/dev/disk/by-id/fixture', 'root', 'fat')
        with patch.object(s, 'inspect', return_value={'serial': 'replacement'}):
            with self.assertRaisesRegex(ValueError, 'identity'):
                s.recheck({'serial': 'original'})

    def test_backup_corruption_rejected_before_restore(self):
        backup = self.base / 'backup'
        backup.mkdir()
        (backup / 'emmc.img').write_bytes(b'corrupt')
        save(backup / 'backup.json', {'version': 1, 'identity': {}, 'imageSha256': '0' * 64})
        s = Storage('/dev/disk/by-id/fixture', 'root', 'fat')
        s.record = {'bytes': 7}
        with patch.object(s, 'recheck'), patch('storage.copy_range') as write:
            with self.assertRaisesRegex(ValueError, 'verification'):
                s.restore(backup, 'fixture')
            write.assert_not_called()

    def test_corrupt_bundle_and_path_traversal_rejected(self):
        bundle = self.base / 'bundle'
        (bundle / 'fit').mkdir(parents=True)
        names = {'spec.json', 'system.closure', 'fit/manifest.json'} | {'fit/' + name for name in i.BUNDLE_FILES}
        for name in names:
            (bundle / name).write_text('fixture')
        hashes = {name: checksum(bundle / name) for name in names}
        save(bundle / 'bundle.json', {'version': 1, 'files': hashes})
        (bundle / 'SHA256SUMS').touch()
        (bundle / 'system.closure').write_text('corrupted')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            i.verify_bundle(bundle)
        hashes['../outside'] = '0' * 64
        save(bundle / 'bundle.json', {'version': 1, 'files': hashes})
        with self.assertRaisesRegex(ValueError, 'file list'):
            i.verify_bundle(bundle)

    def test_foreign_bootstrap_is_not_claimed(self):
        fat = self.base / 'fat'
        fat.mkdir()
        foreign = fat / 'boot.scr.uimg'
        foreign.write_bytes(b'foreign bootstrap')
        storage = Storage('/dev/disk/by-id/fixture', 'root', 'fat')
        storage.nodes = {'fat': 'unused'}
        with patch.object(i, 'mounted', return_value=nullcontext(fat)):
            with self.assertRaisesRegex(ValueError, 'Unknown boot ownership'):
                i.audit_fat(storage, specification()['bootSettings'])
        self.assertEqual(foreign.read_bytes(), b'foreign bootstrap')

    def test_unowned_empty_namespace_is_rejected_before_installation(self):
        fat = self.base / 'fat'
        (fat / 'nixos/foreign').mkdir(parents=True)
        storage = Storage('/dev/disk/by-id/fixture', 'root', 'fat')
        storage.nodes = {'fat': 'unused'}
        with patch.object(i, 'mounted', return_value=nullcontext(fat)):
            with self.assertRaisesRegex(ValueError, 'Unknown boot ownership'):
                i.audit_fat(storage, specification()['bootSettings'])
        self.assertTrue((fat / 'nixos/foreign').is_dir())

    def test_interrupted_format_and_invalid_journal_never_write_target(self):
        installation = i.Installation.__new__(i.Installation)
        installation.path = self.base / 'plan.json'
        save(installation.path, {'fixture': True})
        installation.plan = {'identity': {'serial': 'fixture'}, 'backup': 'unused'}
        installation.spec = specification()
        installation.bundle = self.base
        installation.storage = Storage('/dev/disk/by-id/fixture', 'root', 'fat')
        installation.journal_path = self.base / 'journal.json'
        for phase, version, message in [('formatting', 1, 'Formatting was interrupted'),
                                        ('unknown', 1, 'Invalid installation journal'),
                                        ('complete', 99, 'Invalid installation journal')]:
            save(installation.journal_path, {'version': version, 'phase': phase,
                                            'planSha256': checksum(installation.path)})
            with patch.object(installation.storage, 'locked', return_value=nullcontext()), \
                    patch.object(installation.storage, 'validate_backup', return_value={}), \
                    patch.object(installation, 'format_root') as formatting, \
                    patch.object(i, 'root_mount') as mounting, \
                    patch.object(i, 'password_file'), \
                    patch.object(i, 'trusted_source', return_value=nullcontext()):
                with self.assertRaisesRegex(ValueError, message):
                    installation.execute('unused', 'fixture', resume=True)
                formatting.assert_not_called()
                mounting.assert_not_called()

    def test_offline_initialization_is_unconfirmed_and_repeatable(self):
        spec = specification()
        root = self.base / 'target'
        system = root / spec['system'].lstrip('/')
        (system / 'bin').mkdir(parents=True)
        (system / 'init').touch()
        (system / 'bin/switch-to-configuration').touch()
        header = bytearray(64)
        struct.pack_into('<Q', header, 16, 4096)
        header[56:60] = b'RSC\x05'
        (system / 'Image').write_bytes(header)
        (system / 'initrd').write_bytes(b'fixture initrd')
        i.run('dtc', '-I', 'dts', '-O', 'dtb', '-o', system / 'board.dtb',
              input=b'/dts-v1/; / { compatible = "test,fixture"; };')
        (system / 'boot.json').write_text(json.dumps({
            'org.nixos.bootspec.v1': {'system': 'riscv64-linux', 'toplevel': spec['system'], 'init': spec['system'] + '/init',
                'kernel': spec['system'] + '/Image', 'initrd': spec['system'] + '/initrd', 'kernelParams': ['root=fstab']},
            'org.nixos.beaglev-fire.boot.v1': {'devicetree': spec['system'] + '/board.dtb', 'kernelRelease': 'fixture'},
        }))
        fat = root / 'boot/firmware'
        fat.mkdir(parents=True)
        (fat / 'boot.scr').write_bytes(b'vendor')
        bundle = self.base / 'bundle'
        build(bundle, spec['system'], system / 'Image', system / 'initrd', system / 'board.dtb', 'fixture', ['root=fstab'])
        manager = OfflineFixture(spec['bootSettings'], root)
        manager.initialize(spec['system'], bundle)
        state = manager.state()
        self.assertIsNone(state['good'])
        self.assertEqual(state['default'], 'a' * 32)
        self.assertEqual((fat / 'boot.scr').read_bytes(), b'vendor')
        self.assertFalse((fat / 'nixos/recovery.scr').exists())
        self.assertEqual(os.readlink(manager.roots / ('a' * 32)), spec['system'])
        manager.initialize(spec['system'], bundle)
        self.assertEqual(manager.state(), state)
        with self.assertRaisesRegex(ValueError, 'confirm'):
            manager.install(spec['system'])
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            manager.set_default('known-good')
        original_read = Path.read_text
        args = read_json(bundle / 'manifest.json')['bootargs']
        def read(path, *a, **kw):
            return args if str(path) == '/proc/cmdline' else original_read(path, *a, **kw)
        import manager as lifecycle
        real_command = lifecycle.command
        def command(*args, **kwargs):
            if args[0] == 'systemctl':
                return None
            return real_command(*args, **kwargs)
        with patch.object(manager, 'point', return_value=spec['system']), patch.object(Path, 'read_text', read), \
                patch.object(lifecycle, 'command', command), patch.object(lifecycle.os, 'uname') as uname:
            uname.return_value.release = 'fixture'
            manager.mark_good()
        self.assertEqual(manager.state()['good'], 'a' * 32)
        self.assertTrue((fat / 'nixos/recovery.scr').is_file())
        # Corrupt only the target: validation must not fall back to the host store.
        (system / 'Image').write_bytes(b'corrupted target kernel')
        with self.assertRaises(ValueError):
            manager.verify(state['entries'][state['default']])


if __name__ == '__main__':
    unittest.main()
