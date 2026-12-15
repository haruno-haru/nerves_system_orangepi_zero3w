"""orangepi-init must never write the boot FAT; persisted pre-BEAM logs are opt-in on /root."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
INIT = ROOT / "rootfs_overlay/usr/sbin/orangepi-init"
FRAGMENT = ROOT / "busybox.fragment"
BASE_BUSYBOX = ROOT / "examples/bringup/deps/nerves_system_br/board/nerves-common/busybox.config"
GIT = shutil.which("git")
BUSYBOX = shutil.which("busybox")


def select_shell():
    """Prefer busybox sh when it honors PATH overrides; fall back to /bin/sh."""
    if BUSYBOX:
        with tempfile.TemporaryDirectory(prefix="zero3w-bb-probe-") as td:
            stub = Path(td) / "sync"
            stub.write_text("#!/bin/sh\necho STUB_OK\n")
            stub.chmod(0o755)
            probe = subprocess.run(
                [BUSYBOX, "sh", "-c", "sync"],
                env=dict(os.environ, PATH=f"{td}:{os.environ['PATH']}"),
                capture_output=True, text=True,
            )
            if probe.returncode == 0 and probe.stdout.strip() == "STUB_OK":
                return [BUSYBOX, "sh"]
    sh = shutil.which("sh")
    return [sh] if sh else [None]


SH = select_shell()
DMESG_LIMIT = 262144

RW_EXT4 = "/dev/rootdisk0p4 /root ext4 rw,nodev,relatime 0 0\n"
RO_EXT4 = "/dev/rootdisk0p4 /root ext4 ro,nodev,relatime 0 0\n"
VFAT_ROOT = "/dev/rootdisk0p4 /root vfat rw,relatime 0 0\n"
NO_ROOT = "/dev/root / squashfs ro,relatime 0 0\n"


def code_lines(text):
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


class InitScriptContractTest(unittest.TestCase):
    def setUp(self):
        self.code = code_lines(INIT.read_text())

    def test_never_touches_boot_partition(self):
        for needle in ("rootdisk0p1", "mmcblk", "vfat", "nerves-boot.log", "boot-diagnostics"):
            self.assertNotIn(needle, self.code)
        self.assertIsNone(re.search(r"\bu?mount\b", self.code))

    def test_keeps_wifi_and_usb_setup_without_errexit(self):
        self.assertIn("modprobe aic8800_fdrv ps_on=0 uapsd_queues=0 uapsd_timeout=0", self.code)
        self.assertIn("/usr/sbin/orangepi-usb-debug start", self.code)
        self.assertIsNone(re.search(r"^\s*set\s+-\w*e", self.code, re.M))

    def test_uses_only_enabled_busybox_applets(self):
        fragment = FRAGMENT.read_text().splitlines()
        for option in ("CONFIG_AWK=y", "CONFIG_SYNC=y", "CONFIG_UNAME=y", "CONFIG_LN=y"):
            self.assertIn(option, fragment)
        self.assertIsNone(re.search(r"\b(head|touch|mountpoint|stat|wc|logger|cut)\b", self.code))
        if BASE_BUSYBOX.is_file():
            self.assertIn("CONFIG_FEATURE_FANCY_TAIL=y", BASE_BUSYBOX.read_text().splitlines())

    @unittest.skipUnless(BUSYBOX, "busybox is required for ash syntax verification")
    def test_valid_busybox_ash_syntax(self):
        result = subprocess.run([BUSYBOX, "sh", "-n", str(INIT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(SH[-1], "a POSIX shell is required")
class InitScriptBehaviourTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="zero3w-init-")
        self.tmp = Path(self.td.name)
        for name in ("run", "root", "proc/sys/kernel/random", "bin"):
            (self.tmp / name).mkdir(parents=True)
        (self.tmp / "proc/cmdline").write_text("root=PARTUUID=test-02 ro\n")
        (self.tmp / "proc/meminfo").write_text("MemTotal: 12 kB\n")
        (self.tmp / "proc/uptime").write_text("9.50 30.00\n")
        (self.tmp / "dmesg.txt").write_text(
            "DMESG-FIRST\n" + ("y" * 1023 + "\n") * 1024 + "DMESG-LAST\n")
        self.calls_log = self.tmp / "calls.log"
        self._stub("modprobe", 'echo "modprobe $*" >> "$CALLS"; exit "${MODPROBE_STATUS:-0}"')
        self._stub("orangepi-usb-debug",
                   'echo "usb-debug $*" >> "$CALLS"; echo "Bound NCM + ACM to test-udc"')
        self._stub("dmesg", f'cat "{self.tmp}/dmesg.txt"')
        self._stub("sync", 'echo sync >> "$CALLS"')
        for name in ("mount", "umount"):
            self._stub(name, f'echo "{name} $*" >> "$CALLS"; exit 1')
        text = (INIT.read_text()
                .replace("/usr/sbin/orangepi-usb-debug", f"{self.tmp}/bin/orangepi-usb-debug")
                .replace("/run/", f"{self.tmp}/run/")
                .replace("/root/orangepi-init", f"{self.tmp}/root/orangepi-init")
                .replace("/proc/", f"{self.tmp}/proc/"))
        masked = code_lines(text).replace(str(self.tmp), "SANDBOX")
        self.assertEqual(re.findall(r"(?<!SANDBOX)/(?:run|proc|root|usr/sbin)/", masked), [],
                         "script path escaped the sandbox")
        self.script = self.tmp / "orangepi-init"
        self.script.write_text(text)
        self.persist = self.tmp / "root/orangepi-init"

    def tearDown(self):
        self.td.cleanup()

    def _stub(self, name, body):
        path = self.tmp / "bin" / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def _boot(self, mounts, boot_id="boot-one", marker=True, extra_env=None):
        # /run is a fresh tmpfs on every boot.
        for path in (self.tmp / "run/orangepi-init.log", self.calls_log):
            path.unlink(missing_ok=True)
        (self.tmp / "proc/mounts").write_text(mounts)
        (self.tmp / "proc/sys/kernel/random/boot_id").write_text(boot_id + "\n")
        if marker:
            self.persist.mkdir(exist_ok=True)
            (self.persist / "persist").write_text("")
        env = dict(os.environ, PATH=f"{self.tmp}/bin:{os.environ['PATH']}", CALLS=str(self.calls_log))
        env.update(extra_env or {})
        result = subprocess.run([*SH, str(self.script)], env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls_log.read_text().splitlines() if self.calls_log.exists() else []
        return (self.tmp / "run/orangepi-init.log").read_text(), calls

    def test_default_boot_writes_only_ram_log(self):
        log, calls = self._boot(RW_EXT4, marker=False)
        self.assertIn("Bound NCM + ACM to test-udc", log)
        self.assertIn("orangepi-init: setup done at 9.50s", log)
        self.assertEqual(calls, ["modprobe aic8800_bsp",
                                 "modprobe aic8800_fdrv ps_on=0 uapsd_queues=0 uapsd_timeout=0",
                                 "usb-debug start"])
        self.assertFalse(self.persist.exists())

    def test_module_failure_does_not_skip_usb_gadget(self):
        _, calls = self._boot(RW_EXT4, marker=False, extra_env={"MODPROBE_STATUS": "1"})
        self.assertIn("usb-debug start", calls)

    def test_opt_in_persists_bounded_snapshot_and_rotates(self):
        _, calls = self._boot(RW_EXT4, boot_id="boot-one")
        first = (self.persist / "boot.log").read_text()
        self.assertTrue(first.startswith("boot_id boot-one\n"))
        for needle in ("root=PARTUUID=test-02", "Bound NCM + ACM to test-udc", "DMESG-LAST"):
            self.assertIn(needle, first)
        self.assertNotIn("DMESG-FIRST", first)
        self.assertLess(len(first.encode()), DMESG_LIMIT + 16384)
        self.assertIn("sync", calls)
        self.assertEqual(sorted(p.name for p in self.persist.iterdir()), ["boot.log", "persist"])

        self._boot(RW_EXT4, boot_id="boot-two")
        self.assertTrue((self.persist / "boot.log").read_text().startswith("boot_id boot-two\n"))
        self.assertTrue((self.persist / "boot.log.1").read_text().startswith("boot_id boot-one\n"))
        self.assertEqual(sorted(p.name for p in self.persist.iterdir()),
                         ["boot.log", "boot.log.1", "persist"])

    def test_opt_in_skips_unwritable_or_unexpected_root(self):
        for mounts in (RO_EXT4, VFAT_ROOT, NO_ROOT):
            with self.subTest(mounts=mounts):
                log, calls = self._boot(mounts)
                self.assertIn("boot log not persisted", log)
                self.assertFalse((self.persist / "boot.log").exists())
                self.assertNotIn("sync", calls)


@unittest.skipUnless(GIT, "git is required to list tracked docs")
class BootLogDocsTest(unittest.TestCase):
    def test_tracked_docs_do_not_describe_runtime_fat_log(self):
        result = subprocess.run([GIT, "-C", str(ROOT), "ls-files", "*.md"],
                                capture_output=True, text=True)
        if result.returncode != 0:
            self.skipTest("not a git checkout")
        mentions = {name for name in result.stdout.splitlines()
                    if (ROOT / name).is_file()
                    and "nerves-boot.log" in (ROOT / name).read_text(errors="replace")}
        self.assertLessEqual(mentions, {"boot/README.md"})
        p1 = [line for line in (ROOT / "boot/README.md").read_text().splitlines()
              if line.startswith("- `p1`")]
        self.assertEqual(len(p1), 1)
        self.assertNotIn("nerves-boot.log", p1[0])


if __name__ == "__main__":
    unittest.main()
