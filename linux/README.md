# Kernel source build

This prepares Linux 6.6.98 for the A733 Orange Pi Zero 3W. The manifest pins
the vendor Git commit, Armbian compact configuration and 14 ordered patches.
Local patches follow the upstream patches in manifest order. Every downloaded
configuration/patch and local patch has an expected size and SHA256.

The normal Nerves build enables Buildroot's Linux package through
`nerves_defconfig` and `integration.mk`. Buildroot downloads the pinned Git
commit using shallow, filtered fetches and checks the generated Git4 archive
against `linux.hash`. The verified compact config and original upstream
patches live in `upstream/`; `verify-inputs.py` checks their hashes and both
patch series before application, then records the applied order.

The normal Buildroot Linux build compiles all configured modules and lets
Kbuild generate `modules.order`. A post-build hook also builds the matching
PowerVR module into `.nerves-gpu`, avoiding stale generated files shipped in
the vendor archive. Both use normal kernel module installation and stripping;
the external GPU entry is appended to installed `modules.order` before the
Buildroot final depmod step. No module is automatically loaded by these hooks.
`LOCALVERSION=` suppresses the Git-dependent `+`; installation still uses
the actual probed kernel release. Build outputs include `kernel.release` and
`kernel-source.json` for inspection. Boot binaries and Wi-Fi firmware come
from the separate vendor-assets package, which supplies no captured modules.

The source-built Nerves system has booted with USB SSH and 12 GiB RAM. The
expanded set of 464 configured modules plus PowerVR has compiled with the
existing SDK and passed isolated installation, dependency and symbol checks.
The CE configuration adds four expected modules to that baseline: `sunxi-ce`,
`af_alg`, `algif_hash` and `algif_skcipher`. Verify the generated module order
and dependency closure after rebuilding; the baseline result does not validate
these new modules.
These build checks do not establish physical peripheral operation. Preserve
the recovery firmware while qualifying hardware. The manual preparation
script below remains available for isolated reproduction.

From the repository root, choose a new or empty directory whose parent exists:

```sh
python3 scripts/prepare-vendor-kernel.py --destination /absolute/path/linux-zero3w --dry-run
python3 scripts/prepare-vendor-kernel.py --destination /absolute/path/linux-zero3w
```

Dry-run verifies the small downloads without creating the destination or
fetching Linux. Preparation fetches the exact Git commit, checks its identity,
applies patches in manifest order, and stages separate configuration inputs in
`.nerves-inputs/`. It does not run make, change boot media or overwrite existing
work. On failure, a partial destination remains for inspection; retry with a
new empty directory after fixing the failure. `prepared.json` is written only
after all patches apply.

Use Linux to resolve the configuration and build. Install Git, Python 3,
make, flex, bison, a suitable arm64 cross compiler, OpenSSL/libelf development
headers and dwarves/pahole. The base enables DWARF5/BTF. The captured vendor
kernel used Debian GCC 14.2.0-19. Nerves GCC 15.3.0 has built the Image, board
DTB, all 464 configured modules and PowerVR. One upstream patch fixes a GCC 15
host libbpf error. Local patches fix two source paths, remove the PowerVR
global `.SECONDARY` declaration that conflicts with GNU make 4.4 Kbuild, and
map the Nerves compiler triplet to the existing AArch64 GNU profile. The GPU
patches do not change compiler flags. Put the selected cross compiler on PATH
before running make.

```sh
# Use absolute paths; keep the output directory separate from source.
kernel_source=/absolute/path/linux-zero3w
kernel_output=/absolute/path/linux-zero3w-output
cross_compile=aarch64-nerves-linux-gnu-
mkdir "$kernel_output"
cd "$kernel_source"
ARCH=arm64 CROSS_COMPILE="$cross_compile" \
    scripts/kconfig/merge_config.sh -m -O "$kernel_output" \
    .nerves-inputs/armbian.config .nerves-inputs/nerves-headless.fragment
make O="$kernel_output" ARCH=arm64 CROSS_COMPILE="$cross_compile" olddefconfig
# Review the resolved configuration before compiling.
make -j4 O="$kernel_output" ARCH=arm64 CROSS_COMPILE="$cross_compile" \
    Image allwinner/sun60i-a733-orangepi-zero3w.dtb
make -j4 O="$kernel_output" ARCH=arm64 CROSS_COMPILE="$cross_compile" \
    bsp/drivers/net/wireless/aic8800/aic8800_bsp/aic8800_bsp.ko \
    bsp/drivers/net/wireless/aic8800/aic8800_fdrv/aic8800_fdrv.ko
```

