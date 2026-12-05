# Native Cedar and G2D checks

These programs validate the current vendor APIs without an Elixir wrapper. Use
the matching kernel and native `orangepi-cedar` package. No script loads modules
or changes the device tree. Device execution is a separate operator action.

## Cedar

On a Linux host with FFmpeg, ffprobe and the software libx264 encoder:

```sh
python3 media-check.py fixture /new/path/fixture
```

This makes 24 deterministic 320x256 NV12 frames at 30 fps, a software H.264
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
