"""Shared, deterministic FIT construction for Nix builds and on-board installs."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile

from manifest import make_manifest
from gpio_compat import gpio_script

HERE = Path(__file__).resolve().parent


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def relative_path(value):
    path = PurePosixPath(value)
    if (not re.fullmatch(r"[-a-zA-Z0-9_./]+", value)
            or path.is_absolute() or ".." in path.parts
            or str(path) != value):
        raise ValueError("Invalid boot artifact path")
    return value


def bootargs(system, params):
    if not isinstance(params, list) or not all(isinstance(p, str) for p in params):
        raise ValueError("kernelParams must be a string list")
    args = " ".join(params + [f"init={system}/init"])
    if not re.fullmatch(r"[-a-zA-Z0-9_./=,:+@% ]+", args):
        raise ValueError("Unsupported U-Boot shell characters in boot arguments")
    if any(word.startswith("init=") for p in params for word in p.split()):
        raise ValueError("FIT builder owns init=")
    return args


def script_bytes(args, fit_path, fit_size, gpio_compatibility=False):
    relative_path(fit_path)
    if type(gpio_compatibility) is not bool:
        raise ValueError("Invalid GPIO compatibility setting")
    return (HERE / "boot.cmd.in").read_text().replace(
        "@GPIO_COMPATIBILITY@", gpio_script() if gpio_compatibility else "").replace(
        "@BOOTARGS@", args).replace("@FIT_PATH@", fit_path).replace("@FIT_SIZE@", hex(fit_size)).encode()


def compile_script(data, destination):
    destination = Path(destination)
    with tempfile.TemporaryDirectory(prefix="beaglev-script-") as directory:
        source = Path(directory) / "boot.cmd"
        source.write_bytes(data)
        run("mkimage", "-A", "riscv", "-T", "script", "-C", "none",
            "-n", "BeagleV Fire NixOS", "-d", source, destination,
            env={**os.environ, "SOURCE_DATE_EPOCH": "315532800"},
            stdout=subprocess.DEVNULL)
    if destination.stat().st_size > 65536:
        raise ValueError("U-Boot script exceeds the 64 KiB buffer")


def build(output, system, kernel, initrd, dtb, release, params,
          fit_path="beaglev_fire-nixos.itb", gpio_compatibility=False):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("FIT output directory must be empty")
    args = bootargs(str(system), params)
    with tempfile.TemporaryDirectory(prefix="beaglev-fit-") as directory:
        work = Path(directory)
        with (work / "Image.gz").open("wb") as compressed:
            run("gzip", "-n", "-9", "-c", kernel, stdout=compressed)
        shutil.copyfile(dtb, work / "board.dtb")
        shutil.copyfile(initrd, work / "initrd")
        shutil.copyfile(HERE / "fit-image.its", work / "fit-image.its")
        fit = output / "beaglev_fire-nixos.itb"
        run("mkimage", "-f", "fit-image.its", fit, cwd=work,
            env={**os.environ, "SOURCE_DATE_EPOCH": "315532800"})
        with (output / "fit-info.txt").open("w") as info:
            run("dumpimage", "-l", fit, stdout=info)
    script = script_bytes(args, fit_path, fit.stat().st_size, gpio_compatibility)
    (output / "nixos_boot.cmd").write_bytes(script)
    compile_script(script, output / "nixos_boot.scr")
    return make_manifest(output, str(system), release, kernel, args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpio-compatibility", action="store_true")
    for name in ("output", "system", "kernel", "dtb", "release", "kernel-params-json"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    build(args.output, args.system, args.kernel, Path(args.system) / "initrd",
          args.dtb, args.release, json.loads(Path(args.kernel_params_json).read_text()),
          gpio_compatibility=args.gpio_compatibility)


if __name__ == "__main__":
    main()