The fragment adds devtmpfs automount, explicitly selects Wi-Fi SDIO, disables
IPsec ESP as Armbian's family hook does, and gives modules a distinct release.
The base already supplies ext4, SquashFS/XZ/ZSTD, AIC modules, USB ACM/NCM
and 48-bit arm64 virtual addresses. Preserve those resolved settings plus
`PHYS_ADDR_T_64BIT`, `ZONE_DMA32`, SWIOTLB, vendor power/clock/MMC drivers and
DT DMA properties. Do not set a fixed RAM capacity: boot0 and U-Boot must
continue detecting memory and fixing the static DT's 64-bit memory size.
The fragment keeps other peripheral drivers until they can be tested.
It keeps both regulator virtual-consumer drivers disabled; patch 1024 removes
the AXP2101 regulator `select` that would otherwise override the fragment, and
`integration.mk` rejects any resolved `.config` that re-enables either option.
Patch 1025 builds `aic8800_fdrv` without RWNX function-entry traces; pass
`CONFIG_RWNX_DBG=y` to make for a tracing build.

Patch 1026 restores the passive CPU thermal thresholds to 70 C and binds
`pwm-fan` to four active trips at 65/70/75/80 C (levels 1/2/3/4) on both CPU
thermal zones, keeping normal 1000 ms polling at idle while allowing live
tuning via `trip_point_N_temp` (`THERMAL_WRITABLE_TRIPS=y`). Patch 1027 fixes
`drivers/thermal/gov_step_wise.c` so a cool thermal zone cannot activate or
hold a shared cooling device driven high by another zone; re-check this core
governor patch on any future kernel version bump because upstream reworked
`step_wise` after Linux 6.6.

The Crypto Engine uses the standard AF_ALG cipher/hash interfaces. Patch 1007
matches its v5 DMA mask to the 40-bit descriptor format and writes complete
addresses when moving between high and low memory. Hardware entropy injection
and secure-key interfaces remain disabled. Loading `sunxi-ce` registers multiple
algorithms at priority 260, which can affect generic kernel crypto selection;
known-answer tests should bind explicit driver names such as `ss-cbc-aes`,
`ss-ctr-aes` and `ss-sha256` and verify hardware activity separately.

Build `aic8800_bsp` and `aic8800_fdrv` together with this kernel, install
modules into a separate staging root, regenerate depmod data, and load BSP
first. Do not mix captured modules or another AIC DKMS driver into this tree.
Use `include/config/kernel.release` from the output directory for module
installation; the vendor version script can append `+` for a patched Git tree.
The integrated build includes the separate GPU module. It does not install
proprietary GPU, NPU or multimedia userspace; those runtimes and their firmware
need separate provenance and compatibility checks. The standalone preparation
script and minimal build example above do not create a bootable Nerves system.

The kernel still needs matched AIC8800D80 SDIO firmware. The captured set
matches `armbian/firmware` commit `85521a44f05d300b70f1e48e3dbda3c03f0a4231`,
directory `aic8800/SDIO/aic8800D80`, with the lowercase rootfs alias
`/lib/firmware/aic8800d80` pointing there. Firmware redistribution terms and
corresponding source remain unresolved. Keep wireless-regdb separately.

This does not rebuild boot0, monitor or SCP firmware. Preserve the validated
board-specific boot0 and DRAM parameters; rebuilding vendor U-Boot still
requires those binary inputs and Orange Pi's packaging tools. Their complete
source and licensing are separate blockers to a distributable source build.

The initial module expansion retained `6.6.98-nerves-sun60iw2` and preserved the existing
Image, DTB, resolved configuration and all previously exported symbols. The
464 in-tree modules plus PowerVR occupy about 27 MiB after stripping. Standard
SPI-NG/spidev support is already built in; device-tree routing and external
wiring still determine available interfaces. Image installation also preserves
`sun60i-a733-orangepi-zero3w.base.dtb` for reproducible header composition.
Firmware and bootloader binary caveats remain.
