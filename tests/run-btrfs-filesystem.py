"""Exercise Btrfs tools on a disposable image, never a physical device.

Run from nix develop after sudo -v. This tests the workstation kernel, not
RISC-V boot support. Root commands use sudo -n and fail instead of prompting.
"""
import contextlib
import os
from pathlib import Path
import subprocess
import tempfile


def run(*args, root=False, capture=False):
    command = [str(arg) for arg in args]
    if root:
        command = ["sudo", "-n", "env", "PATH=" + os.environ["PATH"], *command]
    return subprocess.run(command, check=True, text=True, capture_output=capture)


@contextlib.contextmanager
def mounted(source, destination, options):
    run("mount", "-o", options, source, destination, root=True)
    try:
        yield destination
    finally:
        run("umount", destination, root=True)


def main():
    run("sudo", "-n", "true")
    with tempfile.TemporaryDirectory(prefix="beaglev-btrfs-test-") as temporary:
        base = Path(temporary)
        disk = base / "test.img"
        with disk.open("wb") as output:
            output.truncate(1024 * 1024 * 1024)
        run("mkfs.btrfs", "-L", "beaglev-test", disk)
        top, root, nix, home = [base / name for name in ("top", "root", "nix", "home")]
        for directory in (top, root, nix, home):
            directory.mkdir()
        with mounted(disk, top, "loop,subvolid=5"):
            for name in ("@root", "@nix", "@home"):
                run("btrfs", "subvolume", "create", top / name, root=True)
        options = "loop,noatime,compress=zstd:3,subvol="
        with contextlib.ExitStack() as stack:
            for directory, name in ((root, "@root"), (nix, "@nix"), (home, "@home")):
                stack.enter_context(mounted(disk, directory, options + name))
                run("chown", str(os.getuid()), directory, root=True)
                (directory / "marker").write_text(name)
            # A compressible, non-sparse file makes actual compressed extents testable.
            data = b"BeagleV Fire compression test\n" * 65536
            with (nix / "compressed").open("wb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            report = run("compsize", "-b", nix / "compressed", root=True, capture=True).stdout
            print(report)
            zstd = next(line.split() for line in report.splitlines() if line.startswith("zstd"))
            assert int(zstd[2]) < int(zstd[3]), "No physical compression observed"
            run("btrfs", "subvolume", "snapshot", "-r", root, home / "root-snapshot", root=True)
            (root / "marker").write_text("changed")
            assert (home / "root-snapshot/marker").read_text() == "@root"
            run("btrfs", "subvolume", "delete", home / "root-snapshot", root=True)
            run("btrfs", "scrub", "start", "-B", "-r", root, root=True)
            run("btrfs", "device", "stats", "--check", root, root=True)
        # Check durable data after every mount has been released.
        for directory, name in ((root, "@root"), (nix, "@nix"), (home, "@home")):
            with mounted(disk, directory, options + name):
                assert (directory / "marker").read_text() == ("changed" if name == "@root" else name)
                if name == "@nix":
                    assert (directory / "compressed").read_bytes() == data
        print("Disposable Btrfs subvolume, compression, snapshot, scrub, and remount tests passed.")


if __name__ == "__main__":
    main()
