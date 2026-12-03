#!/usr/bin/env python3
"""Verify pinned kernel inputs and optionally record Buildroot patch provenance."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_file(path, item):
    data = path.read_bytes()
    require(len(data) == item["size"], f"Size mismatch: {path}")
    require(hashlib.sha256(data).hexdigest() == item["sha256"],
            f"SHA256 mismatch: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel-commit", required=True)
    parser.add_argument("--record-applied", type=Path, metavar="SOURCE_DIR")
    args = parser.parse_args()
    manifest_path = ROOT / "source-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(manifest["schema_version"] == 1, "Unsupported source manifest version")
    require(args.kernel_commit == manifest["kernel"]["commit"],
            "Buildroot kernel revision differs from the source manifest")
    archive = manifest["kernel"]["archive"]
    hash_line = f"sha256  {archive['sha256']}  {archive['name']}"
    require(hash_line in (ROOT / "linux.hash").read_text().splitlines(),
            "Buildroot archive hash differs from the source manifest")
    check_file(ROOT / "upstream" / manifest["base_config"]["name"], manifest["base_config"])
    patches = []
    for directory, items in [(ROOT / "upstream/patches", manifest["patches"]),
                             (ROOT / "patches", manifest["local_patches"])]:
        expected = [item["name"] for item in items]
        require((directory / "series").read_text().splitlines() == expected,
                f"Patch order differs from the manifest: {directory}")
        require(sorted(p.name for p in directory.glob("*.patch")) == sorted(expected),
                f"Unexpected or missing patch files: {directory}")
        for item in items:
            require(Path(item["name"]).name == item["name"], "Invalid patch filename")
            check_file(directory / item["name"], item)
            patches.append(item)
    if args.record_applied:
        applied = (args.record_applied / ".applied_patches_list").read_text().splitlines()
        require([Path(path).name for path in applied] == [item["name"] for item in patches],
                "Buildroot applied patch order differs from the manifest")
        receipt = {
            "kernel": manifest["kernel"],
            "armbian_commit": manifest["armbian_commit"],
            "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "base_config": manifest["base_config"],
            "fragment_sha256": hashlib.sha256((ROOT / "nerves-headless.fragment").read_bytes()).hexdigest(),
            "applied_patches": patches,
        }
        (args.record_applied / ".nerves-source-inputs.json").write_text(
            json.dumps(receipt, indent=2) + "\n")
    print(f"Verified kernel archive pin, configuration and {len(patches)} ordered patches")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError) as error:
        print(f"Kernel input verification failed: {error}", file=sys.stderr)
        sys.exit(1)
