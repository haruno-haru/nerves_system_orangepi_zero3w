# A733 Cedar runtime

This native system package imports the pinned Orange Pi `libcedarc-dev_2.0.0_arm64.deb`.
The archive control metadata says version `1.0.7`; neither name is a promise about
compatibility with every Cedar driver. The manifest pins the exact archive and
all installed files. Imported files use 0644 or 0755 according to their executable
bits, matching Buildroot local-source rsync normalization. No vendor binaries or
headers are tracked in Git.

```sh
python3 scripts/import-cedar-assets.py
python3 scripts/import-cedar-assets.py --check
```

Select `BR2_PACKAGE_ORANGEPI_CEDAR=y` in the system defconfig. Include the importer,
package directory and `.local-cedar-assets` in the Nerves SDK checksum inputs.
The importer also accepts `--deb PATH` for an already downloaded, matching archive.
It refuses to replace an existing asset directory whose contents do not match.

The package installs the native `vdecoderdemo` and `vencoderdemo` programs, their
30 libraries and `/etc/cedarc.conf`. Libraries live in `/usr/lib` with per-file
compatibility links under `/usr/lib/aarch64-linux-gnu`. SDK headers live under
`/usr/include/cedarc`; target images do not need those headers. The ELF dependency
closure is vendor libraries plus glibc. FFmpeg is needed on the validation host,
not in the target image.

The API is Allwinner Cedar, with `/dev/cedar_dev`, DMA heaps and optional SoC/VE2
interfaces. This package does not add a V4L2 codec implementation or select a
GStreamer/FFmpeg vendor codec backend. Match it with the source-built Cedar kernel
module. See [native media validation](../../examples/bringup/native/MEDIA.md) for
separate decode and encode checks. Qualification uses the owned synchronous
decoder harness because the vendor decoder demo drops output and swaps chroma
planes. Successful file creation alone is insufficient:
the encoder demo can return zero even when device initialization fails.

The archive has no license or redistribution grant, and its headers say all
rights reserved. `ORANGEPI_CEDAR_REDISTRIBUTE = NO` keeps Buildroot legal-info from
exporting the package as redistributable source. This is not permission to
redistribute firmware containing these assets. Licensing remains unresolved.
