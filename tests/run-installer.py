"""Install and restore both real cross-built systems on disposable GPT disks.

Run in nix develop: python3 tests/run-installer.py --systems result-installer-systems
Only loop devices allocated by this process are accepted by the test adapter.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'packages/installer'))
from installer import Installation, export_bundle, export_system, make_plan, root_mount
from storage import Storage, checksum, copy_range, mounted, output, probe, read_json, run


def check_profile(spec_path, profile, base):
    image = base / 'disk.img'
    with image.open('wb') as stream:
        stream.truncate(3 * 1024**3)
    loop = output('losetup', '--find', '--show', '--partscan', image).strip()
    try:
        run('sfdisk', loop, input=b'label: gpt\nsize=2MiB,type=linux\nsize=128MiB,type=uefi\ntype=linux\n')
        run('udevadm', 'settle')
        table = json.loads(output('sfdisk', '--json', loop))['partitiontable']['partitions']
        payload, fat, root = [Path(p['node']) for p in table]
        with payload.open('r+b', buffering=0) as stream:
            stream.write(b'protected boot payload\n')
            os.fsync(stream.fileno())
        firmware_uuid = read_json(spec_path)['bootSettings']['firmwareUUID']
        run('mkfs.vfat', '-F', '32', '-i', firmware_uuid.replace('-', ''), fat)
        run('mkfs.ext4', '-F', '-E', 'nodiscard', root)
        with mounted(fat, 'vfat', 'umask=0077') as mount:
            (mount / 'boot.scr').write_bytes(b'vendor boot script')
            (mount / 'recovery.scr').write_bytes(b'vendor recovery')
            (mount / 'default-cape.dtbo').write_bytes(b'vendor overlay')
        with mounted(root, 'ext4', 'defaults') as mount:
            (mount / 'original-root').write_text('restore must recover this filesystem')
        run('sync')
        storage = Storage(loop, table[2]['uuid'], table[1]['uuid'], test_image=True)
        identity = storage.inspect()
        backup = base / 'backup'
        with storage.locked():
            storage.backup(backup)
        bundle = base / 'bundle'
        export_bundle(spec_path, bundle)
        update = base / 'update'
        export_system.export_update(read_json(spec_path)['system'], update)
        run('sha256sum', '-c', 'SHA256SUMS', cwd=update)
        assert (update / 'system-path').read_text().strip() == read_json(spec_path)['system']
        assert checksum(update / 'system.closure') == checksum(bundle / 'system.closure')
        try:
            export_system.export_update(read_json(spec_path)['system'], update)
        except FileExistsError:
            pass
        else:
            raise AssertionError('Update export overwrote an existing destination')
        plan = base / 'plan.json'
        with storage.locked():
            make_plan(storage, bundle, backup, base / 'fresh-plan.json')
        # An older recovery point requires an explicit choice, retained in the plan.
        with mounted(root, 'ext4', 'defaults') as mount:
            (mount / 'original-root').write_text('newer data deliberately excluded from the recovery point')
        with storage.locked():
            try:
                make_plan(storage, bundle, backup, plan)
            except ValueError as error:
                assert 'Backup no longer matches' in str(error)
            else:
                raise AssertionError('Stale backup accepted without an explicit choice')
            make_plan(storage, bundle, backup, plan, reuse_backup=True)
        assert read_json(plan)['reuseBackup'] is True
        password = base / 'password'
        password.write_bytes(b'$6$installer-test$' + b'x' * 86 + b'\n')
        password.chmod(0o600)
        installation = Installation(plan, test_image=True)
        before = checksum(image)
        try:
            installation.execute(password, 'wrong serial')
        except ValueError:
            pass
        else:
            raise AssertionError('Wrong confirmation accepted')
        assert checksum(image) == before
        # Interrupt after closure population; resume must never format again.
        with patch.object(Installation, 'provision', side_effect=RuntimeError('injected provisioning interruption')):
            try:
                installation.execute(password, identity['serial'])
            except RuntimeError as error:
                assert str(error) == 'injected provisioning interruption'
            else:
                raise AssertionError('Fault was not injected')
        storage.inspect()  # Also asserts that cleanup released every mount.
        assert read_json(installation.journal_path)['phase'] == 'populating'
        with patch.object(Installation, 'format_root', side_effect=AssertionError('resume reformatted root')):
            Installation(plan, test_image=True).execute(password, identity['serial'], resume=True)
        assert probe(root, 'TYPE') == profile
        assert read_json(installation.journal_path)['phase'] == 'complete'
        before_verify = checksum(image)
        Installation(plan, test_image=True).execute(None, identity['serial'], verify_only=True)
        assert checksum(image) == before_verify, 'verify modified the target'
        # Audit a real previously managed installation using its target Nix DB.
        from installer import audit_fat
        audit = audit_fat(storage, read_json(spec_path)['bootSettings'])
        assert set(audit['preserved']) == {'boot.scr', 'recovery.scr', 'default-cape.dtbo'}
        assert len(audit['managed']) == 8
        # Simulate a shutdown after the root write, before restoring FAT.
        def interrupted_copy(source, destination, *args):
            if Path(destination) == fat:
                raise RuntimeError('injected restoration interruption')
            return copy_range(source, destination, *args)
        with storage.locked(), patch('storage.copy_range', side_effect=interrupted_copy):
            try:
                storage.restore(backup, identity['serial'])
            except RuntimeError as error:
                assert str(error) == 'injected restoration interruption'
            else:
                raise AssertionError('Restoration fault was not injected')
        def resumed_copy(source, destination, *args):
            assert Path(destination) != root, 'resume rewrote the already restored root'
            return copy_range(source, destination, *args)
        with storage.locked(), patch('storage.copy_range', side_effect=resumed_copy):
            storage.restore(backup, identity['serial'], resume=True)
        assert checksum(image) == read_json(backup / 'backup.json')['imageSha256']
        with storage.locked(), patch('storage.copy_range', side_effect=AssertionError('rewrote a fully restored disk')):
            storage.restore(backup, identity['serial'], resume=True)
        with mounted(root, 'ext4', 'ro,noload') as mount:
            assert (mount / 'original-root').read_text() == 'restore must recover this filesystem'
        print(f'{profile}: fresh installation, interrupted install/restore resume, read-only verification, ownership audit and exact restoration passed.', flush=True)
    finally:
        run('losetup', '--detach', loop)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--systems', required=True, type=Path)
    args = parser.parse_args()
    systems = args.systems.resolve(strict=True)
    if os.geteuid() != 0:
        os.execvp('sudo', ['sudo', '-n', 'env', 'PATH=' + os.environ['PATH'], sys.executable,
                         str(Path(__file__).resolve()), '--systems', str(systems)])
    with tempfile.TemporaryDirectory(prefix='beaglev-installer-test-') as temporary:
        # Reproduce a root nix-develop session, where TMPDIR is private. Mount
        # targets must remain usable by nixos-install without chmodding it.
        with patch.object(tempfile, 'tempdir', temporary):
            for profile in ('ext4', 'btrfs'):
                base = Path(temporary) / profile
                base.mkdir()
                check_profile(systems / (profile + '.json'), profile, base)
                assert Path(temporary).stat().st_mode & 0o777 == 0o700


if __name__ == '__main__':
    main()
