#!/usr/bin/env python3
"""Validate a generated bootstrap SD image without touching a block device."""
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
        for index, (start, count, kind) in enumerate([
            (65536, 131072, 0x0C), (196608, 1048576, 0x83), (1245184, 1048576, 0x83)
        ]):
            entry = partitions[index]
            require(entry[4] == start and entry[2] == kind, f"Wrong partition {index + 1}")
            require(entry[5] >= count if index == 2 else entry[5] == count,
                    f"Wrong partition {index + 1} size")
        require(partitions[0][0] == 0x80, "Boot partition is not marked bootable")
        require(partitions[3][2] == 0, "Unexpected fourth partition")

        for name, offset, limit in [
            ("boot0_sdcard.fex", 8192, 1048576),
            ("boot_package.fex", 16793600, 33554432),
            ("rootfs.squashfs", 196608 * 512, 1245184 * 512)
        ]:
            expected = (args.images / name).read_bytes()
            require(offset + len(expected) <= limit, f"{name} crosses its reserved range")
            image.seek(offset)
            require(image.read(len(expected)) == expected, f"Image differs at {name}")

        image.seek(1048576)
        environment = image.read(131072)
        checksum, = struct.unpack_from("<I", environment)
        require(zlib.crc32(environment[4:]) == checksum, "Firmware metadata CRC mismatch")
        for setting in [b"nerves_fw_devpath=/dev/rootdisk0", b"a.nerves_fw_platform=orangepi_zero3w"]:
            require(setting in environment[4:].split(b"\0"), f"Missing metadata {setting!r}")

    with tempfile.TemporaryDirectory(prefix="zero3w-image-") as directory:
        for name in ["Image", "boot.scr", "sun60i-a733-orangepi-zero3w.dtb"]:
            target = Path(directory) / name
            subprocess.run(["mcopy", "-i", f"{args.image.resolve()}@@33554432", f"::{name}", str(target)], check=True)
            require(hashlib.sha256(target.read_bytes()).digest() ==
                    hashlib.sha256((args.images / name).read_bytes()).digest(), f"FAT file mismatch: {name}")
            if name == "Image":
                subprocess.run([sys.executable, str(Path(__file__).with_name("check-kernel-image.py")),
                                str(target)], check=True)
    print("Verified: partition layout, boot binaries, rootfs, metadata CRC and FAT boot files")


if __name__ == "__main__":
    main()
