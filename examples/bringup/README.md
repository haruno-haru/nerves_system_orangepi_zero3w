# Bring-up application

This minimal application enables USB networking and SSH/IEx through
NervesPack. Wi-Fi is available for configuration after reaching IEx. It
contains no saved SSID, password or SSH key.

```sh
export MIX_TARGET=orangepi_zero3w
export NERVES_AUTHORIZED_KEYS_FILE="$HOME/.ssh/id_ed25519.pub"
mix deps.get
mix firmware
```

Do not flash the working Armbian card. The system is experimental and has
no OTA rollback yet. Use the generated firmware only on the spare card
after its image checks pass.

StartupGuard and its initialization handshake deadline are disabled until
rollback is available. Erlang heartbeat and hardware watchdog monitoring remain
enabled.

At the IEx prompt, `Zero3wBringup.hardware()` reads the memory map passed
by the bootloader. Startup also saves this report to `/root/bringup/hardware.txt`.
The boot FAT partition receives `nerves-boot.log` before the BEAM starts.

The USB gadget exposes NCM networking and an ACM serial endpoint. NCM is
the intended SSH/IEx path; ACM does not yet run a console service.
Early bootloader/kernel failures still require another diagnostic path.

The memory tests use synthetic capacities, not claims that every listed
capacity corresponds to a sold or physically tested board variant.
