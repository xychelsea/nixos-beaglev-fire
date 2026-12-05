"""Export a completed lifecycle-enabled system for authenticated offline import.

Usage: python3 tools/export-system.py result-system artifacts/update-a
The destination must not already exist. No board connection is made.
"""
import argparse
import hashlib
from pathlib import Path
import subprocess


def export_closure(system, archive):
    """Shared by update exports and complete installation bundles."""
    closure = subprocess.run(["nix-store", "--query", "--requisites", str(system)],
                             check=True, capture_output=True, text=True).stdout.splitlines()
    with Path(archive).open("xb") as output:
        subprocess.run(["nix-store", "--export", *closure], check=True, stdout=output)
    return closure


def export_update(system, destination):
    system = Path(system).resolve(strict=True)
    destination = Path(destination)
    if system.parent != Path("/nix/store") or not (system / "sw/bin/beaglev-fire-boot").is_file():
        raise ValueError("Expected a completed NixOS system with the lifecycle module enabled")
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    archive = destination / "system.closure"
    export_closure(system, archive)
    record = destination / "system-path"
    record.write_text(str(system) + "\n")
    lines = []
    for path in (archive, record):
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        lines.append(f"{checksum}  {path.name}\n")
    (destination / "SHA256SUMS").write_text("".join(lines))
    print(f"Exported {system} to {destination}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("system", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        export_update(args.system, args.destination)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Export failed: {error}\n")


if __name__ == "__main__":
    main()
