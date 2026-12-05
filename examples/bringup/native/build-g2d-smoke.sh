#!/bin/sh
set -eu
if [ "$#" -ne 3 ]; then
    echo "Usage: $0 SDK_DIRECTORY MATCHING_KERNEL_SOURCE EMPTY_OUTPUT_DIRECTORY" >&2
    exit 2
fi
sdk=$(realpath "$1")
kernel=$(realpath "$2")
out=$3
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ ! -e "$out" ] || { echo "Output already exists: $out" >&2; exit 2; }
mkdir -p "$out"
out=$(realpath "$out")
"$sdk/host/bin/aarch64-nerves-linux-gnu-gcc" -std=c11 -O2 -Wall -Wextra -Werror \
    -I "$kernel/bsp/include/uapi" "$source_dir/g2d-smoke.c" -o "$out/g2d-smoke"
python3 - "$out" "$sdk" "$kernel" "$source_dir" <<'PY'
import hashlib, json, pathlib, subprocess, sys
out, sdk, kernel, source = map(pathlib.Path, sys.argv[1:])
paths = [source / 'g2d-smoke.c', kernel / 'bsp/include/uapi/linux/sunxi-g2d.h', out / 'g2d-smoke']
compiler = str(sdk / 'host/bin/aarch64-nerves-linux-gnu-gcc')
receipt = {'compiler': subprocess.check_output([compiler, '--version'], text=True).splitlines()[0],
           'kernel_release': (kernel / 'include/config/kernel.release').read_text().strip(),
           'files': [{'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths]}
(out / 'build.json').write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps(receipt, indent=2))
PY
