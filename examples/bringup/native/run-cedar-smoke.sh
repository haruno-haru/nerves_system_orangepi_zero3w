#!/bin/sh
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "Usage: $0 FIXTURE_DIRECTORY NEW_RESULT_DIRECTORY [h264|hevc|jpeg|vp8|vp9]" >&2
    exit 2
fi
fixture=$(readlink -f "$1")
out=$2
codec=${3:-h264}
case "$codec" in
    h264) extension=h264; frames=24; format=0 ;;
    hevc) extension=hevc; frames=24; format=3 ;;
    jpeg) extension=jpeg; frames=1; format=1 ;;
    vp8|vp9) extension=ivf; frames=24; format=decode_only ;;
    *) echo "Unsupported smoke codec: $codec" >&2; exit 2 ;;
esac
[ -s "$fixture/decode-input.$extension" ] && [ -s "$fixture/encode-input.nv12" ] || {
    echo "Missing fixture files for $codec" >&2; exit 2;
}
[ ! -e "$out" ] && [ ! -L "$out" ] || { echo "Result directory already exists: $out" >&2; exit 2; }
[ -c /dev/cedar_dev ] || { echo "Missing /dev/cedar_dev" >&2; exit 1; }
command -v timeout >/dev/null
script=$(readlink -f "$0")
source_dir=${script%/*}
decoder=${CEDAR_DECODE_SMOKE:-"$source_dir/cedar-decode-smoke"}
[ -x "$decoder" ] || { echo "Build/copy cedar-decode-smoke or set CEDAR_DECODE_SMOKE to its path" >&2; exit 1; }
decoder=$(readlink -f "$decoder")
if [ "$format" != decode_only ]; then
    command -v vencoderdemo >/dev/null
fi
mkdir -p "$out"
out=$(readlink -f "$out")
cd "$out"
timeout 15 "$decoder" --codec "$codec" "$fixture/decode-input.$extension" "$out/decoded.yuv420p" >decode.log 2>&1
[ -s decoded.yuv420p ] || { echo "Decoder produced no output; see decode.log" >&2; exit 1; }
if [ "$format" = decode_only ]; then
    printf '%s\n' 'Decode command completed. Run media-check.py and inspect hardware evidence before accepting.'
    exit 0
fi
encoded="$out/encoded.$extension"
demo_output=$encoded
# The pinned demo appends .jpeg itself for a single JPEG frame.
set --
if [ "$codec" = jpeg ]; then
    demo_output="$out/encoded"
    set -- -qua 95
fi
timeout 30 vencoderdemo -i "$fixture/encode-input.nv12" -n "$frames" -f "$format" \
    -o "$demo_output" -s 320x256 -d 320x256 -enc_num 1 -pformat 0 \
    -b 2000 -r 30 -gs 24 "$@" >encode.log 2>&1
[ -s "$encoded" ] || { echo "Encoder produced no output; see encode.log" >&2; exit 1; }
printf '%s\n' 'Device commands completed. Run media-check.py on both outputs before accepting.'
