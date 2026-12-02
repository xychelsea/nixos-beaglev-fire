"""Record FIT payload offsets and hashes for deployment and memory checks."""
import hashlib
import json
from pathlib import Path
import struct
import sys


def properties(blob):
    magic, total, structure, strings = struct.unpack_from(">4I", blob)
    if magic != 0xD00DFEED or total != len(blob):
        raise ValueError("Invalid FIT header")
    offset, path, result = structure, [], {}
    while True:
        token = struct.unpack_from(">I", blob, offset)[0]
        offset += 4
        if token == 1:
            end = blob.index(b"\0", offset)
            path.append(blob[offset:end].decode())
            offset = (end + 4) & ~3
        elif token == 2:
            path.pop()
        elif token == 3:
            size, name_offset = struct.unpack_from(">2I", blob, offset)
            offset += 8
            start = strings + name_offset
            name = blob[start:blob.index(b"\0", start)].decode()
            result[("/".join(path), name)] = (offset, blob[offset:offset + size])
            offset = (offset + size + 3) & ~3
        elif token == 4:
            continue
        elif token == 9:
            return result
        else:
            raise ValueError(f"Unknown FDT token {token}")


def make_manifest(directory, system, release, kernel, args):
    directory = Path(directory)
    fit = directory / "beaglev_fire-nixos.itb"
    blob = fit.read_bytes()
    props = properties(blob)
    components = {}
    for name in ("kernel", "base_fdt", "initrd"):
        offset, data = props[(f"/images/{name}", "data")]
        digest = hashlib.sha256(data).digest()
        if props[(f"/images/{name}/hash-1", "value")][1] != digest:
            raise ValueError(f"FIT hash mismatch: {name}")
        component = {"bytes": len(data), "fitOffset": offset, "sha256": digest.hex()}
        load = props.get((f"/images/{name}", "load"))
        if load:
            component["load"] = int.from_bytes(load[1], "big")
        components[name] = component
    # Linux Image header image_size includes the memory footprint, including BSS.
    header = Path(kernel).read_bytes()
    if header[56:60] != b"RSC\x05":
        raise ValueError("Expected a RISC-V Linux Image header")
    image_size = struct.unpack_from("<Q", header, 16)[0]
    if image_size < len(header):
        raise ValueError("Invalid RISC-V kernel memory size")
    components["kernel"]["uncompressedBytes"] = len(header)
    components["kernel"]["memoryBytes"] = image_size
    files = {
        p.name: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        for p in sorted(directory.iterdir()) if p.is_file()
    }
    manifest = {"system": system, "kernelRelease": release, "bootargs": args,
                "components": components, "files": files}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    make_manifest(*sys.argv[1:])
