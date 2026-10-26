# Nerves System for Orange Pi Zero 3W

Experimental bring-up for the Allwinner A733 board (six Cortex-A55 and two
Cortex-A76 cores). This is a separate target from the H618 Orange Pi Zero 3.

The first milestone is Nerves boot, Wi-Fi, and SSH/IEx, with USB debug access.
This system has not yet passed an on-board Nerves boot test.

The bootstrap build uses an explicitly imported, verified vendor kernel,
DTB, bootloader and Wi-Fi firmware/module set. It isolates Nerves userspace
integration from kernel changes. Rebuilding the vendor kernel and bootloader
from pinned sources is required before a distributable release. Local
bootstrap assets are excluded from Git; this is not a published Hex package.

RAM capacity comes from the vendor DRAM detection and U-Boot's 64-bit device
tree fixup. The image must not contain a capacity override. Only a 12 GiB
board has been inspected; other capacities still need physical validation.

Build on Linux with Erlang/OTP 29, compatible Elixir, Nerves bootstrap and
the Nerves system build prerequisites:

```sh
python3 scripts/import-baseline.py /path/to/captured-baseline
mix deps.get
mix compile
```

This initial layout has one boot/root slot and persistent application data.
It deliberately exposes no OTA upgrade task until rollback is implemented
and tested. Use a spare microSD and keep the original bootable card.
