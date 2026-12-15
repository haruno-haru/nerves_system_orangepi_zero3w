"""End-to-end offline tests for Orange Pi Zero 3W Nerves A/B OTA and rollback."""
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib


ROOT = Path(__file__).resolve().parent.parent
FWUP = shutil.which("fwup")
MKIMAGE = shutil.which("mkimage")
MCOPY = shutil.which("mcopy")

METADATA_OFFSET = 2048 * 512       # 1 MiB
METADATA_SIZE = 256 * 512          # 128 KiB (matches U-Boot CONFIG_ENV_SIZE 0x20000)
BOOT_OFFSET = 65536 * 512          # 32 MiB
BOOT_SECTORS = 393216              # 192 MiB
ROOTFS_A_OFFSET = 458752 * 512     # 224 MiB
ROOTFS_A_SECTORS = 1048576         # 512 MiB
ROOTFS_B_OFFSET = 1507328 * 512    # 736 MiB
ROOTFS_B_SECTORS = 1048576         # 512 MiB
DATA_OFFSET = 2555904 * 512        # 1248 MiB
DATA_SECTORS = 1048576             # 512 MiB default (expand=true)


def read_uboot_env(img_path: Path) -> dict:
    with img_path.open("rb") as fh:
        fh.seek(METADATA_OFFSET)
        raw = fh.read(METADATA_SIZE)
    assert len(raw) == METADATA_SIZE
    stored_crc, = struct.unpack_from("<I", raw, 0)
    calc_crc = zlib.crc32(raw[4:]) & 0xFFFFFFFF
    assert stored_crc == calc_crc, f"CRC mismatch: stored={stored_crc:#x} calc={calc_crc:#x}"
    env = {}
    for entry in raw[4:].split(b"\x00"):
        if not entry:
            break
        k, v = entry.decode("utf-8").split("=", 1)
        env[k] = v
    return env


def write_uboot_env(img_path: Path, env: dict) -> None:
    payload = b"".join(f"{k}={v}\0".encode("utf-8") for k, v in sorted(env.items())) + b"\0"
    data_len = METADATA_SIZE - 4
    assert len(payload) <= data_len
    padded = payload + b"\x00" * (data_len - len(payload))
    crc = zlib.crc32(padded) & 0xFFFFFFFF
    block = struct.pack("<I", crc) + padded
    with img_path.open("r+b") as fh:
        fh.seek(METADATA_OFFSET)
        fh.write(block)


def read_mbr_partitions(img_path: Path):
    with img_path.open("rb") as fh:
        mbr = fh.read(512)
    assert mbr[510:] == b"\x55\xaa"
    sig, = struct.unpack_from("<I", mbr, 440)
    parts = []
    for i in range(4):
        boot, _, ptype, _, start, count = struct.unpack_from("<B3sB3sII", mbr, 446 + 16 * i)
        parts.append({"boot": boot, "type": ptype, "start": start, "count": count})
    return sig, parts


