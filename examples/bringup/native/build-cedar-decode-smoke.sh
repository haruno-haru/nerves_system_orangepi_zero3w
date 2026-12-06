#!/bin/sh
set -eu
if [ "$#" -ne 3 ]; then
    echo "Usage: $0 SDK_DIRECTORY VERIFIED_CEDAR_ASSETS NEW_OUTPUT_DIRECTORY" >&2
    exit 2
fi
sdk=$(realpath "$1")
assets=$(realpath "$2")
out=$3
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ ! -e "$out" ] && [ ! -L "$out" ] || { echo "Output already exists: $out" >&2; exit 2; }
python3 "$source_dir/../../../scripts/import-cedar-assets.py" --check --destination "$assets"
mkdir -p "$out"
"$sdk/host/bin/aarch64-nerves-linux-gnu-gcc" -std=c11 -O2 -Wall -Wextra -Werror \
    -isystem "$assets/staging/usr/include/cedarc" "$source_dir/cedar-decode-smoke.c" \
    -L "$assets/rootfs/usr/lib" -Wl,-rpath-link,"$assets/rootfs/usr/lib" \
    -lvdecoder -lvideoengine -lMemAdapter -o "$out/cedar-decode-smoke"
python3 - "$out" "$sdk" "$assets" "$source_dir" <<'PY'
import hashlib, json, pathlib, subprocess, sys
out, sdk, assets, source = map(pathlib.Path, sys.argv[1:])
paths = [source / 'cedar-decode-smoke.c', source / 'cedar-pixel-layout.h', source / 'cedar-ivf.h',
         assets / 'PROVENANCE.json', out / 'cedar-decode-smoke']
paths += sorted((assets / 'staging/usr/include/cedarc').glob('*.h'))
compiler = str(sdk / 'host/bin/aarch64-nerves-linux-gnu-gcc')
receipt = {'compiler': subprocess.check_output([compiler, '--version'], text=True).splitlines()[0],
           'files': [{'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths]}
(out / 'build.json').write_text(json.dumps(receipt, indent=2) + '\n')
print('Built', out / 'cedar-decode-smoke')
PY
