"""Check resolved configuration parsing and repeatable image staging on the host."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("staging", ROOT / "scripts/stage-header.py")
staging = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(staging)


class HeaderConfigParsingTest(unittest.TestCase):
    def test_absent_empty_and_explicit_selection(self):
        self.assertEqual(staging.configured_selection(b"BR2_LINUX_KERNEL=y\n"), ("", []))
        self.assertEqual(staging.configured_selection(b'BR2_ORANGEPI_HEADER_INTERFACES=""\n'),
                         ("", []))
        self.assertEqual(staging.configured_selection(
            b'BR2_ORANGEPI_HEADER_INTERFACES="i2c0  uart2"\n'),
            ("i2c0  uart2", ["i2c0", "uart2"]))

    def test_duplicate_malformed_and_shell_text_are_rejected(self):
        for data in [b'BR2_ORANGEPI_HEADER_INTERFACES="uart2"\n' * 2,
                     b'BR2_ORANGEPI_HEADER_INTERFACES=uart2\n',
                     b'BR2_ORANGEPI_HEADER_INTERFACES="$(touch /tmp/marker)"\n',
                     b'BR2_ORANGEPI_HEADER_INTERFACES="`id`"\n',
                     b'BR2_ORANGEPI_HEADER_INTERFACES="uart2\\nuart7"\n']:
            with self.subTest(data=data), self.assertRaises(ValueError):
                staging.configured_selection(data)


@unittest.skipUnless(os.environ.get("ORANGEPI_HEADER_BASE_DTB"),
                     "Set ORANGEPI_HEADER_BASE_DTB to the real board DTB")
class HeaderStagingTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="zero3w-staging-test-")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.images = self.work / "images"
        self.images.mkdir()
        self.host = self.work / "host"
        (self.host / "bin").mkdir(parents=True)
        for tool in ("dtc", "fdtoverlay"):
            executable = shutil.which(tool)
            if executable is None:
                raise RuntimeError(f"Required host tool missing: {tool}")
            (self.host / "bin" / tool).symlink_to(executable)
        self.base_data = Path(os.environ["ORANGEPI_HEADER_BASE_DTB"]).read_bytes()
        (self.images / staging.BASE_NAME).write_bytes(self.base_data)
        (self.images / staging.header.DTB_NAME).write_bytes(self.base_data)
        (self.images / staging.RECEIPT_NAME).write_text('{"previous": true}\n')
        (self.images / "Image").write_bytes(b"unchanged kernel")
        (self.images / "boot.scr").write_bytes(b"unchanged boot script")
        self.config = self.work / ".config"

    def select(self, value):
        self.config.write_text('BR2_LINUX_KERNEL=y\n' + staging.CONFIG_KEY + '=' +
                               json.dumps(value) + '\n')

    def run_stage(self):
        return staging.stage(self.config, self.images, self.host)

    def snapshot(self):
        return {path.name: path.read_bytes() for path in self.images.iterdir()}

    def test_repeated_staging_is_deterministic_and_never_accumulates_selection(self):
        self.select("uart2")
        receipt = self.run_stage()
        first = self.snapshot()
        self.run_stage()
        self.assertEqual(first, self.snapshot())
        self.assertEqual(receipt["buildroot_config_sha256"],
                         hashlib.sha256(self.config.read_bytes()).hexdigest())
        self.assertEqual(receipt["configured_interfaces"], "uart2")
        self.select("i2c0")
        receipt = self.run_stage()
        nodes, _ = staging.header.parse_fdt((self.images / staging.header.DTB_NAME).read_bytes())
        syms = staging.header.symbols(nodes)
        self.assertFalse(staging.header.enabled(nodes, syms["uart2"]))
        self.assertTrue(staging.header.enabled(nodes, syms["twi0"]))
        self.assertEqual(receipt["selected"], ["i2c0"])
        self.assertEqual((self.images / staging.BASE_NAME).read_bytes(), self.base_data)

    def test_empty_and_removed_selection_restore_exact_original(self):
        for removed in (False, True):
            with self.subTest(removed=removed):
                self.select("i2c0 uart2 spi3 pwm0_0")
                self.run_stage()
                if removed:
                    self.config.write_text("BR2_LINUX_KERNEL=y\n")
                else:
                    self.select("")
                receipt = self.run_stage()
                self.assertEqual((self.images / staging.header.DTB_NAME).read_bytes(), self.base_data)
                self.assertEqual(receipt["selected"], [])
                self.assertEqual(receipt["base_sha256"], receipt["dtb_sha256"])

    def test_conflict_leaves_previous_image_files_and_receipt_intact(self):
        self.select("uart2")
        self.run_stage()
        previous = self.snapshot()
        self.select("spi3 i2c2")
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.run_stage()
        self.assertEqual(previous, self.snapshot())

    def test_missing_base_does_not_reuse_already_composed_canonical_dtb(self):
        self.select("uart2")
        self.run_stage()
        (self.images / staging.BASE_NAME).unlink()
        previous = self.snapshot()
        self.select("")
        with self.assertRaisesRegex(ValueError, "Preserved base DTB is missing"):
            self.run_stage()
        self.assertEqual(previous, self.snapshot())

    def test_missing_buildroot_host_tool_does_not_fall_back_to_path(self):
        self.select("uart2")
        (self.host / "bin" / "fdtoverlay").unlink()
        previous = self.snapshot()
        with self.assertRaisesRegex(ValueError, "Required Buildroot host tool"):
            self.run_stage()
        self.assertEqual(previous, self.snapshot())

    def test_receipt_install_failure_rolls_back_dtb(self):
        self.select("uart2")
        self.run_stage()
        previous = self.snapshot()
        self.select("i2c0")
        original_replace = os.replace

        def fail_receipt(source, destination):
            if Path(source).parent.name == "composed" and Path(destination).name == staging.RECEIPT_NAME:
                raise OSError("injected receipt install failure")
            return original_replace(source, destination)

        with mock.patch.object(staging.os, "replace", side_effect=fail_receipt):
            with self.assertRaisesRegex(OSError, "injected"):
                self.run_stage()
        self.assertEqual(previous, self.snapshot())


if __name__ == "__main__":
    unittest.main()
