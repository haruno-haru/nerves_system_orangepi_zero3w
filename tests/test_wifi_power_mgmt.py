"""Verify AIC8800 Wi-Fi always-online configuration, kernel patch registration, and regulatory DB loading."""
import hashlib
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH_NAME = "1019-aic8800-disable-sdio-pwrctrl-arpoffload-and-wire-power-mgmt.patch"
PATCH_PATH = ROOT / "linux/patches" / PATCH_NAME


class WifiPowerMgmtTest(unittest.TestCase):
    def test_patch_registered_in_series_and_manifest(self):
        series = (ROOT / "linux/patches/series").read_text().splitlines()
        self.assertIn(PATCH_NAME, series)

        manifest = json.loads((ROOT / "linux/source-manifest.json").read_text())
        entries = [p for p in manifest.get("local_patches", []) if p["name"] == PATCH_NAME]
        self.assertEqual(len(entries), 1)
        data = PATCH_PATH.read_bytes()
        self.assertEqual(entries[0]["size"], len(data))
        self.assertEqual(entries[0]["sha256"], hashlib.sha256(data).hexdigest())

    def test_patch_disables_sdio_pwrctrl_arpoffload_and_wires_set_power_mgmt(self):
        text = PATCH_PATH.read_text()
        self.assertIn("bsp/drivers/net/wireless/aic8800/aic8800_bsp/Makefile", text)
        self.assertIn("bsp/drivers/net/wireless/aic8800/aic8800_fdrv/Makefile", text)
        self.assertIn("bsp/drivers/net/wireless/aic8800/aic8800_fdrv/rwnx_main.c", text)
        self.assertIn("+CONFIG_SDIO_PWRCTRL ?= n", text)
        self.assertIn("+CONFIG_ARP_OFFLOAD =n", text)
        self.assertIn("+	return rwnx_send_me_set_ps_mode(rwnx_hw, ps_mode);", text)

    def test_kernel_fragment_defers_cfg80211_for_regdb_and_disables_default_ps(self):
        fragment = (ROOT / "linux/nerves-headless.fragment").read_text().splitlines()
        self.assertIn("CONFIG_CFG80211=m", fragment)
        self.assertIn("# CONFIG_CFG80211_DEFAULT_PS is not set", fragment)
        self.assertIn("CONFIG_MAC80211=m", fragment)

    def test_rootfs_disables_aic8800_power_save_and_uapsd(self):
        modprobe_conf = (ROOT / "rootfs_overlay/etc/modprobe.d/aic8800.conf").read_text()
        self.assertIn("options aic8800_fdrv ps_on=0 uapsd_queues=0 uapsd_timeout=0", modprobe_conf)

        init_script = (ROOT / "rootfs_overlay/usr/sbin/orangepi-init").read_text()
        self.assertIn("modprobe aic8800_fdrv ps_on=0 uapsd_queues=0 uapsd_timeout=0", init_script)


if __name__ == "__main__":
    unittest.main()
