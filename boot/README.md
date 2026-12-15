# Orange Pi Zero 3W A/B boot chain

The vendor boot0 and boot_package occupy byte offsets 8192 and 16793600.
Partitions begin at 32 MiB and are 32 MiB aligned:

- `p1` (FAT32, 192 MiB at 32 MiB): `boot.scr`, `Image.{a,b}` and `sun60i-a733-orangepi-zero3w.{a,b}.dtb`.
- `p2` (Linux, 512 MiB at 224 MiB): RootFS slot A (`squashfs`).
- `p3` (Linux, 512 MiB at 736 MiB): RootFS slot B (`squashfs`).
- `p4` (Linux, 512 MiB+ at 1248 MiB, expanded): Application data (`/root`, `ext4`).

Both slots boot from `p1`, so Linux never mounts it. Only fwup writes it, in the
`complete`, `upgrade` and `prevent-revert` tasks. Upgrades also delete the
`nerves-boot.log` that earlier images wrote there.

The kernel is loaded at `0x41000000`, below the 16 MiB BL31 reservation at
`0x48000000`; the DTB is loaded at `0x4a000000`. Scratch buffers `0x4d000000`
and `0x4d100000` (128 KiB each) hold the raw Nerves metadata and saved live
U-Boot environment during slot selection. These addresses are independent of
installed RAM capacity.

Use the static vendor DTB. U-Boot updates its memory node from DRAM detection
before entering Linux. Do not substitute a live DTB captured from one board.

The raw Nerves metadata block sits at MMC sector `2048` (`0x800`, 1 MiB,
128 KiB = `0x20000` bytes matching vendor U-Boot's compiled `CONFIG_ENV_SIZE`
and `/etc/fw_env.config`). During boot, `boot.cmd` saves U-Boot's live
environment, imports only the CRC-verified Nerves metadata with `env import -d -c`,
tracks single-attempt trial boot (`nerves_fw_booted=1`) and automatic rollback
when an unvalidated slot fails before `Nerves.Runtime.validate_firmware/0` runs,
writes back only when state changes (zero MMC writes on validated boots), and
restores U-Boot's live environment before booting the selected slot.
