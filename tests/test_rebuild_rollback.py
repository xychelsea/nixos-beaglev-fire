"""Exercise the maintenance guide's rollback command against pinned nixos-rebuild.

External commands are intercepted, so no real profile or running system changes.
Any attempt to build or evaluate a system configuration fails this test.
"""
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import nixos_rebuild


class RebuildRollbackTests(unittest.TestCase):
    def test_documented_rollback_needs_no_local_configuration(self):
        guide = (Path(__file__).resolve().parent.parent / "docs/maintenance.md").read_text()
        match = re.search(r"^sudo (nixos-rebuild boot --rollback[^\n]*)$", guide, re.M)
        self.assertIsNotNone(match)
        calls = []
        with tempfile.TemporaryDirectory() as temporary:
            def run(argv, **kwargs):
                argv = list(map(str, argv))
                calls.append(argv)
                if argv == ["nix-instantiate", "--find-file", "nixos-system"]:
                    return subprocess.CompletedProcess(argv, 1, "", "")
                if argv == ["nix-instantiate", "--find-file", "nixpkgs"]:
                    return subprocess.CompletedProcess(argv, 0, temporary + "\n", "")
                if argv == ["test", "-d", "/run/systemd/system"]:
                    return subprocess.CompletedProcess(argv, 1, "", "")
                if argv in (["nix-env", "--rollback", "-p", "/nix/var/nix/profiles/system"],
                            ["/nix/var/nix/profiles/system/bin/switch-to-configuration", "boot"]):
                    return subprocess.CompletedProcess(argv, 0, "", "")
                self.fail(f"Unexpected external command (configuration-free rollback required): {argv}")

            with patch("subprocess.run", side_effect=run):
                nixos_rebuild.execute(shlex.split(match.group(1)))
        rollback = ["nix-env", "--rollback", "-p", "/nix/var/nix/profiles/system"]
        activate = ["/nix/var/nix/profiles/system/bin/switch-to-configuration", "boot"]
        self.assertEqual(calls.count(rollback), 1)
        self.assertEqual(calls.count(activate), 1)
        self.assertLess(calls.index(rollback), calls.index(activate))


if __name__ == "__main__":
    unittest.main()
