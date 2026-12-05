#!/usr/bin/env python3
"""Import or verify the pinned VIPLite runtime without diagnostic models."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "package/orangepi-viplite/manifest.json"
SPEC = importlib.util.spec_from_file_location("npu_assets", ROOT / "scripts/import-npu-assets.py")
NPU = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(NPU)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def relative(name):
    path = PurePosixPath(name)
    require(bool(path.parts) and not path.is_absolute() and ".." not in path.parts and str(path) == name,
            f"Unsafe asset path: {name}")
    return path


def verify_bytes(item, data):
    require(len(data) == item["size"], f"Size mismatch: {item['path']}")
    require(hashlib.sha256(data).hexdigest() == item["sha256"], f"SHA256 mismatch: {item['path']}")


def metadata(manifest):
    return {
        "SHA256SUMS": "".join(f"{x['sha256']}  {x['path']}\n" for x in manifest["files"]),
        "PROVENANCE.json": json.dumps({
            "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
            "source": manifest["source"], "runtime_version": manifest["runtime_version"],
            "redistribution": manifest["redistribution"]}, indent=2) + "\n"
    }


def check(destination, manifest):
    require(destination.is_dir() and not destination.is_symlink(), "Expected a real asset directory")
    expected = set()
    for item in manifest["files"]:
        name = item["path"]
        relative(name)
        require(name.startswith("rootfs/"), f"Unexpected payload prefix: {name}")
        require(name not in expected, f"Duplicate payload: {name}")
        expected.add(name)
        path = destination / name
        require(path.is_file() and not path.is_symlink(), f"Expected regular file: {name}")
        require(path.resolve(strict=True).is_relative_to(destination.resolve()), f"Asset escapes root: {name}")
        verify_bytes(item, path.read_bytes())
        require(path.stat().st_mode & 0o777 == int(item["mode"], 8), f"Mode mismatch: {name}")
        NPU.verify_elf(path)
    actual = {str(p.relative_to(destination)) for p in (destination / "rootfs").rglob("*")
              if p.is_file() or p.is_symlink()}
    require(actual == expected, f"Unexpected/missing runtime paths: {sorted(actual ^ expected)}")
    for name, content in metadata(manifest).items():
        path = destination / name
        require(path.is_file() and not path.is_symlink() and path.read_text() == content,
                f"Metadata mismatch: {name}")


def import_assets(destination, manifest, source_tree):
    if destination.exists() or destination.is_symlink():
        check(destination, manifest)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".viplite-import-", dir=destination.parent) as scratch:
        staging = Path(scratch) / "assets"
        staging.mkdir()
        for item in manifest["files"]:
            source = relative(item["source"])
            if source_tree:
                path = source_tree / source
                require(path.is_file() and not path.is_symlink(), f"Expected source file: {source}")
                require(path.resolve().is_relative_to(source_tree.resolve()), f"Source escapes root: {source}")
                data = path.read_bytes()
            else:
                with urllib.request.urlopen(manifest["source"]["base_url"] + str(source), timeout=30) as response:
                    data = response.read(item["size"] + 1)
            verify_bytes(item, data)
            path = staging / relative(item["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(int(item["mode"], 8))
        for name, content in metadata(manifest).items():
            (staging / name).write_text(content)
        check(staging, manifest)
        require(not destination.exists() and not destination.is_symlink(), "Destination appeared during import")
        staging.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=ROOT / ".local-viplite-assets")
    parser.add_argument("--source-tree", type=Path, help="reuse an existing pinned NPU diagnostic asset tree")
    parser.add_argument("--check", action="store_true", help="verify without downloads or writes")
    parser.add_argument("--sysroot", type=Path, help="also verify exact target dependency and symbol closure")
    parser.add_argument("--readelf", default=shutil.which("readelf"))
    args = parser.parse_args()
    if args.sysroot and not args.readelf:
        parser.error("--sysroot requires readelf or --readelf PATH")
    try:
        manifest = json.loads(MANIFEST.read_text())
        require(manifest["schema_version"] == 1, "Unsupported manifest version")
        if args.check:
            check(args.destination, manifest)
        else:
            import_assets(args.destination, manifest, args.source_tree)
        if args.sysroot:
            elf_assets = [str(PurePosixPath(x["path"]).relative_to("rootfs")) for x in manifest["files"]]
            NPU.verify_dependencies(args.destination / "rootfs", args.sysroot, args.readelf, elf_assets)
        print(f"Verified {len(manifest['files'])} pinned VIPLite runtime files at {args.destination}")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"VIPLite asset import failed: {error}\n")


if __name__ == "__main__":
    main()
