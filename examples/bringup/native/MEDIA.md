# Native Cedar and G2D checks

These programs validate the current vendor APIs without an Elixir wrapper. Use
the matching kernel and native `orangepi-cedar` package. No script loads modules
or changes the device tree. Device execution is a separate operator action.

## Cedar

On a Linux host with FFmpeg, ffprobe and the software libx264 encoder:

```sh
python3 media-check.py fixture /new/path/fixture
```

The default makes 24 deterministic 320x256 NV12 frames at 30 fps, a software H.264
bitstream and independent FFmpeg software-decoded YUV420P reference. The manifest
records tool version, arguments and hashes. Standard H.264 end-of-sequence and
end-of-stream NALs delimit the last picture because the pinned demo drops an
undelimited final NAL at EOF. They add no picture; acceptance remains 24 frames.
Encoding uses one worker. Generated media is local test data, not tracked source.
Copy this fixture to the board.

Build the owned synchronous decoder with the existing SDK and verified local
vendor assets. No vendor headers are copied into tracked source:

```sh
sh build-cedar-decode-smoke.sh SDK_DIRECTORY .local-cedar-assets NEW_OUTPUT_DIRECTORY
```

Copy `cedar-decode-smoke` beside `run-cedar-smoke.sh` on the board, or set
`CEDAR_DECODE_SMOKE` to its explicit executable path. With the matching Cedar
module already available and `/dev/cedar_dev` present, use a new output directory:

```sh
sh run-cedar-smoke.sh /path/fixture /data/cedar-result
# Alternatively:
CEDAR_DECODE_SMOKE=/opt/hardware-tests/cedar-decode-smoke \
    sh run-cedar-smoke.sh /path/fixture /data/another-cedar-result
```

The runner uses the owned decoder with a 15-second limit and the pinned native
encoder demo with a 30-second limit. The decoder initializes vendor plugins,
submits every NAL, signals EOS and drains/returns pictures after every decode
call. It writes YUV420P from the API's Y/U/V pointers with explicit stride handling
and requires all 24 frames. The encoder requests NV12 input, H.264, 2 Mbps and one
channel. Logs are retained separately. The encoder's outer parser accepts
`-enc_num 1`, although its per-channel parser logs that option as unknown. Its
exit code alone does not establish success.

The vendor `vdecoderdemo` is not the qualification decoder: it drops an
undelimited final NAL, still saves only 23 frames after explicit EOS delimiters,
and swaps U/V when saving its advertised format1 output. Keep those failures as
evidence; do not reduce the expected frame count or silently reorder a mismatched
qualification output. The owned decoder's output is checked directly below.

Retrieve both output files and logs. On the validation host:

```sh
python3 media-check.py --report decode.json decode /path/fixture /path/decoded.yuv420p
python3 media-check.py --report encode.json encode /path/fixture /path/encoded.h264
```

Decode acceptance requires all 24 frames and byte-exact agreement with the
software reference. Encode acceptance requires a parseable H.264 stream with
320x256 dimensions and 24 frames, software decode of that stream, PSNR of at least
35 dB overall and 32 dB for each Y/U/V plane against the original input. These
are small correctness checks, not bitrate conformance or performance claims.
A pass validates pixels, not acceleration by itself. Retain the native log's VE
initialization evidence and an existing kernel interrupt counter snapshot before
and after the run to associate it with the hardware driver. Do not count software
validator self-checks as board results.

### HEVC and JPEG checks

The same tools also accept `--codec hevc` or `--codec jpeg`. These paths are
present in the pinned libraries and encoder demo; their device tests are separate
from the H.264 check. The HEVC fixture is Main, 8-bit 4:2:0, 24 frames
with no B frames. The JPEG fixture is one baseline 8-bit 4:2:0 image. Both are
320x256 and use the same deterministic pattern. The generator needs software
libx265 and MJPEG encoders. Threads and x265 worker pools are bounded.

```sh
python3 media-check.py fixture /new/path/hevc-fixture --codec hevc
python3 media-check.py fixture /new/path/jpeg-fixture --codec jpeg
```

Rebuild and copy the decoder together with the updated runner. The original
two-argument decoder invocation remains H.264. New direct decoder usage is
`cedar-decode-smoke --codec hevc INPUT NEW_OUTPUT`, or `--codec jpeg`.
HEVC uses Annex-B NAL submission; JPEG submits one complete SOI-to-EOI packet.
Both retain strict frame counts, picture contracts, EOS draining and time limits.
HEVC explicitly requests NV12 and requires that returned format. Its interleaved
UV plane is deinterleaved by row using the reported stride before writing
YUV420P. H.264/JPEG retain their accepted planar requests. This avoids the pinned
HEVC plugin's inconsistent planar chroma order without a codec-specific plane
swap. The serializer is host-tested with distinct U/V values and row padding:
`python3 -m unittest discover -s tests -p test_cedar_pixel_layout.py -v` from the
repository root. Device output must still match the untouched software reference.

With the operator-provided device/runtime already available:

```sh
sh run-cedar-smoke.sh /path/hevc-fixture /data/hevc-result hevc
sh run-cedar-smoke.sh /path/jpeg-fixture /data/jpeg-result jpeg
```

