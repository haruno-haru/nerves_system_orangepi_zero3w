#!/usr/bin/env python3
"""Stage a validated header DTB from the preserved base and resolved Buildroot config."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile


SPEC = importlib.util.spec_from_file_location("header", Path(__file__).with_name("configure-header.py"))
header = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(header)
CONFIG_KEY = "BR2_ORANGEPI_HEADER_INTERFACES"
BASE_NAME = "sun60i-a733-orangepi-zero3w.base.dtb"
RECEIPT_NAME = "header-selection.json"


def configured_selection(data):
    assignments = [line[len(CONFIG_KEY) + 1:] for line in data.decode().splitlines()
                   if line.startswith(CONFIG_KEY + "=")]
    header.require(len(assignments) <= 1, f"Duplicate {CONFIG_KEY} assignment")
    if not assignments:
        return "", []
    raw = assignments[0]
    header.require(re.fullmatch(r'"(?:[^"\\]|\\["\\])*"', raw) is not None,
                   f"Expected a quoted Kconfig string for {CONFIG_KEY}")
    value = re.sub(r'\\(["\\])', r'\1', raw[1:-1])
    selected = value.split()
    header.require(all(re.fullmatch(r"[a-z0-9_-]+", name) for name in selected),
                   f"Invalid interface name in {CONFIG_KEY}")
    return value, selected


def stage(config, images, host_dir):
    configuration = config.read_bytes()
    configured, selected = configured_selection(configuration)
    header.require(images.is_dir(), f"Image directory does not exist: {images}")
    base = images / BASE_NAME
    header.require(base.is_file(), f"Preserved base DTB is missing: {base}")
    dtc, fdtoverlay = (host_dir / "bin" / name for name in ("dtc", "fdtoverlay"))
    if selected:
        for tool in (dtc, fdtoverlay):
            header.require(tool.is_file() and os.access(tool, os.X_OK),
                           f"Required Buildroot host tool is missing or not executable: {tool}")
    destinations = [images / header.DTB_NAME, images / RECEIPT_NAME]
    for path in destinations:
        header.require(not path.is_symlink() and (not path.exists() or path.is_file()),
                       f"Expected a regular staged image file: {path}")
    with tempfile.TemporaryDirectory(prefix=".header-stage-", dir=images) as directory:
        work = Path(directory)
        output = work / "composed"
        receipt = header.compose(base, output, selected, str(dtc), str(fdtoverlay))
        receipt.update({"selection_source": CONFIG_KEY,
                        "configured_interfaces": configured,
                        "buildroot_config_sha256": hashlib.sha256(configuration).hexdigest(),
                        "base_filename": BASE_NAME})
        (output / RECEIPT_NAME).write_text(json.dumps(receipt, indent=2) + "\n")
        backups = {}
        for path in destinations:
            if path.exists():
                backup = work / (path.name + ".previous")
                shutil.copy2(path, backup)
                backups[path] = backup
        replaced = []
        try:
            for path in destinations:
                os.replace(output / path.name, path)
                replaced.append(path)
        except OSError:
            for path in reversed(replaced):
                if path in backups:
                    os.replace(backups[path], path)
                else:
                    path.unlink()
            raise
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="resolved BR2_CONFIG file")
    parser.add_argument("--images", type=Path, required=True, help="Buildroot BINARIES_DIR")
    parser.add_argument("--host-dir", type=Path, required=True, help="Buildroot HOST_DIR")
    args = parser.parse_args()
    receipt = stage(args.config.resolve(), args.images.resolve(), args.host_dir.resolve())
    print(f"Staged header interfaces: {', '.join(receipt['selected']) or '(none)'}")
    print(f"DTB SHA256: {receipt['dtb_sha256']}")
    print(f"Buildroot config SHA256: {receipt['buildroot_config_sha256']}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, struct.error, subprocess.CalledProcessError) as error:
        print(f"Header image staging failed: {error}", file=sys.stderr)
        sys.exit(1)
