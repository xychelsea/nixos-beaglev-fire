"""Release uploads must be bound to the checked-out source, not arbitrary metadata."""
import importlib.util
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
