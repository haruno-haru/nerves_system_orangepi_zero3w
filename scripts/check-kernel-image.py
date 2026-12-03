#!/usr/bin/env python3
"""Validate an ARM64 Image against the Orange Pi boot memory layout."""
import argparse
from pathlib import Path
import struct


LOAD_ADDRESS = 0x41000000
BL31_START = 0x48000000
HEADER_SIZE = 64


def check_image(path):
    if not path.is_file():
        raise ValueError("Image must be a regular file")
    with path.open("rb") as image:
        header = image.read(HEADER_SIZE)
    if len(header) != HEADER_SIZE:
        raise ValueError("Truncated ARM64 Image header")
    if header[56:60] != b"ARM\x64":
        raise ValueError("Invalid ARM64 Image magic")

    text_offset, image_size, flags = struct.unpack_from("<QQQ", header, 8)
    if image_size < HEADER_SIZE:
        raise ValueError("ARM64 Image declares no valid memory extent")
    # The pinned vendor booti preserves our aligned load address for this case.
    if text_offset != 0 or not flags & (1 << 3):
        raise ValueError("Unsupported Image placement: require text_offset=0 and flags bit 3 set")

    file_size = path.stat().st_size
    for label, size in [("file", file_size), ("declared memory", image_size)]:
        end = LOAD_ADDRESS + size
        if end > BL31_START:
            raise ValueError(f"Image {label} ends at {end:#x}, overlapping BL31 at {BL31_START:#x}")
    if image_size < file_size:
        raise ValueError("ARM64 Image memory extent is smaller than its file size")
    return file_size, image_size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    try:
        file_size, image_size = check_image(args.image)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Invalid kernel Image: {error}\n")
    print(f"Verified ARM64 Image: {file_size} file bytes, {image_size} memory bytes, "
          f"no relocation, end {LOAD_ADDRESS + image_size:#x} <= BL31 {BL31_START:#x}")


if __name__ == "__main__":
    main()
