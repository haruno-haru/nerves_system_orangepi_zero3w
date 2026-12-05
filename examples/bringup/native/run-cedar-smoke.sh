#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then
    echo "Usage: $0 FIXTURE_DIRECTORY NEW_RESULT_DIRECTORY" >&2
    exit 2
fi
fixture=$(readlink -f "$1")
out=$2
[ ! -e "$out" ] && [ ! -L "$out" ] || { echo "Result directory already exists: $out" >&2; exit 2; }
[ -c /dev/cedar_dev ] || { echo "Missing /dev/cedar_dev" >&2; exit 1; }
command -v timeout >/dev/null
script=$(readlink -f "$0")
source_dir=${script%/*}
decoder=${CEDAR_DECODE_SMOKE:-"$source_dir/cedar-decode-smoke"}
[ -x "$decoder" ] || { echo "Build/copy cedar-decode-smoke or set CEDAR_DECODE_SMOKE to its path" >&2; exit 1; }
decoder=$(readlink -f "$decoder")
command -v vencoderdemo >/dev/null
mkdir -p "$out"
out=$(readlink -f "$out")
cd "$out"
timeout 15 "$decoder" "$fixture/decode-input.h264" "$out/decoded.yuv420p" >decode.log 2>&1
[ -s decoded.yuv420p ] || { echo "Decoder produced no output; see decode.log" >&2; exit 1; }
timeout 30 vencoderdemo -i "$fixture/encode-input.nv12" -n 24 -f 0 \
    -o "$out/encoded.h264" -s 320x256 -d 320x256 -enc_num 1 -pformat 0 \
    -b 2000 -r 30 -gs 24 >encode.log 2>&1
[ -s encoded.h264 ] || { echo "Encoder produced no output; see encode.log" >&2; exit 1; }
printf '%s\n' 'Device commands completed. Run media-check.py on both outputs before accepting.'
