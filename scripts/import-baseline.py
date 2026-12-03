#!/usr/bin/env python3
"""Import verified vendor assets from a local baseline capture."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--bootstrap", action="store_true",
                        help="include the captured kernel and modules for the original bootstrap")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    manifest_name = "bootstrap-manifest.json" if args.bootstrap else "vendor-manifest.json"
    manifest_path = root / "boot" / manifest_name
    manifest = json.loads(manifest_path.read_text())
    destination = root / (".local-assets" if args.bootstrap else ".local-vendor-assets")
    if destination.exists():
        parser.error(f"{destination} already exists; retain or move it before importing")

    with tempfile.TemporaryDirectory(prefix=".bootstrap-", dir=root) as temporary:
        staging = Path(temporary)
        checksums = []
        for name, entry in manifest.items():
            source = args.baseline / entry["source"]
            data = source.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if len(data) != entry["bytes"] or digest != entry["sha256"]:
                raise ValueError(f"Baseline mismatch: {source}")
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            checksums.append(f"{digest}  {name}\n")

        (staging / "lib/firmware/aic8800d80").symlink_to("aic8800/SDIO/aic8800D80")
        (staging / "SHA256SUMS").write_text("".join(checksums))
        shutil.copyfile(manifest_path, staging / "manifest.json")
        staging.rename(destination)
    print(f"Verified and imported {len(manifest)} assets into {destination}")


if __name__ == "__main__":
    main()
