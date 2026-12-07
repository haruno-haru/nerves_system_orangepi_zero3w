# Orange Pi Zero 3W Bluetooth helper

The helper attaches the board's AIC Bluetooth controller on ttyS1 with H4,
1500000 baud and flow control. Shared AIC SDIO drivers and firmware must already
be loaded. `orangepi-bluetooth check` verifies prerequisites without changing
hardware; `orangepi-bluetooth run` keeps the UART attachment in the foreground.
LE mode, discovery, connections and pairing remain explicit caller operations.

Send TERM to the helper process for normal shutdown and allow at least fifteen
seconds before considering it stuck. Do not terminate hciattach first or kill
the helper while its cleanup is running. The helper ignores repeated TERM,
INT and HUP during cleanup.

On requested shutdown, it verifies its hciattach child by PID, parent and Linux
process start time, finds only the HCI controller routed through ttyS1, then
requests `btmgmt --index INDEX power off` while the UART is still attached.
The management command has a five-second outer timeout and one-second kill
grace. It omits btmgmt's `--timeout`, which otherwise delays exit after the
response. A zero exit alone is insufficient: the helper checks the successful
Set Powered response and absence of the powered setting.

The management response precedes the kernel's final reset and transport close.
The helper then runs `hciconfig hciN down`, also bounded to five seconds plus
one-second kill grace. Its synchronous HCIDEVDOWN ioctl takes the same kernel
request mutex as the pending close, so it waits for that work before UART
detach. Logs distinguish management-powered-off state from completed close.
This completion does not itself certify the controller's Reset response;
hardware qualification checks that event in an HCI capture.

After the close attempt, the helper terminates and reaps its child, then releases
BT_WAKE. A missing controller, rejected response or timeout is logged and
still proceeds through cleanup. Natural hciattach exit also releases BT_WAKE.
Cleanup preserves unrelated controllers, Wi-Fi rfkill and the loaded modules.
The existing policy leaves the board's Bluetooth rfkill entry unblocked.

Power-off before UART detach allows the kernel's reset-on-close operation to
complete while the transport remains available. The local hardware audit
verified Reset Command Complete with success after an actual GATT transaction
using this sequence. A separate intermittent link-establishment failure remains
unresolved; correct shutdown does not certify connection reliability. This is not a pairing, encryption or long-term
reliability claim. Supervisors should preserve helper output to distinguish
confirmed power-off from fallback cleanup.

Linux host regression tests use the exact lifecycle with fake UART/HCI paths
and management commands, without Bluetooth access:

```sh
python3 -m unittest discover -s tests -p 'test_bluetooth_lifecycle.py' -v
```

The package also applies three local BlueZ 5.86 fixes: noninteractive output
without an input object, preservation of global monitor records in filtered
captures, and correct separation of all 15 PHY arguments in the command menu.
The last fix lets `btmgmt phy` submit a complete selected mask, including every
BR/EDR token, without the erroneous `Too many arguments: 15 > 13` rejection.
It does not change the selected PHYs or radio policy by itself.

`tests/test_bluetooth_tools.py` checks exact affected source logic and the real
Buildroot local download backend. On Linux, its PHY test passes the actual
menu through the shell parser and setter, reproduces the original rejection,
verifies all 15 tokens encode mask 0x7fff, and retains rejection of 16 arguments.
Set `ORANGEPI_BLUEZ_SOURCE` to unpatched BlueZ 5.86 sources and
`ORANGEPI_BUILDROOT_SOURCE` to Buildroot sources when running this test.
