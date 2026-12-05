#!/bin/sh
set -eu

if [ "$#" -ne 2 ]; then
    echo "Usage: $0 SDK_DIRECTORY OUTPUT_DIRECTORY" >&2
    exit 2
fi
sdk=$(cd "$1" && pwd)
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
compiler="$sdk/host/bin/aarch64-nerves-linux-gnu-gcc"
sysroot="$sdk/host/aarch64-buildroot-linux-gnu/sysroot"
[ -x "$compiler" ] || { echo "Missing SDK compiler: $compiler" >&2; exit 1; }
[ -f "$sysroot/usr/include/vulkan/vulkan.h" ] || { echo "Missing Vulkan headers" >&2; exit 1; }
[ -f "$sysroot/usr/lib/libvulkan.so" ] || { echo "Missing standard Vulkan loader" >&2; exit 1; }
mkdir -p "$2"
output=$(cd "$2" && pwd)
"$compiler" --sysroot="$sysroot" -std=c11 -O2 -Wall -Wextra -Werror \
    "$source_dir/gpu-vulkan-smoke.c" -o "$output/gpu-vulkan-smoke" -lvulkan
printf 'Built native Vulkan diagnostic in %s\n' "$output"
