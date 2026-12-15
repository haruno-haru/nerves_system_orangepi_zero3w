# Nerves System for Orange Pi Zero 3W

Experimental bring-up for the Allwinner A733 board (six Cortex-A55 and two
Cortex-A76 cores). This is a separate target from the H618 Orange Pi Zero 3.

The source-built system boots on a 12 GiB board, with USB networking and
SSH/IEx access. Wi-Fi scanning, Bluetooth LE discovery and persistence across
a software reboot have been verified. Native hardware tests also cover GPU
rendering and compute, Vulkan image transfer, G2D fill/blit and H.264 encoding.
These are bounded functional checks, not API conformance or performance claims.
Wi-Fi association, external connectors and other operations still need testing.

The system builds the vendor kernel, board DTB and matched peripheral modules
from pinned sources and verified patches through Buildroot. Boot components
and Wi-Fi firmware are imported separately from a verified local baseline.
Their source and redistribution requirements remain unresolved. Local binary
inputs are excluded from Git; this is not a published Hex package.

RAM capacity comes from the vendor DRAM detection and U-Boot's 64-bit device
tree fixup. The image must not contain a capacity override. Only a 12 GiB
board has been boot-tested; other capacities still need physical validation.

Build on Linux with Erlang/OTP 29, compatible Elixir, Nerves bootstrap and
the Nerves system build prerequisites:

```sh
python3 scripts/import-baseline.py /path/to/captured-baseline
python3 scripts/import-powervr-assets.py
python3 scripts/import-cedar-assets.py
python3 scripts/import-viplite-assets.py
mix deps.get
mix compile
```

The import checks 13 boot/firmware files and preserves the Wi-Fi firmware
alias. It never imports a kernel or modules into the source build. See
[linux/README.md](linux/README.md) for kernel pins and build details.

The default configuration includes native diagnostic tools and the local
PowerVR, Cedar and VIPLite providers. Their importers verify pinned vendor assets;
the binaries and headers remain excluded from Git and have unresolved
redistribution rights. See [PowerVR](package/orangepi-powervr/README.md) and
[Cedar](package/orangepi-cedar/README.md) for asset and ABI requirements.
The [VIPLite runtime](package/orangepi-viplite/README.md) installs inference
libraries and its native runner; models are separate, and independent NPU
numerical qualification is still in progress.
An SDK assembled with these assets is not automatically redistributable.

Header buses are opt-in through `BR2_ORANGEPI_HEADER_INTERFACES`. The image
build checks pin conflicts before applying selections to the original board
DTB. See [header configuration](board/header-overlays/README.md).
Bluetooth controller attachment is also explicit; run
`orangepi-bluetooth check`, then keep `orangepi-bluetooth run` supervised while
using the controller. Neither diagnostic package automatically starts services.

Native qualification programs live in [examples/bringup/native](examples/bringup/native/README.md).
Application library boundaries and names are not defined by these diagnostics.

The original 0.0.1-dev bootstrap firmware uses captured kernel artifacts.
Its import remains available with `scripts/import-baseline.py --bootstrap`.
Keep a validated bootstrap image while testing the source-built system.

The current layout uses dual A/B firmware slots (`p1` 192 MiB FAT32 boot with
`Image.{a,b}` and `sun60i-a733-orangepi-zero3w.{a,b}.dtb`, `p2` 512 MiB RootFS A,
`p3` 512 MiB RootFS B, and `p4` expandable ext4 application data at `/root`),
raw Nerves metadata at 1 MiB (`CONFIG_ENV_SIZE = 128 KiB`), atomic staged
`upgrade.{a,b}` tasks, full `ops.fw` operations (`validate`, `revert`,
`prevent-revert`, `factory-reset`, `status`, `expand`), and automatic single-attempt
rollback in [boot/boot.cmd](boot/boot.cmd). Physical 12 GiB hardware testing has
verified 4-partition A/B boot, `/dev/rootdisk0p4` expansion, live USB NCM SSH OTA
(`A -> B` and `B -> A`), unvalidated double-upgrade rejection, automatic U-Boot
rollback on unvalidated reboot, `Nerves.Runtime.validate_firmware/0` promotion
and reboot persistence, and `Nerves.Runtime.revert/1` in both directions. Keep a
known-good recovery card when testing system changes.

`orangepi-init` runs before the BEAM. It loads the Wi-Fi modules, starts the USB
debug gadget and logs both to `/run/orangepi-init.log` in RAM. It never mounts
the boot partition. To keep this log across reboots, create
`/root/orangepi-init/persist`. Each later boot then writes a snapshot to
`/root/orangepi-init/boot.log`, with the kernel log capped at 256 KiB, and keeps
the previous one as `boot.log.1`. Delete the directory to turn this off. `/root`
is formatted after the BEAM starts, so the first boot after flashing or a
factory reset is never saved. To read a saved log from a card on macOS:
`sudo $(brew --prefix e2fsprogs)/sbin/debugfs -R 'cat /orangepi-init/boot.log' /dev/rdiskNs4`
(opens the partition read-only).

Use `mix burn` or fwup to apply the `.fw` directly to the physical card. The
existing `expand=true` layout then allocates the remaining capacity to the
application partition, which Nerves Runtime formats on first boot. A copied
raw `.img` preserves the image's partition sizes; it does not automatically
expand on first boot.
