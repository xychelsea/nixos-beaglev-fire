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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("system", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    system = args.system.resolve(strict=True)
    if system.parent != Path("/nix/store") or not (system / "sw/bin/beaglev-fire-boot").is_file():
        parser.error("Expected a completed NixOS system with the lifecycle module enabled")
    args.destination.mkdir(parents=True, exist_ok=False)
    archive = args.destination / "system.closure"
    export_closure(system, archive)
    record = args.destination / "system-path"
    record.write_text(str(system) + "\n")
    lines = []
    for path in (archive, record):
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        lines.append(f"{checksum}  {path.name}\n")
    (args.destination / "SHA256SUMS").write_text("".join(lines))
    print(f"Exported {system} to {args.destination}")


if __name__ == "__main__":
    main()
