"""Keep test-only regulator consumers and AIC8800 entry traces out of the kernel build."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCHES = ROOT / "linux/patches"
WIFI_PM = "1019-aic8800-disable-sdio-pwrctrl-arpoffload-and-wire-power-mgmt.patch"
VIRTUAL = "1024-sunxi-axp2101-drop-regulator-virtual-consumer-select.patch"
RWNX = "1025-aic8800-disable-rwnx-debug-entry-traces.patch"
KCONFIG = "bsp/drivers/power/Kconfig"
AIC = "bsp/drivers/net/wireless/aic8800"
FDRV_MAKEFILE = AIC + "/aic8800_fdrv/Makefile"
FDRV_MODULE = AIC + "/aic8800_fdrv/aic8800_fdrv.ko"
WIFI_PM_FILES = (AIC + "/aic8800_bsp/Makefile", FDRV_MAKEFILE, AIC + "/aic8800_fdrv/rwnx_main.c")


def diff_lines(name):
    text = (PATCHES / name).read_text()
    body = text[text.index("\ndiff --git ") + 1:]
    files = re.findall(r"^diff --git a/(\S+) b/\S+$", body, re.M)
    lines = body.splitlines()
    removed = [line[1:] for line in lines if line.startswith("-") and not line.startswith("--- ")]
    added = [line[1:] for line in lines if line.startswith("+") and not line.startswith("+++ ")]
    return files, removed, added


class LogNoisePatchTest(unittest.TestCase):
    def test_patches_follow_wifi_power_patch_in_series_and_manifest(self):
        series = (PATCHES / "series").read_text().splitlines()
        self.assertIn(WIFI_PM, series)
        self.assertIn(VIRTUAL, series)
        self.assertIn(RWNX, series)
        self.assertLess(series.index(WIFI_PM), series.index(VIRTUAL))
        self.assertLess(series.index(VIRTUAL), series.index(RWNX))

        manifest = json.loads((ROOT / "linux/source-manifest.json").read_text())
        for name in (VIRTUAL, RWNX):
            entries = [p for p in manifest["local_patches"] if p["name"] == name]
            self.assertEqual(len(entries), 1)
            data = (PATCHES / name).read_bytes()
            self.assertEqual(entries[0]["size"], len(data))
            self.assertEqual(entries[0]["sha256"], hashlib.sha256(data).hexdigest())

    def test_virtual_consumer_patch_only_drops_the_select(self):
        self.assertEqual(diff_lines(VIRTUAL),
                         ([KCONFIG], ["\tselect REGULATOR_VIRTUAL_CONSUMER"], []))

    def test_rwnx_patch_only_flips_the_default(self):
        self.assertEqual(diff_lines(RWNX),
                         ([FDRV_MAKEFILE], ["CONFIG_RWNX_DBG ?= y"], ["CONFIG_RWNX_DBG ?= n"]))

    def test_fragment_disables_both_virtual_consumer_drivers(self):
        fragment = (ROOT / "linux/nerves-headless.fragment").read_text().splitlines()
        self.assertIn("# CONFIG_REGULATOR_VIRTUAL_CONSUMER is not set", fragment)
        self.assertIn("# CONFIG_AW_REGULATOR_VIRTUAL_CONSUMER is not set", fragment)

    def test_integration_guard_rejects_virtual_consumer_config(self):
        mk = (ROOT / "linux/integration.mk").read_text()
        self.assertIn("ORANGEPI_CHECK_KERNEL_CONFIG", mk)
        self.assertIn("CONFIG_(AW_)?REGULATOR_VIRTUAL_CONSUMER=", mk)


@unittest.skipUnless(os.environ.get("ORANGEPI_LOGNOISE_KERNEL_SOURCE"),
                     "Set ORANGEPI_LOGNOISE_KERNEL_SOURCE to vendor sources before patch 1019")
class LogNoiseSourceTest(unittest.TestCase):
    def test_patches_apply_after_wifi_power_patch(self):
        source = Path(os.environ["ORANGEPI_LOGNOISE_KERNEL_SOURCE"]).resolve()
        with tempfile.TemporaryDirectory(prefix="zero3w-lognoise-test-") as directory:
            work = Path(directory)
            for relative in (KCONFIG,) + WIFI_PM_FILES:
                (work / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / relative, work / relative)
            for name in (WIFI_PM, VIRTUAL, RWNX):
                for args in (["--check"], []):
                    subprocess.run(["git", "apply", *args, str(PATCHES / name)],
                                   cwd=work, check=True, capture_output=True)
            kconfig = (work / KCONFIG).read_text()
            block = re.search(r"^config AW_REGULATOR_AXP2101\n(.*?)^\S", kconfig, re.M | re.S)
            self.assertIsNotNone(block)
            self.assertIn("\tselect REGULATOR\n", block.group(1))
            self.assertNotIn("select REGULATOR_VIRTUAL_CONSUMER", kconfig)
            makefile = (work / FDRV_MAKEFILE).read_text().splitlines()
            self.assertEqual([line for line in makefile if line.startswith("CONFIG_RWNX_DBG")],
                             ["CONFIG_RWNX_DBG ?= n"])
            self.assertIn("ccflags-$(CONFIG_RWNX_DBG) += -DCONFIG_RWNX_DBG", makefile)


@unittest.skipUnless(os.environ.get("ORANGEPI_LOGNOISE_KERNEL_BUILD"),
                     "Set ORANGEPI_LOGNOISE_KERNEL_BUILD to the built Buildroot linux directory")
class LogNoiseBuildTest(unittest.TestCase):
    def setUp(self):
        self.build = Path(os.environ["ORANGEPI_LOGNOISE_KERNEL_BUILD"]).resolve()

    def test_resolved_config_keeps_pmic_regulators_without_virtual_consumers(self):
        config = (self.build / ".config").read_text().splitlines()
        for line in ("# CONFIG_REGULATOR_VIRTUAL_CONSUMER is not set",
                     "# CONFIG_AW_REGULATOR_VIRTUAL_CONSUMER is not set",
                     "CONFIG_REGULATOR=y", "CONFIG_AW_MFD_AXP2101_I2C=y",
                     "CONFIG_AW_REGULATOR_AXP2101=y"):
            self.assertIn(line, config)
        self.assertEqual([line for line in config if "RWNX_DBG" in line], [])

    def test_kernel_has_no_virtual_consumer_driver(self):
        self.assertNotIn("regulator_virtual_probe", (self.build / "System.map").read_text())

    def test_fdrv_module_has_no_entry_trace_format(self):
        self.assertNotIn(b">>> %s()", (self.build / FDRV_MODULE).read_bytes())


if __name__ == "__main__":
    unittest.main()
