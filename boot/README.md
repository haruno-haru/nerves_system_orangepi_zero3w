# Bootstrap boot chain

The vendor boot0 and boot_package occupy byte offsets 8192 and 16793600.
Partitions begin at 32 MiB. The kernel is loaded at 0x41000000, below the
16 MiB BL31 reservation at 0x48000000; the DTB is loaded at 0x4a000000.
These addresses are independent of installed RAM capacity.

Use the static vendor DTB. U-Boot updates its memory node from DRAM detection
before entering Linux. Do not substitute a live DTB captured from one board.

The raw Nerves metadata at 1 MiB is separate from the vendor's ext4 U-Boot
environment. No boot selection, redundant environment or rollback is claimed.
