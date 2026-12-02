"""Run the lifecycle integration test on a new, disposable 128 MiB FAT image.

Run `sudo -v` first, then `nix develop --command python3 tests/run-fat-lifecycle.py`.
Only the temporary image is mounted; this never opens the board's storage.
"""
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    repository = Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory(prefix="beaglev-fat-test-") as temporary:
        root = Path(temporary)
        disk = root / "test.img"
        mount = root / "mount"
        mount.mkdir()
        with disk.open("wb") as stream:
            stream.truncate(128 * 1024 * 1024)
        subprocess.run(["mkfs.vfat", "-F", "32", "-i", "1234ABCD", str(disk)], check=True)
        subprocess.run(["sudo", "-n", "mount", "-o", "loop", str(disk), str(mount)], check=True)
        try:
            subprocess.run([
                "sudo", "-n", "env", "PATH=" + os.environ["PATH"],
                "BEAGLEV_TEST_FAT=" + str(mount),
                "python3", "-m", "unittest", "discover", "-s", "tests",
                "-p", "test_lifecycle.py", "-k", "real_fat", "-v",
            ], cwd=repository, check=True)
        finally:
            subprocess.run(["sudo", "-n", "umount", str(mount)], check=True)


if __name__ == "__main__":
    main()
