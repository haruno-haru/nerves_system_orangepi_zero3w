#!/bin/sh
set -eu
cp -R "$NERVES_DEFCONFIG_DIR/fwup_include" "$BINARIES_DIR/"
mkdir -p "$TARGET_DIR/usr/share/fwup"
NERVES_SDK_IMAGES="$BINARIES_DIR" "$HOST_DIR/bin/fwup" -c \
    -f "$NERVES_DEFCONFIG_DIR/fwup-ops.conf" -o "$TARGET_DIR/usr/share/fwup/ops.fw"
ln -sf ops.fw "$TARGET_DIR/usr/share/fwup/revert.fw"
