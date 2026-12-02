# Vendor kernel preparation

This prepares Linux 6.6.98 for the A733 Orange Pi Zero 3W. The manifest pins
the vendor Git commit, Armbian compact configuration and 14 ordered patches.
Local patches follow the upstream patches in manifest order. Every downloaded
configuration/patch and local patch has an expected size and SHA256.
This source route is not yet integrated into the bootstrap system build.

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
kernel used Debian GCC 14.2.0-19; Nerves GCC 15.3.0 still needs compile
validation. One included patch fixes a GCC 15 host libbpf error.

```sh
# Use absolute paths; keep the output directory separate from source.
kernel_source=/absolute/path/linux-zero3w
kernel_output=/absolute/path/linux-zero3w-output
mkdir "$kernel_output"
cd "$kernel_source"
ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- \
    scripts/kconfig/merge_config.sh -m -O "$kernel_output" \
    .nerves-inputs/armbian.config .nerves-inputs/nerves-headless.fragment
make O="$kernel_output" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- olddefconfig
# Review the resolved configuration before compiling.
make O="$kernel_output" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- \
    Image modules allwinner/sun60i-a733-orangepi-zero3w.dtb
```

The fragment adds devtmpfs automount, explicitly selects Wi-Fi SDIO, disables
IPsec ESP as Armbian's family hook does, and gives modules a distinct release.
The base already supplies ext4, SquashFS/XZ/ZSTD, AIC modules, USB ACM/NCM
and 48-bit arm64 virtual addresses. Preserve those resolved settings plus
`PHYS_ADDR_T_64BIT`, `ZONE_DMA32`, SWIOTLB, vendor power/clock/MMC drivers and
DT DMA properties. Do not set a fixed RAM capacity: boot0 and U-Boot must
continue detecting memory and fixing the static DT's 64-bit memory size.
The fragment keeps other peripheral drivers until they can be tested.

Build `aic8800_bsp` and `aic8800_fdrv` together with this kernel, install
modules into a separate staging root, regenerate depmod data, and load BSP
first. Do not mix captured modules or another AIC DKMS driver into this tree.
Armbian's separate GPU module and proprietary multimedia userspace hooks are
not invoked. This preparation does not create a bootable Nerves system.

The kernel still needs matched AIC8800D80 SDIO firmware. The captured set
matches `armbian/firmware` commit `85521a44f05d300b70f1e48e3dbda3c03f0a4231`,
directory `aic8800/SDIO/aic8800D80`, with the lowercase rootfs alias
`/lib/firmware/aic8800d80` pointing there. Firmware redistribution terms and
corresponding source remain unresolved. Keep wireless-regdb separately.

This does not rebuild boot0, monitor or SCP firmware. Preserve the validated
board-specific boot0 and DRAM parameters; rebuilding vendor U-Boot still
requires those binary inputs and Orange Pi's packaging tools. Their complete
source and licensing are separate blockers to a distributable source build.

Full source preparation and `olddefconfig` have completed with Nerves GCC
15.3.0. The resolved configuration preserves the RAM, USB recovery, Wi-Fi
and rootfs requirements above. Image/DTB/module compilation and board boot
still need validation; configuration success does not prove compiler or
driver compatibility.
