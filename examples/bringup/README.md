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
`orangepi-init` logs Wi-Fi module and USB gadget setup to `/run/orangepi-init.log`,
in RAM; the boot partition is never written at runtime. To persist pre-BEAM logs
across reboots on `/root`, create `/root/orangepi-init/persist` (see the system
README).

`Zero3wBringup.Inventory.snapshot()` reads selected sysfs attributes, device
names and driver bindings. Inspect one section at a time, for example:

```elixir
inventory = Zero3wBringup.Inventory.snapshot()
inventory.classes["i2c-adapter"]
inventory.device_groups["dri"]
```

The inventory does not open peripheral devices, scan buses, load drivers or
change pin assignments. Missing or unreadable attributes are `nil`; an unavailable class
and a present class with no devices are reported separately. Enumeration
does not establish physical connector routing or successful hardware operation.
`inventory.buses["gpio"]` identifies GPIO character devices and their DT nodes.
Legacy `inventory.classes["gpio"]` uses different numbering; its names must
not be used as `/dev/gpiochip*` names.

The USB gadget exposes NCM networking and an ACM serial endpoint. NCM is
the intended SSH/IEx path; ACM does not yet run a console service.
Early bootloader/kernel failures still require another diagnostic path.

The memory tests use synthetic capacities, not claims that every listed
capacity corresponds to a sold or physically tested board variant.