HEVC encoding uses the pinned demo's `-f 3` at 2 Mbps. JPEG uses `-f 1 -n 1`
and quality 95; the pinned demo appends `.jpeg` to its requested output basename.
Output names are `encoded.hevc` and `encoded.jpeg`, respectively. Each result
directory also contains `decoded.yuv420p`, `decode.log` and `encode.log`.
The JPEG demo also emits an EXIF thumbnail, accounting for a second encoder
interrupt. Its tested thumbnail-length metadata is inconsistent, so this check
qualifies the decoded main image, not EXIF metadata. The pinned demo help has no
documented switch to disable the EXIF/thumbnail path.

On the software validation host:

```sh
python3 media-check.py --report hevc-decode.json decode /path/hevc-fixture /path/hevc-result/decoded.yuv420p --codec hevc
python3 media-check.py --report hevc-encode.json encode /path/hevc-fixture /path/hevc-result/encoded.hevc --codec hevc
python3 media-check.py --report jpeg-decode.json decode /path/jpeg-fixture /path/jpeg-result/decoded.yuv420p --codec jpeg
python3 media-check.py --report jpeg-encode.json encode /path/jpeg-fixture /path/jpeg-result/encoded.jpeg --codec jpeg
```

HEVC decoding must be byte-exact. JPEG compares full-range Y/U/V samples without
automatic limited-range rescaling: maximum error 2, PSNR at least 50 dB overall
and 48 dB per plane. This predefined bound allows small IDCT rounding differences;
frame count, dimensions, plane order and sample range stay strict. JPEG encoding
also compares the original samples without range rescaling. All encode checks
retain the existing 35 dB overall/32 dB per-plane thresholds and independently
parse/decode the produced stream. Corrupt output, swapped chroma, extra/missing
frames and wrong codec/dimensions must fail. Keep IRQ deltas and VE logs for each
operation; software checks do not establish hardware acceleration.

These cases do not qualify Main10, B-frame reorder, progressive JPEG, other
chroma subsampling, resolution/bitrate extremes, multiple streams or performance.

### VP8 and VP9 decoding

The same owned pattern can qualify VP8 and VP9 Profile 0 decoding. The generator
needs FFmpeg with libvpx/libvpx-vp9 encoders. It records independent references
using FFmpeg's native `vp8`/`vp9` software decoders before any device run:

```sh
python3 media-check.py fixture /new/path/vp8-fixture --codec vp8
python3 media-check.py fixture /new/path/vp9-fixture --codec vp9
sh run-cedar-smoke.sh /path/vp8-fixture /data/vp8-result vp8
sh run-cedar-smoke.sh /path/vp9-fixture /data/vp9-result vp9
```

These are decode-only checks: the pinned runtime does not establish VP8/VP9
encoding. Each IVF fixture contains exactly 24 visible 320x256, 8-bit 4:2:0
frames at 30 fps, with no alternate reference frames or lookahead. Before opening
the device, the decoder validates the bounded IVF header, FourCC, dimensions,
timebase, frame count, packet lengths, timestamps and EOF. It rejects hidden or
show-existing frames and nonzero VP9 profiles. It submits complete frame payloads
without IVF headers, requests NV12 and uses the same tested stride-aware
YUV420P serialization as HEVC. Container validation is not a general codec parser.

Retrieve `decoded.yuv420p` and `decode.log`, then check on the software host:

```sh
python3 media-check.py --report vp8-decode.json decode /path/vp8-fixture /path/vp8-result/decoded.yuv420p --codec vp8
python3 media-check.py --report vp9-decode.json decode /path/vp9-fixture /path/vp9-result/decoded.yuv420p --codec vp9
```

All 24 frames must match the software reference byte for byte. Retain per-run
Cedar interrupt deltas and plugin/VE logs, especially for VP9 because the vendor
engine also contains a software-fallback path. These fixtures do not qualify
invisible frames, superframes, Profile 2/10-bit output or advertised maximum rates.
Run parser and layout safety tests from the repository root:
`python3 -m unittest discover -s tests -p 'test_cedar*.py' -v`.

Other installed codec plugins are not covered. An enum name alone, including
AV1, does not establish that the matching decoder is installed or works on this
SoC.

## G2D

Build directly with the existing SDK, without rebuilding Buildroot:

```sh
sh build-g2d-smoke.sh SDK_DIRECTORY MATCHING_KERNEL_SOURCE NEW_OUTPUT_DIRECTORY
```

This includes the kernel's actual `bsp/include/uapi/linux/sunxi-g2d.h`. The receipt
pins its hash, the C source and binary, compiler version and kernel release. The
UAPI has `GPL-2.0-or-later WITH Linux-syscall-note`; no vendor userspace library is
needed. Copy the resulting binary to the board, then explicitly run:

```sh
timeout 15 ./g2d-smoke /dev/g2d /dev/dma_heap/reserved
```

The test allocates two owned DMA-BUFs from the specified heap, maps them in its
own process, and passes their file descriptors with `use_phy_addr=0` and
`bbuff=1` (buffer source). It never passes physical addresses. Every CPU access is bracketed by DMA-BUF sync ioctls;
no CPU access overlaps a G2D ioctl. The vendor driver attaches/maps the buffers,
waits for hardware completion, then unmaps/detaches before the synchronous ioctl
returns. File descriptors and mappings remain alive until all operations finish.
The reserved heap provides contiguous backing, avoiding assumptions about a
system heap's scatterlist on this driver.

Eight iterations verify 16 clipped/full ARGB8888 fills and eight patterned blits.
Every source/destination pixel and a 4096-byte tail guard per allocation is checked.
Output is one JSON pass record; errors return nonzero. This checks fill/blit only,
not rotation, scaling, YUV conversion, performance or all possible DMA heaps.
