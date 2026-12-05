#!/bin/sh
set -eu
python3 "$NERVES_DEFCONFIG_DIR/scripts/check-kernel-image.py" "$BINARIES_DIR/Image"
python3 "$NERVES_DEFCONFIG_DIR/scripts/stage-header.py" \
    --config "$BR2_CONFIG" --images "$BINARIES_DIR" --host-dir "$HOST_DIR"
"$HOST_DIR/bin/mkimage" -C none -A arm -T script \
    -d "$NERVES_DEFCONFIG_DIR/boot/boot.cmd" "$BINARIES_DIR/boot.scr"
"$BR2_EXTERNAL_NERVES_PATH/board/nerves-common/post-createfs.sh" \
    "$BINARIES_DIR" "$NERVES_DEFCONFIG_DIR/fwup.conf"
