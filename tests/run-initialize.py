"""Whole-device initialization tests, restricted to loop devices created here.

Run in nix develop after sudo -v; --systems adds real ext4/Btrfs installation.
"""
import argparse
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'packages/installer'))
import initialize as init
from installer import Installation, export_bundle, make_plan
from storage import checksum, mounted, output, read_json, run, save


def rejected(fn, message):
    try:
        fn()
    except ValueError as error:
        assert message in str(error), str(error)
    else:
        raise AssertionError('Expected rejection: ' + message)


def check(firmware, base, spec=None):
    image = base / 'disk.img'
    with image.open('wb') as stream:
        stream.truncate(3 * 1024**3)
    loop = output('losetup', '--find', '--show', '--partscan', image).strip()
    try:
        # Model /dev/disk/by-id with no partition aliases while the disk is locked.
        alias = base / 'usb-board-0:0'
        alias.symlink_to(loop)
        disk = init.Disk(alias, test_image=True)
        serial = disk.inspect()['serial']
        plan = base / 'initialize.json'
        with disk.locked(), redirect_stdout(io.StringIO()):
            init.plan_initialize(disk, firmware, plan)
        if spec:
            # Match the public fixture system; real users build after initialization.
            data = read_json(plan)
            data['firmwareUUID'] = read_json(spec)['bootSettings']['firmwareUUID']
            save(plan, data)
        initializer = init.Initialization(plan, test_image=True)
        rejected(lambda: initializer.execute('wrong-device'), 'serial')
        checkpoint = init.Initialization.checkpoint
        for index, phase in enumerate(('partitioning', 'payload', 'fat')):
            def interrupt(self, value):
                checkpoint(self, value)
                if value == phase:
                    raise RuntimeError('injected interruption at ' + phase)
            with patch.object(init.Initialization, 'checkpoint', interrupt):
                try:
                    init.Initialization(plan, test_image=True).execute(serial, resume=index > 0)
                except RuntimeError as error:
                    assert 'injected interruption' in str(error)
                else:
                    raise AssertionError('Missing interruption')
        # Replay the interrupted GPT discovery path with the table already written.
        initializer.journal = read_json(initializer.journal_path)
        initializer.checkpoint('partitioning')
        # Interrupt after formatting FAT but before its contents are complete.
        with patch.object(initializer, 'partition', side_effect=AssertionError('rewrote existing GPT')), \
                patch.object(init.shutil, 'copyfile', side_effect=RuntimeError('partial FAT')):
            try:
                initializer.execute(serial, resume=True)
            except RuntimeError as error:
                assert str(error) == 'partial FAT'
            else:
                raise AssertionError('Missing FAT interruption')
        assert all(node.parent == Path('/dev') for node in initializer.nodes)
        initializer.execute(serial, resume=True)
        # The receipt must match the backing image, even after a fresh attachment.
        assert read_json(initializer.receipt_path)['protected'] == initializer.storage.protected(image)
        before = checksum(image)
        initializer.execute(serial, verify_only=True)
        assert before == checksum(image), 'Verification wrote to the disk'
        with mounted(initializer.nodes[1], 'vfat', 'ro'):
            rejected(disk.inspect, 'unmounted')
        # A checksum mismatch must not be accepted as an initialized device.
        with initializer.nodes[0].open('r+b') as stream:
            original = stream.read(1); stream.seek(0); stream.write(bytes([original[0] ^ 1]))
        rejected(lambda: initializer.execute(serial, verify_only=True), 'Payload')
        with initializer.nodes[0].open('r+b') as stream:
            stream.write(original)
        initializer.execute(serial, verify_only=True)
        if spec:
            bundle = base / 'bundle'
            export_bundle(spec, bundle)
            install_plan = base / 'install.json'
            with initializer.storage.locked(), redirect_stdout(io.StringIO()):
                make_plan(initializer.storage, bundle, None, install_plan, initialized=initializer.receipt_path)
            password = base / 'password'
            password.write_text('$6$fixture$' + 'a' * 86 + '\n'); password.chmod(0o600)
            installation_checkpoint = Installation.checkpoint
            for index, phase in enumerate(('populating', 'initialized')):
                def interrupt_install(self, value):
                    installation_checkpoint(self, value)
                    if value == phase:
                        raise RuntimeError('injected install interruption')
                with patch.object(Installation, 'checkpoint', interrupt_install):
                    try:
                        Installation(install_plan, test_image=True).execute(password, serial, resume=index > 0)
                    except RuntimeError as error:
                        assert 'injected install' in str(error)
                    else:
                        raise AssertionError('Missing installation interruption')
            with patch.object(Installation, 'format_root', side_effect=AssertionError('reformatted root')):
                Installation(install_plan, test_image=True).execute(password, serial, resume=True)
            before = checksum(image)
            Installation(install_plan, test_image=True).execute(None, serial, verify_only=True)
            assert before == checksum(image), 'Installation verify wrote to disk'
            rejected(lambda: initializer.execute(serial, resume=True), 'installation has started')
        # Model an older payload for the replacement test.
        with initializer.nodes[0].open('r+b') as stream:
            stream.write(b'old payload')
            stream.flush()
            os.fsync(stream.fileno())
        backup = base / 'backup'
        with disk.locked():
            init.backup_disk(disk, backup)
        expected = checksum(image)
        replacement = base / 'replace.json'
        with disk.locked(), redirect_stdout(io.StringIO()):
            rejected(lambda: init.plan_initialize(disk, firmware, replacement), 'not demonstrably blank')
            init.plan_initialize(disk, firmware, replacement, replace=True, backup=backup)
        replacement_init = init.Initialization(replacement, test_image=True)
        def cache_old_payload(self, value):
            checkpoint(self, value)
            if value == 'payload':
                # A read through the whole disk can cache data that is about
                # to change through the independent partition device.
                checksum(self.disk.device, 0, 5 * init.MIB)
        with patch.object(init.Initialization, 'checkpoint', cache_old_payload):
            replacement_init.execute(serial)
        assert read_json(replacement_init.receipt_path)['protected'] == replacement_init.storage.protected(image)
        actual_copy = init.copy_range
        copies = 0
        def interrupt_restore(*args):
            nonlocal copies
            copies += 1
            if copies == 3:
                raise RuntimeError('interrupted restore')
            return actual_copy(*args)
        with disk.locked(), patch.object(init, 'copy_range', interrupt_restore):
            try:
                init.restore_disk(disk, backup, serial)
            except RuntimeError as error:
                assert str(error) == 'interrupted restore'
            else:
                raise AssertionError('Missing restore interruption')
        with disk.locked():
            init.restore_disk(disk, backup, serial, resume=True)
        assert checksum(image) == expected, 'Full-device restoration mismatch'
        with disk.locked(), patch.object(init, 'copy_range', side_effect=AssertionError('rewrote restored data')):
            init.restore_disk(disk, backup, serial, resume=True)
        print('PASS: initialization, interrupted writes, replacement, exact restore' +
              (' and real ' + read_json(spec)['fileSystems']['/']['fsType'] + ' NixOS installation' if spec else ''))
    finally:
        run('losetup', '--detach', loop)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firmware', type=Path, required=True)
    parser.add_argument('--systems', type=Path)
    args = parser.parse_args()
    if os.geteuid() != 0:
        os.execvp('sudo', ['sudo', '-n', 'env', 'PATH=' + os.environ['PATH'], sys.executable,
                          str(Path(__file__).resolve()), *sys.argv[1:]])
    with tempfile.TemporaryDirectory(prefix='beaglev-initialize-test-') as temporary:
        for profile in (('ext4', 'btrfs') if args.systems else ('bootstrap',)):
            base = Path(temporary) / profile
            base.mkdir()
            check(args.firmware.resolve(strict=True), base,
                  args.systems.resolve(strict=True) / (profile + '.json') if args.systems else None)


if __name__ == '__main__':
    main()
