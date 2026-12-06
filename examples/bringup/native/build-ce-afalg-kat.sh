#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then
    echo "Usage: $0 SDK_DIRECTORY NEW_OUTPUT_DIRECTORY" >&2
    exit 2
fi
sdk=$(realpath "$1")
out=$2
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ ! -e "$out" ] && [ ! -L "$out" ] || { echo "Output already exists: $out" >&2; exit 2; }
mkdir -p "$out"
"$sdk/host/bin/aarch64-nerves-linux-gnu-gcc" -std=c11 -O2 -Wall -Wextra -Werror \
    "$source_dir/ce-afalg-kat.c" -o "$out/ce-afalg-kat"
python3 - "$source_dir/ce-afalg-kat.c" "$out" <<'PY'
import hashlib, json, pathlib, sys
source, out = map(pathlib.Path, sys.argv[1:])
receipt = {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
           for path in (source, out / 'ce-afalg-kat')}
(out / 'build.json').write_text(json.dumps(receipt, indent=2) + '\n')
print('Built', out / 'ce-afalg-kat')
PY
