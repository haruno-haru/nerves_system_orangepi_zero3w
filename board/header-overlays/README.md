# Optional header configuration

These overlays enable explicit alternatives on the Orange Pi Zero 3W A733
40-pin header. The default is no selection. Set the Buildroot string option
`BR2_ORANGEPI_HEADER_INTERFACES` to a space-separated selection, for example:

```text
BR2_ORANGEPI_HEADER_INTERFACES="i2c0 uart2 spi3 pwm0_0"
```

Every post-image run reads this option from the resolved `BR2_CONFIG` file,
composes on the host and stages the canonical board DTB before firmware
packaging. No runtime overlay loader is required. For a standalone preview:

```sh
python3 scripts/configure-header.py --list
python3 scripts/configure-header.py \
  --base /path/to/original/sun60i-a733-orangepi-zero3w.dtb \
  --output-dir /path/to/new/header-output \
  i2c0 uart2 spi3 pwm0_0
```

The output directory must not already exist. It contains the composed board
DTB, selected `.dtbo` files, and `header-selection.json` recording names, pins,
changed properties and input/output hashes. Use the original board DTB as the
base for each selection. With no interface arguments, the output DTB is byte
identical to the input. `--dtc` and `--fdtoverlay` accept Buildroot host-tool
paths; otherwise both tools must be on PATH.

`post-createfs.sh` runs `scripts/stage-header.py` with Buildroot's `HOST_DIR`
tools. It always uses `images/sun60i-a733-orangepi-zero3w.base.dtb`, preserved
by the kernel install hook. It writes the validated canonical DTB and
`images/header-selection.json`, which also records the resolved config SHA256
and configured selection. The config is parsed as data, never sourced or
evaluated as shell commands. Host DTC is selected by the system Config.in.

Emptying or removing the option restores the exact original DTB on the next
post-image run. Changing a selection recomposes from the base, so previous
overlays never accumulate. A missing base, tool error, malformed selection or
pin conflict stops packaging and leaves the prior staged files intact. Both
outputs are prepared before replacement; an ordinary replacement error rolls
back the files already replaced. The DTB and receipt are separate file
replacements, not a filesystem transaction that protects against power loss.
Neither helper edits boot.cmd, the boot package, a mounted card or a running
board. No interfaces are enabled unless selected in the resolved config.

| Selection | Physical pins | Incompatible selections |
| --- | --- | --- |
| `i2c0` | SCL 5, SDA 3 | None in this set |
| `i2c1` | SCL 40, SDA 38 | `pwm0_9` |
| `i2c2` | SCL 23, SDA 19 | `spi3`, `uart6` |
| `i2c3` | SCL 21, SDA 26 | `spi3` |
| `s-twi2-header` | SCL 28, SDA 27 | Existing S-TWI2 clients, enabled IR/PWM on PL4 |
| `uart2` | TX 11, RX 13 | None in this set |
| `uart6` | TX 24, RX 23 | `spi3`, `i2c2` |
| `uart7` | TX 16, RX 18 | Enabled S-PWM/IR/debug alternatives on PL2/PL3 |
| `spi3` | MOSI 19, MISO 21, CLK 23, CS0 24, CS1 26 | `i2c2`, `i2c3`, `uart6` |
| `pwm0_0` | 7 | Enabled I2S0 |
| `pwm0_1` | 32 | None in this set |
| `pwm0_2` | 36 | None in this set |
| `pwm0_3` | 33 | None in this set |
| `pwm0_4` | 37 | None in this set |
| `pwm0_8` | 35 | Enabled I2S0 |
| `pwm0_9` | 40 | `i2c1`, enabled I2S0 |

I2S0 also conflicts with `i2c1`. The selector checks enabled pinmux/GPIO
consumers in the supplied base, not only this table. UART0 console pins 8/10,
Bluetooth UART1, Wi-Fi control, PMIC, USB-C control and the fan output are
reserved. UART0 stays reserved even though firmware configures its pins outside
Linux pinctrl. VIN camera clock states are checked against enabled sensors:
the stock sensors use PE5/PE9, while selecting MCLK0 would conflict with
SPI3/UART6 on PE0. The selector does not disable a competing board function.

`s-twi2-header` moves the existing S-TWI2 controller from PL10/PL11 to PL4/PL5;
it refuses an enabled child device on that bus. This is an alternate pin route,
not an extra controller. The default enabled i2c-15 does not reach pins 27/28.
`spi3` requires the existing two spidev children rather than replacing another
configured peripheral. GPIO, I2C, UART and SPI device numbering must be resolved
from the running tree, not assumed from physical header numbers.

The selector allows only the selected status and pin-list changes. It rejects
any other property, node or memory-reservation change after `fdtoverlay`, so
memory, USB configuration, console, Bluetooth and fan configuration remain
unchanged. U-Boot still applies its normal detected-RAM fixups at boot.

DT enablement is not a functional test. The corresponding kernel drivers and
userspace API/tools must be included. Header GPIO signals are 3.3 V. UART/SPI
loopback needs wiring, I2C needs an identified peripheral and PWM needs a
measurement device. Do not connect outputs together or probe internal buses
as a substitute for a header test.

Host validation against the real board DTB:

```sh
ORANGEPI_HEADER_BASE_DTB=/path/to/original/sun60i-a733-orangepi-zero3w.dtb \
  python3 -m unittest discover -s tests -p 'test_header_*.py' -v
```

These tests compile/apply every interface and a compatible combined selection,
verify unchanged memory/USB/console/Bluetooth/fan data, and exercise rejected
overlaps, GPIO consumers, camera clock conflicts and S-TWI2 remapping with an
existing client. Staging tests cover repeated builds, changing/removing a
selection, preserved prior images after rejection and replacement rollback.
Tests create only temporary host files. Without the explicit base path the
DTB integration tests report skipped, not hardware validation.
