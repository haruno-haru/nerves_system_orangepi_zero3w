#!/usr/bin/env python3
"""Validate a generated A/B SD image without touching a block device."""
import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("images", type=Path, help="directory of assembled boot artifacts")
    args = parser.parse_args()
    require(args.image.is_file(), "Input must be a regular image file")
    with args.image.open("rb") as image:
        mbr = image.read(512)
        require(mbr[510:] == b"\x55\xaa", "Invalid MBR signature")
        require(struct.unpack_from("<I", mbr, 440)[0] == 0x73300001,
                "Wrong disk signature for PARTUUID boot")
        partitions = [struct.unpack_from("<B3sB3sII", mbr, 446 + 16 * i) for i in range(4)]
        expected_parts = [
            (65536, 393216, 0x0C),
            (458752, 1048576, 0x83),
            (1507328, 1048576, 0x83),
            (2555904, 1048576, 0x83),
        ]
        for index, (start, count, kind) in enumerate(expected_parts):
            entry = partitions[index]
            require(entry[4] == start and entry[2] == kind, f"Wrong partition {index + 1}")
            require(entry[5] >= count if index == 3 else entry[5] == count,
                    f"Wrong partition {index + 1} size")
        require(partitions[0][0] == 0x80, "Boot partition is not marked bootable")

        for name, offset, limit in [
            ("boot0_sdcard.fex", 8192, 1048576),
            ("boot_package.fex", 16793600, 33554432),
            ("rootfs.squashfs", 458752 * 512, 1507328 * 512),
        ]:
            expected = (args.images / name).read_bytes()
            require(offset + len(expected) <= limit, f"{name} crosses its reserved range")
            image.seek(offset)
            require(image.read(len(expected)) == expected, f"Image differs at {name}")

        # Verify slot B header is wiped and data partition superblock is zeroed
        image.seek(1507328 * 512)
        require(image.read(256 * 512) == b"\xff" * (256 * 512), "Slot B header was not cleared")
        image.seek(2555904 * 512)
        require(image.read(256 * 512) == b"\x00" * (256 * 512), "Data superblock was not zeroed")

        image.seek(1048576)
        environment = image.read(131072)
        checksum, = struct.unpack_from("<I", environment)
        require(zlib.crc32(environment[4:]) == checksum, "Firmware metadata CRC mismatch")
        entries = environment[4:].split(b"\0")
        for setting in [
            b"nerves_fw_active=a",
            b"nerves_fw_validated=1",
            b"nerves_fw_devpath=/dev/rootdisk0",
            b"a.nerves_fw_platform=orangepi_zero3w",
            b"a.nerves_fw_architecture=aarch64",
            b"a.nerves_fw_application_part0_devpath=/dev/rootdisk0p4",
        ]:
            require(setting in entries, f"Missing metadata {setting!r}")

    with tempfile.TemporaryDirectory(prefix="zero3w-image-") as directory:
        for fat_name, src_name in [
            ("Image.a", "Image"),
            ("boot.scr", "boot.scr"),
            ("sun60i-a733-orangepi-zero3w.a.dtb", "sun60i-a733-orangepi-zero3w.dtb"),
        ]:
            target = Path(directory) / fat_name
            subprocess.run(
                ["mcopy", "-i", f"{args.image.resolve()}@@33554432", f"::{fat_name}", str(target)],
                check=True,
            )
            require(
                hashlib.sha256(target.read_bytes()).digest()
                == hashlib.sha256((args.images / src_name).read_bytes()).digest(),
                f"FAT file mismatch: {fat_name}",
            )
            if fat_name == "Image.a":
                subprocess.run(
                    [sys.executable, str(Path(__file__).with_name("check-kernel-image.py")), str(target)],
                    check=True,
                )
    print("Verified: A/B partition layout, boot binaries, rootfs, metadata CRC and FAT boot files")


if __name__ == "__main__":
    main()
