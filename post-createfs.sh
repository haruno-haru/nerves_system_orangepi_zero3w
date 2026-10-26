#!/bin/sh
set -eu
test "$(wc -c < "$BINARIES_DIR/Image")" -lt 117440512
"$HOST_DIR/bin/mkimage" -C none -A arm -T script \
    -d "$NERVES_DEFCONFIG_DIR/boot/boot.cmd" "$BINARIES_DIR/boot.scr"
"$BR2_EXTERNAL_NERVES_PATH/board/nerves-common/post-createfs.sh" \
    "$BINARIES_DIR" "$NERVES_DEFCONFIG_DIR/fwup.conf"
