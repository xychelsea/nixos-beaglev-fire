"""Prepare public candidate metadata and cache only explicitly selected outputs.

Run from a clean repository checkout. Upload credentials belong in the process
environment, never in command arguments or generated metadata.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

DOCUMENTATION_FILES = (
    "README.md",
    "docs/installation.md",
    "docs/maintenance.md",
    "docs/development.md",
)

OUTPUTS = {
    "kernel": "packages.x86_64-linux.kernel",
    "kernel-modules": "packages.x86_64-linux.kernel-modules",
    "kernel-dev": "packages.x86_64-linux.kernel.dev",
    "kernel-config": "packages.x86_64-linux.kernel-config",
    "source": "packages.x86_64-linux.source",
    "ext4": "nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel",
    "btrfs": "nixosConfigurations.beaglev-fire-btrfs-cross.config.system.build.toplevel",
    "fit-ext4": "packages.x86_64-linux.fit-image",
    "fit-btrfs": "packages.x86_64-linux.fit-image-btrfs",
    "installer": "packages.x86_64-linux.installer",
    "recovery-kit": "packages.x86_64-linux.recovery-kit",
    "diagnostics": "packages.x86_64-linux.boot-test",
    "dev-shell": "devShells.x86_64-linux.default",
    "cross-stdenv": "nixosConfigurations.beaglev-fire-cross.pkgs.stdenv",
    "validation-systems": "checks.x86_64-linux.installer-systems",
    "build-inputs": "packages.x86_64-linux.release-build-inputs",
    "release-root": "packages.x86_64-linux.release",
}


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def revision():
    if output("git", "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Candidate evidence requires a clean checkout")
    return output("git", "rev-parse", "HEAD")


def read_config():
    config = json.loads(Path("release/config.json").read_text())
    cache = config["cache"]
    if not re.fullmatch(r"[a-z0-9-]+", cache["name"]):
        raise ValueError("Invalid cache name")
    if cache["url"] != f"https://{cache['name']}.cachix.org":
        raise ValueError("Cache URL does not match its name")
    if not re.fullmatch(re.escape(cache["name"]) + r"\.cachix\.org-1:[A-Za-z0-9+/]{43}=", cache["publicKey"]):
        raise ValueError("Invalid cache signing key")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?", config["version"]):
        raise ValueError("Invalid release version")
    return config


def checksums(directory):
    lines = []
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.name != "SHA256SUMS":
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            lines.append(f"{digest}  {path.name}\n")
    (directory / "SHA256SUMS").write_text("".join(lines))


def documentation_archive(directory):
    # Explicit public inputs prevent local files from entering release assets.
    # Normalize metadata so archives do not depend on checkout times or owners.
    with (directory / "documentation.tar.gz").open("xb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
                for name in sorted(DOCUMENTATION_FILES):
                    path = Path(name)
                    if path.is_symlink() or not path.is_file():
                        raise ValueError("Expected a regular documentation file: " + name)
                    data = path.read_bytes()
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    info.mode = 0o644
                    archive.addfile(info, io.BytesIO(data))


def prepare(directory):
    commit = revision()
    config = read_config()
    directory.mkdir(parents=True, exist_ok=False)
    paths = {}
    # Named result links protect outputs during preparation and upload.
    for name, attribute in OUTPUTS.items():
        path = output("nix", "build", ".#" + attribute, "--print-out-paths",
                      "--out-link", f"result-release-{name}")
        if not re.fullmatch(r"/nix/store/[a-z0-9]{32}-[^/\s]+", path):
            raise ValueError("Expected exactly one store output for " + name)
        paths[name] = {"attribute": attribute, "path": path}
    lock = json.loads(Path("flake.lock").read_text())
    manifest = {
        "version": 1, "release": config["version"], "revision": commit,
        "flakeLockSha256": hashlib.sha256(Path("flake.lock").read_bytes()).hexdigest(),
        "nixVersion": output("nix", "--version"),
        "nixpkgsRevision": lock["nodes"]["nixpkgs"]["locked"]["rev"],
        "kernelRelease": output("nix", "eval", "--raw", ".#kernel.modDirVersion"),
        "cache": config["cache"], "supported": config["supported"], "outputs": paths,
        "workflowRun": os.environ.get("GITHUB_RUN_ID"),
        "validation": "See the matching full-build evidence and physical validation report; this manifest alone is not a test result.",
    }
    (directory / "release-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for name in ("README.md", "flake.lock", "LICENSE", "LICENSE-MIT"):
        shutil.copyfile(name, directory / name)
    documentation_archive(directory)
    checksums(directory)


def push(directory):
    commit = revision()
    config = read_config()
    manifest = json.loads((directory / "release-manifest.json").read_text())
    if (manifest["revision"] != commit or manifest["cache"] != config["cache"]
            or manifest["release"] != config["version"]
            or manifest["flakeLockSha256"] != hashlib.sha256(Path("flake.lock").read_bytes()).hexdigest()
            or set(manifest["outputs"]) != set(OUTPUTS)):
        raise ValueError("Candidate metadata does not match this checkout")
    # Derive paths again from the checkout instead of trusting metadata paths.
    for name, item in manifest["outputs"].items():
        if item["attribute"] != OUTPUTS[name] or item["path"] != output(
                "nix", "eval", "--raw", ".#" + OUTPUTS[name] + ".outPath"):
            raise ValueError("Candidate output mismatch: " + name)
    cache = config["cache"]["name"]
    root = manifest["outputs"]["release-root"]["path"]
    closure = set(output("nix-store", "--query", "--requisites", root).splitlines())
    if not all(item["path"] in closure for item in manifest["outputs"].values()):
        raise ValueError("Release retention root does not reference every selected output")
    pin = f"{config['version']}-{commit[:12]}"
    subprocess.run(["cachix", "push", cache, root], check=True)
    subprocess.run(["cachix", "pin", cache, pin, root, "--keep-revisions", "1"], check=True)
    pins = {"release-root": pin}
    (directory / "cache-pins.json").write_text(json.dumps({"revision": commit, "pins": pins}, indent=2) + "\n")
    checksums(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "push"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        (prepare if args.action == "prepare" else push)(args.output)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Release preparation failed: {error}\n")


if __name__ == "__main__":
    main()
