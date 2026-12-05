"""Check that the orphan I2S0 machine patch changes only its status."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
DTS = Path("arch/arm64/boot/dts/allwinner/sun60i-a733-orangepi-zero3w.dts")
PATCH = ROOT / "linux/patches/1006-orangepizero3w-disable-orphan-i2s0-machine.patch"
SPEC = importlib.util.spec_from_file_location("header", ROOT / "scripts/configure-header.py")
header = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(header)


@unittest.skipUnless(os.environ.get("ORANGEPI_I2S_KERNEL_SOURCE"),
                     "Set ORANGEPI_I2S_KERNEL_SOURCE to vendor sources before patch 1006")
class I2sConfigurationTest(unittest.TestCase):
    def test_only_orphan_machine_status_changes(self):
        source = Path(os.environ["ORANGEPI_I2S_KERNEL_SOURCE"]).resolve()
        with tempfile.TemporaryDirectory(prefix="zero3w-i2s-test-") as directory:
            work = Path(directory)
            (work / DTS).parent.mkdir(parents=True)
            shutil.copyfile(source / DTS, work / DTS)
            subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=work, check=True, capture_output=True)
            subprocess.run(["git", "apply", str(PATCH)], cwd=work, check=True, capture_output=True)
            trees = []
            for name, dts in (("before", source / DTS), ("after", work / DTS)):
                result = subprocess.run([
                    "cc", "-E", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                    "-I" + str(source / DTS.parent),
                    "-I" + str(source / "scripts/dtc/include-prefixes"),
                    "-I" + str(source / "bsp/include"), str(dts)
                ], check=True, capture_output=True)
                preprocessed = work / (name + ".dts")
                preprocessed.write_bytes(result.stdout)
                blob = work / (name + ".dtb")
                subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", str(blob),
                                str(preprocessed)], check=True, capture_output=True)
                trees.append(header.parse_fdt(blob.read_bytes()))
            (before, reservations), (after, new_reservations) = trees
            symbols = header.symbols(before)
            machine = symbols["i2s0_mach"]
            self.assertEqual(before[machine]["status"], b"okay\0")
            for name in ("i2s0_plat", "ac101"):
                self.assertFalse(header.enabled(before, symbols[name]))
            expected = {name: dict(props) for name, props in before.items()}
            expected[machine]["status"] = b"disabled\0"
            self.assertEqual(after, expected)
            self.assertEqual(reservations, new_reservations)


if __name__ == "__main__":
    unittest.main()
