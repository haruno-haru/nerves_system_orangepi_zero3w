"""Host integration checks against a supplied, real Zero 3W base DTB."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("header", ROOT / "scripts/configure-header.py")
header = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(header)


@unittest.skipUnless(os.environ.get("ORANGEPI_HEADER_BASE_DTB"),
                     "Set ORANGEPI_HEADER_BASE_DTB to the real board DTB")
class HeaderConfigurationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(os.environ["ORANGEPI_HEADER_BASE_DTB"]).resolve()
        cls.nodes, cls.reservations = header.parse_fdt(cls.base.read_bytes())
        cls.symbols = header.symbols(cls.nodes)
        cls.manifest = json.loads((header.OVERLAYS / "interfaces.json").read_text())
        for tool in ("dtc", "fdtoverlay"):
            if not shutil.which(tool):
                raise RuntimeError(f"Required host tool missing: {tool}")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="zero3w-header-test-")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)

    def patch_base(self, body):
        source = self.work / "input-change.dtso"
        source.write_text("/dts-v1/;\n/plugin/;\n" + body)
        overlay = self.work / "input-change.dtbo"
        result = self.work / "changed-input.dtb"
        subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", str(overlay),
                        str(source)], check=True, capture_output=True)
        subprocess.run(["fdtoverlay", "-i", str(self.base), "-o", str(result),
                        str(overlay)], check=True)
        return result

    def test_default_is_byte_identical(self):
        out = self.work / "default"
        header.compose(self.base, out, [])
        self.assertEqual((out / header.DTB_NAME).read_bytes(), self.base.read_bytes())

    def test_each_interface_enables_its_controller_and_real_pins(self):
        for name, item in self.manifest["interfaces"].items():
            with self.subTest(interface=name):
                out = self.work / name
                header.compose(self.base, out, [name])
                nodes, reserve = header.parse_fdt((out / header.DTB_NAME).read_bytes())
                controller = self.symbols[item["controller"]]
                self.assertTrue(header.enabled(nodes, controller))
                self.assertEqual(header.controller_pins(nodes, controller), set(item["pins"]))
                self.assertEqual(reserve, self.reservations)

    def test_compatible_profile_preserves_memory_usb_console_bluetooth_fan(self):
        chosen = ["i2c0", "s-twi2-header", "uart2", "uart7", "spi3",
                  "pwm0_0", "pwm0_1", "pwm0_2", "pwm0_3", "pwm0_4", "pwm0_8", "pwm0_9"]
        out = self.work / "combined"
        header.compose(self.base, out, chosen)
        nodes, reserve = header.parse_fdt((out / header.DTB_NAME).read_bytes())
        protected = ["uart0", "uart1", "pwm0_5", "sdc0", "sdc1", "sdc2",
                     "usbc0", "udc", "usbc2", "xhci2", "s_twi0", "s_twi1"]
        roots = [self.symbols[symbol] for symbol in protected]
        roots += [path for path in self.nodes if path.startswith("/memory") or
                  path == "/reserved-memory"]
        for path, properties in self.nodes.items():
            if any(path == root or path.startswith(root + "/") for root in roots):
                self.assertEqual(nodes[path], properties, path)
        self.assertEqual(reserve, self.reservations)
        self.assertEqual(set(json.loads((out / "header-selection.json").read_text())["selected"]),
                         set(chosen))

    def test_shared_pin_selections_fail_without_output(self):
        for pair in [("i2c2", "spi3"), ("i2c3", "spi3"), ("uart6", "spi3"),
                     ("i2c2", "uart6"), ("i2c1", "pwm0_9")]:
            with self.subTest(pair=pair), self.assertRaisesRegex(ValueError, "conflicts"):
                header.compose(self.base, self.work / "rejected", list(pair))
        self.assertFalse((self.work / "rejected").exists())

    def test_enabled_pinmux_owner_blocks_selection(self):
        base = self.patch_base('&uart0_pins_active { pins = "PB0", "PB1"; };\n')
        with self.assertRaisesRegex(ValueError, "already used by enabled.*uart@2500000"):
            header.compose(base, self.work / "rejected", ["uart2"])

    def test_gpio_consumer_blocks_selection(self):
        base = self.patch_base('&{/} { test-led { gpios = <&pio 1 4 0>; }; };\n')
        with self.assertRaisesRegex(ValueError, "already used by enabled /test-led"):
            header.compose(base, self.work / "rejected", ["pwm0_0"])

    def test_sensor_clock_zero_conflicts_with_spi_but_normal_camera_clocks_do_not(self):
        base = self.patch_base('&sensor0 { sensor0_mclk_id = <0>; };\n')
        with self.assertRaisesRegex(ValueError, "already used by enabled.*vind"):
            header.compose(base, self.work / "rejected", ["spi3"])

    def test_s_twi2_remap_refuses_existing_enabled_device(self):
        path = self.symbols["s_twi2"] + "/rtc@51"
        base = self.patch_base(f'&{{{path}}} {{ status = "okay"; }};\n')
        with self.assertRaisesRegex(ValueError, "Cannot remap s_twi2"):
            header.compose(base, self.work / "rejected", ["s-twi2-header"])

    def test_protected_pins_are_rejected_even_without_linux_pinctrl_claims(self):
        for controller, pins in [("uart0", ["PB9", "PB10"]),
                                 ("uart1", ["PG6", "PG7"]), ("pwm0_5", ["PD5"])]:
            with self.subTest(controller=controller), self.assertRaisesRegex(ValueError, "preserved"):
                header.changes_for(self.nodes, ["unsafe"], {"unsafe": {
                    "controller": controller, "pins": pins, "function": controller}})

    def test_unknown_duplicate_and_existing_output_are_rejected(self):
        for chosen in [["missing"], ["uart2", "uart2"]]:
            with self.subTest(chosen=chosen), self.assertRaises(ValueError):
                header.compose(self.base, self.work / "rejected", chosen)
        with self.assertRaisesRegex(ValueError, "already exists"):
            header.compose(self.base, self.work, [])


if __name__ == "__main__":
    unittest.main()
