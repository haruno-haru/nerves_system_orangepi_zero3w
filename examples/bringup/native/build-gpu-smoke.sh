#!/bin/sh
set -eu

if [ "$#" -ne 3 ]; then
    echo "Usage: $0 SDK_DIRECTORY VENDOR_ROOT OUTPUT_DIRECTORY" >&2
    exit 2
fi
sdk=$(cd "$1" && pwd)
vendor=$(cd "$2" && pwd)
mkdir -p "$3"
output=$(cd "$3" && pwd)
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
compiler="$sdk/host/bin/aarch64-nerves-linux-gnu-gcc"
sysroot="$sdk/host/aarch64-buildroot-linux-gnu/sysroot"

[ -x "$compiler" ] || { echo "Missing SDK compiler: $compiler" >&2; exit 1; }
for header in EGL/egl.h EGL/eglext.h GLES2/gl2.h CL/cl.h; do
    [ -f "$sysroot/usr/include/$header" ] || { echo "Missing standard header: $header" >&2; exit 1; }
done
for library in usr/local/lib/libEGL.so usr/local/lib/libGLESv2.so usr/lib/libOpenCL.so; do
    [ -f "$vendor/$library" ] || { echo "Missing vendor library: $library" >&2; exit 1; }
done

"$compiler" --sysroot="$sysroot" -std=c11 -O2 -Wall -Wextra -Werror \
    "$source_dir/gpu-egl-smoke.c" -o "$output/gpu-egl-smoke" \
    -L"$vendor/usr/local/lib" -L"$vendor/usr/lib" \
    -Wl,-rpath-link,"$vendor/usr/local/lib" -Wl,-rpath-link,"$vendor/usr/lib" \
    -lEGL -lGLESv2
"$compiler" --sysroot="$sysroot" -std=c11 -O2 -Wall -Wextra -Werror \
    "$source_dir/gpu-opencl-smoke.c" -o "$output/gpu-opencl-smoke" \
    -L"$vendor/usr/lib" -Wl,-rpath-link,"$vendor/usr/lib" -lOpenCL -lm
printf 'Built native GPU diagnostics in %s\n' "$output"
