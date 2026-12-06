"""Release uploads must be bound to the checked-out source, not arbitrary metadata."""
import importlib.util
from contextlib import chdir
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('release', ROOT / 'tools/release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseTests(unittest.TestCase):
    def test_upstream_dependencies_are_retained_through_project_root(self):
        config = {'version': 'v0.4.0-alpha.1', 'cache': {'name': 'fixture'}}
        attributes = {'upstream': 'packages.x86_64-linux.upstream', 'release-root': 'packages.x86_64-linux.release'}
        paths = {'upstream': '/nix/store/upstream', 'release-root': '/nix/store/project-root'}
        with tempfile.TemporaryDirectory() as temp, chdir(temp):
            directory = Path(temp)
            Path('flake.lock').write_bytes(b'fixture')
            manifest = {
                'revision': 'a' * 40, 'release': config['version'], 'cache': config['cache'],
                'flakeLockSha256': hashlib.sha256(b'fixture').hexdigest(),
                'outputs': {name: {'attribute': attr, 'path': paths[name]} for name, attr in attributes.items()},
            }
            (directory / 'release-manifest.json').write_text(json.dumps(manifest))
            for complete in (False, True):
                def query(*args):
                    if args[0] == 'nix-store':
                        return '\n'.join(paths.values()) if complete else paths['release-root']
                    return next(paths[name] for name, attr in attributes.items() if args[-1] == '.#' + attr + '.outPath')
                with patch.object(release, 'revision', return_value='a' * 40), \
                        patch.object(release, 'read_config', return_value=config), \
                        patch.object(release, 'OUTPUTS', attributes), \
                        patch.object(release, 'output', side_effect=query), \
                        patch.object(release.subprocess, 'run') as commands:
                    if not complete:
                        with self.assertRaisesRegex(ValueError, 'every selected output'):
                            release.push(directory)
                        commands.assert_not_called()
                    else:
                        release.push(directory)
                        pinned = [call.args[0][4] for call in commands.call_args_list if call.args[0][1] == 'pin']
                        self.assertEqual(pinned, [paths['release-root']])

    def test_changed_candidate_cannot_upload(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / 'release-manifest.json').write_text(json.dumps({'revision': 'old'}))
            with patch.object(release, 'revision', return_value='new'), \
                    patch.object(release, 'read_config', return_value={}), \
                    patch.object(release.subprocess, 'run') as upload:
                with self.assertRaisesRegex(ValueError, 'does not match'):
                    release.push(directory)
                upload.assert_not_called()

    def test_dirty_checkout_cannot_prepare_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp) / 'evidence'
            with patch.object(release, 'output', return_value=' M flake.lock'):
                with self.assertRaisesRegex(ValueError, 'clean checkout'):
                    release.prepare(destination)
            self.assertFalse(destination.exists())


if __name__ == '__main__':
    unittest.main()