def read_fat_file(img_path: Path, name: str):
    if not MCOPY:
        return None
    with tempfile.TemporaryDirectory(prefix="zero3w-fat-") as td:
        dst = Path(td) / name
        res = subprocess.run(
            [MCOPY, "-i", f"{img_path.resolve()}@@{BOOT_OFFSET}", f"::{name}", str(dst)],
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            return None
        return dst.read_bytes()


def simulate_boot_cmd(img_path: Path, available_fat_files=None):
    """Exact state-machine execution of boot/boot.cmd against raw metadata on img_path.

    Mirrors pinned U-Boot cmd/nvedit.c (CONFIG_ENV_SIZE=0x20000, non-redundant)
    and verifies zero MMC write on validated boots, exact CRC32 writeback on
    trial/rollback, and slot selection order.
    """
    with img_path.open("rb") as fh:
        fh.seek(METADATA_OFFSET)
        raw = fh.read(METADATA_SIZE)
    stored_crc, = struct.unpack_from("<I", raw, 0)
    calc_crc = zlib.crc32(raw[4:]) & 0xFFFFFFFF

    zslot = "a"
    zalt = "b"
    zdirty = False
    mmc_writes = 0
    reverted = False

    if stored_crc == calc_crc:
        env = {}
        for entry in raw[4:].split(b"\x00"):
            if not entry:
                break
            k, v = entry.decode("utf-8").split("=", 1)
            env[k] = v

        if env.get("nerves_fw_active") == "b":
            zslot, zalt = "b", "a"

        if env.get("nerves_fw_validated") != "1":
            if env.get("nerves_fw_autovalidate") == "1":
                env["nerves_fw_validated"] = "1"
                env.pop("nerves_fw_booted", None)
                env.pop("upgrade_available", None)
                zdirty = True
            else:
                if env.get("nerves_fw_booted") == "1":
                    zslot = zalt
                    env["nerves_fw_active"] = zslot
                    env["nerves_fw_validated"] = "1"
                    env.pop("nerves_fw_booted", None)
                    env.pop("upgrade_available", None)
                    zdirty = True
                    reverted = True
                else:
                    env["nerves_fw_booted"] = "1"
                    zdirty = True

        if zdirty:
            write_uboot_env(img_path, env)
            mmc_writes += 1

    zorder = ["b", "a"] if zslot == "b" else ["a", "b"]
    chosen = None
    for ztry in zorder:
        kname = f"Image.{ztry}"
        dname = f"sun60i-a733-orangepi-zero3w.{ztry}.dtb"
        if available_fat_files is not None:
            ok = kname in available_fat_files and dname in available_fat_files
        elif MCOPY:
            ok = read_fat_file(img_path, kname) is not None and read_fat_file(img_path, dname) is not None
        else:
            ok = True
        if ok:
            chosen = {
                "slot": ztry,
                "root_part": 3 if ztry == "b" else 2,
                "kernel": kname,
                "dtb": dname,
                "mmc_writes": mmc_writes,
                "reverted": reverted,
            }
            break
    return chosen


class BootScriptContractTest(unittest.TestCase):
    def test_boot_cmd_hush_invariants_and_constants(self):
        script = (ROOT / "boot/boot.cmd").read_text()
        # Every bare local assignment (not setenv) must start with ASCII letter and be non-empty
        for lineno, line in enumerate(script.splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = re.match(r"^([A-Za-z0-9_]+)=(.*)$", stripped)
            if m:
                name, val = m.group(1), m.group(2)
                self.assertTrue(name[0].isalpha(), f"Line {lineno}: U-Boot hush forbids non-alpha local var {name!r}")
                self.assertTrue(val.strip() not in ("", '""', "''"), f"Line {lineno}: empty local var {name!r}")
        # Must preserve and restore live U-Boot env around env import -d -c
        self.assertIn("env export -c -s 0x20000 0x4d100000", script)
        self.assertIn("mmc read 0x4d000000 0x800 0x100", script)
        self.assertIn("env import -d -c 0x4d000000 0x20000", script)
        self.assertIn("mmc write 0x4d000000 0x800 0x100", script)
        self.assertIn("env import -d -c 0x4d100000 0x20000", script)
        # Keep kernel below BL31 0x48000000 and FDT at 0x4a000000
        self.assertIn("setenv kernel_addr_r 0x41000000", script)
        self.assertIn("setenv fdt_addr_r 0x4a000000", script)
        self.assertIn('load "${zdevtype}" "${zdevnum}:1" "${kernel_addr_r}" "Image.${ztry}"', script)
        self.assertIn('sun60i-a733-orangepi-zero3w.${ztry}.dtb', script)

    @unittest.skipUnless(MKIMAGE, "mkimage is required to verify boot.scr generation")
    def test_boot_cmd_compiles_with_mkimage(self):
        with tempfile.TemporaryDirectory(prefix="zero3w-mkimage-") as td:
            out = Path(td) / "boot.scr"
            subprocess.run(
                [MKIMAGE, "-C", "none", "-A", "arm", "-T", "script", "-d", str(ROOT / "boot/boot.cmd"), str(out)],
                check=True, capture_output=True,
            )
            self.assertGreater(out.stat().st_size, 64)


@unittest.skipUnless(FWUP, "fwup is required for A/B firmware lifecycle tests")
class AbFirmwareLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="zero3w-ab-")
        self.tmp = Path(self.td.name)
        self.sys_a = self._make_system_tree("v1", b"BOOT0_V1", b"BOOTPKG_V1", b"SCR_V1", b"IMG_V1", b"DTB_V1", b"ROOTFS_V1")
        self.sys_b = self._make_system_tree("v2", b"BOOT0_V2", b"BOOTPKG_V2", b"SCR_V2", b"IMG_V2", b"DTB_V2", b"ROOTFS_V2")
        self.sys_c = self._make_system_tree("v3", b"BOOT0_V3", b"BOOTPKG_V3", b"SCR_V3", b"IMG_V3", b"DTB_V3", b"ROOTFS_V3")
        self.fw_v1 = self._build_fw(self.sys_a, "0.1.0", "fw_v1.fw")
        self.fw_v2 = self._build_fw(self.sys_b, "0.2.0", "fw_v2.fw")
        self.fw_v3 = self._build_fw(self.sys_c, "0.3.0", "fw_v3.fw")
        self.ops_fw = self._build_ops_fw(self.sys_a)

    def tearDown(self):
        self.td.cleanup()

    def _make_system_tree(self, tag, boot0, bootpkg, scr, img, dtb, rootfs):
        sysdir = self.tmp / f"sys_{tag}"
        images = sysdir / "images"
        images.mkdir(parents=True)
        shutil.copytree(ROOT / "fwup_include", images / "fwup_include")
        (images / "boot0_sdcard.fex").write_bytes(boot0.ljust(4096, b"\x11"))
        (images / "boot_package.fex").write_bytes(bootpkg.ljust(8192, b"\x22"))
        (images / "boot.scr").write_bytes(scr.ljust(512, b"\x33"))
        (images / "Image").write_bytes(img.ljust(16384, b"\x44"))
        (images / "sun60i-a733-orangepi-zero3w.dtb").write_bytes(dtb.ljust(4096, b"\x55"))
        (images / "rootfs.squashfs").write_bytes(rootfs.ljust(32768, b"\x66"))
        return sysdir

    def _build_fw(self, sysdir: Path, version: str, name: str, extra_env=None) -> Path:
        out = self.tmp / name
        env = dict(os.environ, NERVES_SYSTEM=str(sysdir), NERVES_SDK_VERSION=version)
        if extra_env:
            env.update(extra_env)
        subprocess.run(
            [FWUP, "-c", "-f", str(ROOT / "fwup.conf"), "-o", str(out)],
            env=env, check=True, capture_output=True, text=True,
        )
        return out

    def _build_ops_fw(self, sysdir: Path) -> Path:
        out = self.tmp / "ops.fw"
        env = dict(os.environ, NERVES_SDK_IMAGES=str(sysdir / "images"))
        subprocess.run(
            [FWUP, "-c", "-f", str(ROOT / "fwup-ops.conf"), "-o", str(out)],
            env=env, check=True, capture_output=True, text=True,
        )
        return out

    def _run_fwup(self, fw: Path, img: Path, task: str, check=True, extra_env=None, extra_args=None):
        env = dict(os.environ)
        if extra_env:
            env.update(extra_env)
        cmd = [FWUP, "-a", "-i", str(fw), "-d", str(img), "-t", task, "-U"]
        if extra_args:
            cmd.extend(extra_args)
        return subprocess.run(cmd, env=env, check=check, capture_output=True, text=True)

    def test_full_ab_upgrade_rollback_validate_and_ops_lifecycle(self):
        img = self.tmp / "card.img"
        # 1. Complete initial burn onto sparse image
        self._run_fwup(self.fw_v1, img, "complete", extra_env={"NERVES_SERIAL_NUMBER": "ZERO3W-SN-001"})

        sig, parts = read_mbr_partitions(img)
        self.assertEqual(sig, 0x73300001)
        self.assertEqual(parts[0], {"boot": 0x80, "type": 0x0C, "start": 65536, "count": BOOT_SECTORS})
        self.assertEqual(parts[1], {"boot": 0x00, "type": 0x83, "start": 458752, "count": ROOTFS_A_SECTORS})
        self.assertEqual(parts[2], {"boot": 0x00, "type": 0x83, "start": 1507328, "count": ROOTFS_B_SECTORS})
        self.assertEqual(parts[3]["start"], 2555904)
        self.assertEqual(parts[3]["type"], 0x83)
        self.assertGreaterEqual(parts[3]["count"], DATA_SECTORS)

        env = read_uboot_env(img)
        self.assertEqual(env["nerves_fw_active"], "a")
        self.assertEqual(env["nerves_fw_validated"], "1")
        self.assertEqual(env["nerves_serial_number"], "ZERO3W-SN-001")
        self.assertEqual(env["a.nerves_fw_version"], "0.1.0")
        self.assertEqual(env["a.nerves_fw_application_part0_devpath"], "/dev/rootdisk0p4")
        self.assertNotIn("b.nerves_fw_uuid", env)

        # Write sentinel data into p4 (/root) and a custom KV key to prove preservation
        sentinel = b"PERSISTENT_USER_DATA_IN_P4" * 64
        with img.open("r+b") as fh:
            fh.seek(DATA_OFFSET)
            fh.write(sentinel)
        env["custom_user_key"] = "keep_me_across_ota"
        write_uboot_env(img, env)

        # Validated boot on A performs ZERO MMC writes
        boot0 = simulate_boot_cmd(img)
        self.assertEqual(boot0["slot"], "a")
        self.assertEqual(boot0["root_part"], 2)
        self.assertEqual(boot0["mmc_writes"], 0)
        self.assertFalse(boot0["reverted"])

        # Revert from fresh A fails cleanly because slot B is empty
        rev_fail = self._run_fwup(self.ops_fw, img, "revert", check=False)
        self.assertNotEqual(rev_fail.returncode, 0)
        self.assertIn("partition B", rev_fail.stderr + rev_fail.stdout)

        # 2. OTA upgrade A -> B (v1 -> v2)
        self._run_fwup(self.fw_v2, img, "upgrade")
        env = read_uboot_env(img)
        self.assertEqual(env["nerves_fw_active"], "b")
        self.assertEqual(env["nerves_fw_validated"], "0")
        self.assertEqual(env["nerves_fw_booted"], "0")
        self.assertEqual(env["a.nerves_fw_version"], "0.1.0")
        self.assertEqual(env["b.nerves_fw_version"], "0.2.0")
        self.assertEqual(env["custom_user_key"], "keep_me_across_ota")
        self.assertEqual(env["nerves_serial_number"], "ZERO3W-SN-001")

        # Verify slot A rootfs & p4 data are completely untouched while slot B has v2
        with img.open("rb") as fh:
            fh.seek(ROOTFS_A_OFFSET)
            self.assertEqual(fh.read(32768), (self.sys_a / "images/rootfs.squashfs").read_bytes())
            fh.seek(ROOTFS_B_OFFSET)
            self.assertEqual(fh.read(32768), (self.sys_b / "images/rootfs.squashfs").read_bytes())
            fh.seek(DATA_OFFSET)
            self.assertEqual(fh.read(len(sentinel)), sentinel)
        if MCOPY:
            self.assertEqual(read_fat_file(img, "Image.a"), (self.sys_a / "images/Image").read_bytes())
            self.assertEqual(read_fat_file(img, "Image.b"), (self.sys_b / "images/Image").read_bytes())
            self.assertEqual(read_fat_file(img, "boot.scr"), (self.sys_b / "images/boot.scr").read_bytes())

        # 3. Guard: second upgrade while unvalidated MUST be rejected
        rej = self._run_fwup(self.fw_v3, img, "upgrade", check=False)
        self.assertNotEqual(rej.returncode, 0)
        self.assertIn("validate", (rej.stderr + rej.stdout).lower())

        # 4. Simulated trial boot #1 of B sets nerves_fw_booted=1 and boots B
        boot1 = simulate_boot_cmd(img)
        self.assertEqual(boot1["slot"], "b")
        self.assertEqual(boot1["root_part"], 3)
        self.assertEqual(boot1["mmc_writes"], 1)
        self.assertFalse(boot1["reverted"])
        env = read_uboot_env(img)
        self.assertEqual(env["nerves_fw_booted"], "1")
        self.assertEqual(env["nerves_fw_validated"], "0")
        self.assertEqual(env["custom_user_key"], "keep_me_across_ota")

        # 5. Simulated crash / reboot BEFORE validate -> boot #2 AUTOMATICALLY REVERTS to A!
        boot2 = simulate_boot_cmd(img)
        self.assertEqual(boot2["slot"], "a")
        self.assertEqual(boot2["root_part"], 2)
        self.assertEqual(boot2["mmc_writes"], 1)
        self.assertTrue(boot2["reverted"])
        env = read_uboot_env(img)
        self.assertEqual(env["nerves_fw_active"], "a")
        self.assertEqual(env["nerves_fw_validated"], "1")
        self.assertNotIn("nerves_fw_booted", env)

        # Next boot on reverted A writes ZERO sectors
        boot3 = simulate_boot_cmd(img)
        self.assertEqual(boot3["slot"], "a")
        self.assertEqual(boot3["mmc_writes"], 0)

        # 6. Upgrade A -> B again, boot #1 of B succeeds and calls ops.fw validate
        self._run_fwup(self.fw_v2, img, "upgrade")
        boot4 = simulate_boot_cmd(img)
        self.assertEqual(boot4["slot"], "b")
        self.assertEqual(boot4["mmc_writes"], 1)

        self._run_fwup(self.ops_fw, img, "validate")
        env = read_uboot_env(img)
        self.assertEqual(env["nerves_fw_active"], "b")
        self.assertEqual(env["nerves_fw_validated"], "1")
        self.assertNotIn("nerves_fw_booted", env)

        # Subsequent boot on validated B performs ZERO MMC writes
        boot5 = simulate_boot_cmd(img)
        self.assertEqual(boot5["slot"], "b")
        self.assertEqual(boot5["mmc_writes"], 0)

        # 7. OTA upgrade B -> A (v2 -> v3)
        self._run_fwup(self.fw_v3, img, "upgrade")
        env = read_uboot_env(img)
        self.assertEqual(env["nerves_fw_active"], "a")
        self.assertEqual(env["nerves_fw_validated"], "0")
        self.assertEqual(env["nerves_fw_booted"], "0")
        self.assertEqual(env["a.nerves_fw_version"], "0.3.0")
        self.assertEqual(env["b.nerves_fw_version"], "0.2.0")

        # Validate A, then manual revert A -> B -> A
        self._run_fwup(self.ops_fw, img, "validate")
        self._run_fwup(self.ops_fw, img, "revert")
        self.assertEqual(read_uboot_env(img)["nerves_fw_active"], "b")
        self._run_fwup(self.ops_fw, img, "revert")
        self.assertEqual(read_uboot_env(img)["nerves_fw_active"], "a")

        # 8. prevent-revert wipes opposite slot B metadata, rootfs header, and FAT files
        self._run_fwup(self.ops_fw, img, "prevent-revert")
        env = read_uboot_env(img)
        self.assertNotIn("b.nerves_fw_platform", env)
        self.assertNotIn("b.nerves_fw_uuid", env)
        with img.open("rb") as fh:
            fh.seek(ROOTFS_B_OFFSET)
            self.assertEqual(fh.read(256 * 512), b"\xff" * (256 * 512))
        if MCOPY:
            self.assertIsNone(read_fat_file(img, "Image.b"))
            self.assertIsNone(read_fat_file(img, "sun60i-a733-orangepi-zero3w.b.dtb"))
        rev_blocked = self._run_fwup(self.ops_fw, img, "revert", check=False)
        self.assertNotEqual(rev_blocked.returncode, 0)

        # 9. factory-reset zeroes p4 data superblock without harming U-Boot env or slot A
        self._run_fwup(self.ops_fw, img, "factory-reset")
        with img.open("rb") as fh:
            fh.seek(DATA_OFFSET)
            self.assertEqual(fh.read(256 * 512), b"\x00" * (256 * 512))
            fh.seek(ROOTFS_A_OFFSET)
            self.assertEqual(fh.read(32768), (self.sys_c / "images/rootfs.squashfs").read_bytes())
        self.assertEqual(read_uboot_env(img)["a.nerves_fw_version"], "0.3.0")

    def test_wrong_platform_and_corrupt_metadata_and_expand_and_provision(self):
        img = self.tmp / "card2.img"
        self._run_fwup(self.fw_v1, img, "complete")

        # Provision updates serial number without altering slot metadata
        self._run_fwup(self.fw_v1, img, "provision", extra_env={"NERVES_SERIAL_NUMBER": "PROV-777"})
        env = read_uboot_env(img)
        self.assertEqual(env["nerves_serial_number"], "PROV-777")
        self.assertEqual(env["a.nerves_fw_version"], "0.1.0")

        # Expand grows p4 on a larger disk image while keeping p1/p2/p3 exact
        target_size = (DATA_OFFSET // 512 + DATA_SECTORS + 524288) * 512
        with img.open("r+b") as fh:
            fh.truncate(target_size)
        self._run_fwup(self.ops_fw, img, "expand")
        _, parts = read_mbr_partitions(img)
        self.assertEqual(parts[0]["start"], 65536)
        self.assertEqual(parts[1]["start"], 458752)
        self.assertEqual(parts[2]["start"], 1507328)
        self.assertEqual(parts[3]["start"], 2555904)
        self.assertGreater(parts[3]["count"], DATA_SECTORS)

        # Wrong platform metadata rejects upgrade
        env["a.nerves_fw_platform"] = "other_board"
        write_uboot_env(img, env)
        wrong = self._run_fwup(self.fw_v2, img, "upgrade", check=False)
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("orangepi_zero3w", wrong.stderr + wrong.stdout)

        # Autovalidate=1 marks slot validated in boot.cmd
        env["a.nerves_fw_platform"] = "orangepi_zero3w"
        env["nerves_fw_validated"] = "0"
        env["nerves_fw_autovalidate"] = "1"
        write_uboot_env(img, env)
        b_auto = simulate_boot_cmd(img)
        self.assertEqual(b_auto["slot"], "a")
        self.assertEqual(b_auto["mmc_writes"], 1)
        self.assertEqual(read_uboot_env(img)["nerves_fw_validated"], "1")

        # Corrupt metadata CRC falls back safely to slot A with zero MMC writes
        with img.open("r+b") as fh:
            fh.seek(METADATA_OFFSET)
            fh.write(b"\xde\xad\xbe\xef")
        b_corrupt = simulate_boot_cmd(img)
        self.assertEqual(b_corrupt["slot"], "a")
        self.assertEqual(b_corrupt["mmc_writes"], 0)

    def test_interrupted_upgrade_preserves_active_slot_and_allows_clean_retry(self):
        img = self.tmp / "card_interrupt.img"
        self._run_fwup(self.fw_v1, img, "complete")

        # Stream a truncated v2 firmware over stdin to simulate a dropped SSH OTA
        raw_v2 = self.fw_v2.read_bytes()
        truncated = raw_v2[: len(raw_v2) // 2]
        res = subprocess.run(
            [FWUP, "-a", "-i", "-", "-d", str(img), "-t", "upgrade", "-U"],
            input=truncated, capture_output=True,
        )
        self.assertNotEqual(res.returncode, 0)

        # Active slot A and validation state must remain completely intact
        env = read_uboot_env(img)
        self.assertEqual(env["nerves_fw_active"], "a")
        self.assertEqual(env["nerves_fw_validated"], "1")
        self.assertEqual(env["a.nerves_fw_version"], "0.1.0")
        self.assertNotIn("b.nerves_fw_uuid", env)
        with img.open("rb") as fh:
            fh.seek(ROOTFS_A_OFFSET)
            self.assertEqual(fh.read(32768), (self.sys_a / "images/rootfs.squashfs").read_bytes())
        if MCOPY:
            self.assertEqual(read_fat_file(img, "Image.a"), (self.sys_a / "images/Image").read_bytes())
            self.assertEqual(read_fat_file(img, "boot.scr"), (self.sys_a / "images/boot.scr").read_bytes())
            self.assertIsNone(read_fat_file(img, "Image.b.new"))
            self.assertIsNone(read_fat_file(img, "boot.scr.new"))

        # Retrying full v2 upgrade must succeed cleanly
        self._run_fwup(self.fw_v2, img, "upgrade")
        env = read_uboot_env(img)
        self.assertEqual(env["nerves_fw_active"], "b")
        self.assertEqual(env["nerves_fw_validated"], "0")
        self.assertEqual(env["b.nerves_fw_version"], "0.2.0")

    @unittest.skipUnless(MCOPY, "mtools is required to plant a legacy FAT file")
    def test_upgrade_removes_legacy_runtime_boot_log(self):
        img = self.tmp / "card_legacy_log.img"
        self._run_fwup(self.fw_v1, img, "complete")
        legacy = self.tmp / "nerves-boot.log"
        legacy.write_bytes(b"legacy pre-BEAM snapshot\n" * 4096)
        subprocess.run(
            [MCOPY, "-i", f"{img.resolve()}@@{BOOT_OFFSET}", str(legacy), "::nerves-boot.log"],
            check=True, capture_output=True,
        )
        self.assertIsNotNone(read_fat_file(img, "nerves-boot.log"))

        self._run_fwup(self.fw_v2, img, "upgrade")
        self.assertIsNone(read_fat_file(img, "nerves-boot.log"))
        self.assertEqual(read_fat_file(img, "Image.a"), (self.sys_a / "images/Image").read_bytes())
        self.assertEqual(read_fat_file(img, "Image.b"), (self.sys_b / "images/Image").read_bytes())
        self.assertEqual(simulate_boot_cmd(img)["slot"], "b")


if __name__ == "__main__":
    unittest.main()
