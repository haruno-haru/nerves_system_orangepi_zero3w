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
[ -f "$sysroot/usr/include/vulkan/vk_icd.h" ] || { echo "Missing Vulkan ICD headers" >&2; exit 1; }
mkdir -p "$2"
output=$(cd "$2" && pwd)
"$compiler" --sysroot="$sysroot" -std=c11 -O2 -Wall -Wextra -Werror \
    "$source_dir/gpu-vulkan-version.c" -o "$output/gpu-vulkan-version" -ldl
printf 'Built direct ICD version query in %s\n' "$output"
