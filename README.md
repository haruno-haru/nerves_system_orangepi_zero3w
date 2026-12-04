# Nerves System for Orange Pi Zero 3W

Experimental bring-up for the Allwinner A733 board (six Cortex-A55 and two
Cortex-A76 cores). This is a separate target from the H618 Orange Pi Zero 3.

The source-built system boots on a 12 GiB board, with USB networking and
SSH/IEx access. Wi-Fi scanning and persistence across a software reboot have
been verified. Wi-Fi association and the other peripherals still need testing.

The system builds the vendor kernel, board DTB and matched AIC Wi-Fi modules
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
mix deps.get
mix compile
```

The import checks 13 boot/firmware files and preserves the Wi-Fi firmware
alias. It never imports a kernel or modules into the source build. See
[linux/README.md](linux/README.md) for kernel pins and build details.

The original 0.0.1-dev bootstrap firmware uses captured kernel artifacts.
Its import remains available with `scripts/import-baseline.py --bootstrap`.
Keep a validated bootstrap image while testing the source-built system.

This initial layout has one boot/root slot and persistent application data.
It deliberately exposes no OTA upgrade task until rollback is implemented
and tested. Use a spare microSD and keep the original bootable card.


Use `mix burn` or fwup to apply the `.fw` directly to the physical card. The
existing `expand=true` layout then allocates the remaining capacity to the
application partition, which Nerves Runtime formats on first boot. A copied
raw `.img` preserves the image's partition sizes; it does not automatically
expand on first boot.
