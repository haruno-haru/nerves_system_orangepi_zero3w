# A733 VIPLite runtime

This package installs the exact Orange Pi VIPLite libraries and native `vpm_run`
used for the initial A733 hardware execution checks. The three files total
252,504 bytes: `/usr/lib/libNBGlinker.so`, `/usr/lib/libVIPhal.so` and
`/usr/bin/vpm_run`. No vendor headers, models, inputs or startup services are
installed. Model qualification remains separate from runtime execution.

```sh
python3 scripts/import-viplite-assets.py
python3 scripts/import-viplite-assets.py --check
```

Use `--source-tree tmp/npu-assets` to reuse the already imported diagnostic
assets without downloading them again. The importer verifies exact size,
SHA256, file modes and AArch64 ELF headers. It rejects unexpected runtime
payload files and refuses to replace mismatched imports. `--sysroot PATH`
also checks target libraries and strong symbol/version closure, reusing the
existing NPU diagnostic audit. Buildroot runs this check before installation.

Add this package's `Config.in` to the external menu and select
`BR2_PACKAGE_ORANGEPI_VIPLITE=y`. Include the package directory, both NPU asset
import scripts and `.local-viplite-assets` in the Nerves checksum inputs.
The existing external.mk discovers the package makefile automatically.
The package requires AArch64 glibc, threads and dynamic libraries. Its only
target dependencies are the glibc runtime libraries, already supplied by the
toolchain. No staging headers are needed for the prebuilt native tool.

The source-built kernel must provide the matching `vipcore` module and
`/dev/vipcore`. Load the module explicitly before native model execution.
Model CID, tensor format and shape must match the hardware/runtime. For a
separately staged, qualified model and config:

```sh
cd /root/npu-test
vpm_run -s sample.txt -l 1 -d 0 -t 5000 -b 0 --show_top5 0 --save_txt 0
```

The runtime reports `2.0.3.2-AW-2024-08-30`, numeric ABI `0x00020003`.
The current source kernel reports `2.0.3.5-AW-2026-03-17` with that same numeric
ABI. This exact pairing executed on hardware; matching the numeric ABI alone
does not establish compatibility with other revisions. Numerical correctness
requires output comparison, not only exit zero or reported inference time.

The pinned source does not establish redistribution rights for these vendor
binaries. `REDISTRIBUTE=NO` excludes them from Buildroot's redistributable
source collection; it does not grant permission to redistribute firmware.
All binaries remain in ignored local asset storage.
