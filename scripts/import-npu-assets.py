#!/usr/bin/env python3
"""Import the pinned vendor NPU diagnostic into ignored local storage."""

import argparse
import hashlib
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import urllib.request


REVISION = "dbb47d7342b5e802bd96108c95dfdcdc4ea249c0"
BASE_URL = (
    "https://raw.githubusercontent.com/orangepi-xunlong/rk-rootfs-build/"
    + REVISION
    + "/npu/"
)
ASSETS = {
    "usr/lib/libNBGlinker.so": (174560, "de93bb4a7d86af67bc4ca597d12228b9b21b062601b18f33ca30393a2af4a842"),
    "usr/lib/libVIPhal.so": (39248, "648444a26a1aeaec0182c0ba348b7a453134b8ccdf8282a211ce4c0f5e5e51a0"),
    "opt/vpm_run/vpm_run": (38696, "dbcea3266070d51a4e0b3aac19540814d065f3727a6045ee96e25f9464371407"),
    "opt/vpm_run/sample.txt": (53, "d4b17023e90a99561735240e5ba4de8090d51f99e5d6b7dd68b9336afb490017"),
    "opt/vpm_run/network_binary.nb": (964224, "fc0d50bdc863e4dfc74eef6dad9d34655c560e759a2f426979a01c505fa9b95f"),
    "opt/vpm_run/input_0.dat": (150528, "d38c22c2007db314572c9ddfeb513a9f3d11ec99e8deec0f65bc91481502f1b9"),
}
ELF_ASSETS = ("usr/lib/libNBGlinker.so", "usr/lib/libVIPhal.so", "opt/vpm_run/vpm_run")


def verify_bytes(name, data):
    size, digest = ASSETS[name]
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"size or SHA256 mismatch: {name}")


def verify_elf(path):
    with path.open("rb") as source:
        header = source.read(20)
    if len(header) != 20 or header[:6] != b"\x7fELF\x02\x01":
        raise ValueError(f"expected little-endian ELF64: {path}")
    if struct.unpack_from("<HH", header, 16) not in ((2, 183), (3, 183)):
        raise ValueError(f"expected AArch64 executable or shared library: {path}")


def verify_assets(destination):
    for name in ASSETS:
        path = destination / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected regular asset file: {path}")
        verify_bytes(name, path.read_bytes())
    for name in ELF_ASSETS:
        verify_elf(destination / name)


def readelf_output(readelf, path, *options):
    return subprocess.check_output(
        [readelf, "--wide", *options, str(path)], text=True, stderr=subprocess.STDOUT
    )


def symbols(output):
    imports, exports = set(), set()
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 8 or not fields[0].rstrip(":").isdigit():
            continue
        name = fields[7].replace("@@", "@")
        if fields[6] == "UND":
            if fields[4] != "WEAK":
                imports.add(name)
        elif fields[4] in ("GLOBAL", "WEAK"):
            exports.add(name)
            exports.add(name.split("@", 1)[0])
    return imports, exports


def verify_dependencies(destination, sysroot, readelf, elf_assets=None):
    if elf_assets is None:
        elf_assets = ELF_ASSETS
    sysroot = sysroot.resolve(strict=True)
    local_lib = (destination / "usr/lib").resolve(strict=True)
    search = ((local_lib, local_lib), (sysroot / "lib", sysroot), (sysroot / "usr/lib", sysroot))

    def find_library(name):
        if "/" in name:
            raise ValueError(f"unexpected dependency path: {name}")
        for directory, boundary in search:
            candidate = directory / name
            if candidate.exists():
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(boundary):
                    raise ValueError(f"library escapes its root: {candidate}")
                return resolved
        raise ValueError(f"missing target dependency: {name}")

    pending = [(destination / name).resolve() for name in elf_assets]
    checked, required, provided = set(), {}, set()
    while pending:
        path = pending.pop()
        if path in checked:
            continue
        checked.add(path)
        verify_elf(path)
        dynamic = readelf_output(readelf, path, "--dynamic")
        for name in re.findall(r"\(NEEDED\).*\[([^]]+)\]", dynamic):
            pending.append(find_library(name))
        imports, exports = symbols(readelf_output(readelf, path, "--dyn-syms"))
        required[path] = imports
        provided.update(exports)
        if path.name == "vpm_run":
            headers = readelf_output(readelf, path, "--program-headers")
            if "Requesting program interpreter: /lib/ld-linux-aarch64.so.1]" not in headers:
                raise ValueError("unexpected vpm_run ELF interpreter")
            verify_elf(sysroot / "lib/ld-linux-aarch64.so.1")
    unresolved = [
        f"{path.name}: {name}"
        for path, imports in required.items()
        for name in sorted(imports - provided)
    ]
    if unresolved:
        raise ValueError("unresolved target symbols: " + ", ".join(unresolved))
    print(f"PASS: {len(checked)} AArch64 ELF files, dependency and symbol-version closure")


def write_metadata(destination):
    (destination / "SHA256SUMS").write_text(
        "".join(f"{digest}  {name}\n" for name, (_, digest) in ASSETS.items())
    )
    (destination / "PROVENANCE.txt").write_text(
        f"Source: {BASE_URL}\n"
        "Local diagnostic assets only. Redistribution rights remain unresolved.\n"
        "The sample has no golden output; execution does not establish accuracy.\n"
    )


def import_assets(destination):
    if destination.exists():
        verify_assets(destination)
        write_metadata(destination)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".npu-import-", dir=destination.parent) as scratch:
        staging = Path(scratch) / "assets"
        for name, (size, _) in ASSETS.items():
            with urllib.request.urlopen(BASE_URL + name, timeout=30) as response:
                data = response.read(size + 1)
            verify_bytes(name, data)
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o755 if name == "opt/vpm_run/vpm_run" else 0o644)
        verify_assets(staging)
        write_metadata(staging)
        if destination.exists():
            raise ValueError(f"destination appeared during import: {destination}")
        staging.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=Path(__file__).resolve().parents[1] / "tmp/npu-assets")
    parser.add_argument("--check", action="store_true", help="verify local files without downloading")
    parser.add_argument("--sysroot", type=Path, help="also check exact target library and symbol closure")
    parser.add_argument("--readelf", default=shutil.which("readelf"))
    args = parser.parse_args()
    if args.sysroot and not args.readelf:
        parser.error("--sysroot requires readelf or --readelf PATH")
    try:
        if args.check:
            verify_assets(args.destination)
        else:
            import_assets(args.destination)
        print(f"PASS: {len(ASSETS)} pinned assets and three AArch64 ELF headers at {args.destination}")
        if args.sysroot:
            verify_dependencies(args.destination, args.sysroot, args.readelf)
        else:
            print("Target dependency closure not checked; use --sysroot before device execution")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"NPU asset check failed: {error}\n")


if __name__ == "__main__":
    main()
