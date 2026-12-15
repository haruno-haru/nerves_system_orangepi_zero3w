"""Verify patches 1021-1023 disable only the unpopulated UFS, AXP515 and GT9271 nodes."""
import hashlib
import importlib.util
from itertools import combinations
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCHES_DIR = ROOT / "linux/patches"
DTS = Path("arch/arm64/boot/dts/allwinner/sun60i-a733-orangepi-zero3w.dts")
UFS_PATCH = "1021-orangepizero3w-disable-unpopulated-ufs.patch"
PMU1_PATCH = "1022-orangepizero3w-disable-absent-axp515-bmu.patch"
TOUCH_PATCH = "1023-orangepizero3w-disable-orphan-dsi-touchscreen.patch"
PATCH_SPECS = [
    (UFS_PATCH, "ufs", b"okay\0", "vcc-supply = <&reg_dldo6>;"),
    (PMU1_PATCH, "pmu1", b"okay\0", 'compatible = "x-powers,axp515";'),
    (TOUCH_PATCH, "touchscreen", None, 'compatible = "goodix,gt9271";'),
]

SPEC = importlib.util.spec_from_file_location("header", ROOT / "scripts/configure-header.py")
header = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(header)


def compile_dts(source, dts_path, work, stem):
    result = subprocess.run([
        "cc", "-E", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
        "-I" + str(source / DTS.parent),
        "-I" + str(source / "scripts/dtc/include-prefixes"),
        "-I" + str(source / "bsp/include"),
        str(dts_path),
    ], check=True, capture_output=True)
    preprocessed = work / f"{stem}.dts"
    preprocessed.write_bytes(result.stdout)
    blob = work / f"{stem}.dtb"
    subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", str(blob), str(preprocessed)],
                   check=True, capture_output=True)
    return header.parse_fdt(blob.read_bytes())


def phandle_map(nodes):
    return {
        struct.unpack(">I", props["phandle"])[0]: path
        for path, props in nodes.items()
        if "phandle" in props and len(props["phandle"]) == 4
    }


def single_phandle(nodes, path, prop):
    raw = nodes[path][prop]
    if len(raw) != 4:
        raise AssertionError(f"Expected 1-cell phandle for {path}:{prop}, got {len(raw)} bytes")
    return phandle_map(nodes)[struct.unpack(">I", raw)[0]]


class UnpopulatedDevicesStaticTest(unittest.TestCase):
    def test_patches_registered_in_series_and_manifest(self):
        series = (PATCHES_DIR / "series").read_text().splitlines()
        manifest = json.loads((ROOT / "linux/source-manifest.json").read_text())
        for name, _, _, _ in PATCH_SPECS:
            self.assertIn(name, series)
            entries = [p for p in manifest["local_patches"] if p["name"] == name]
            self.assertEqual(len(entries), 1)
            data = (PATCHES_DIR / name).read_bytes()
            self.assertEqual(entries[0]["size"], len(data))
            self.assertEqual(entries[0]["sha256"], hashlib.sha256(data).hexdigest())
        self.assertLess(series.index(UFS_PATCH), series.index(PMU1_PATCH))
        self.assertLess(series.index(PMU1_PATCH), series.index(TOUCH_PATCH))

    def test_each_patch_changes_only_target_node_status(self):
        for name, _, old_status, context_needle in PATCH_SPECS:
            with self.subTest(patch=name):
                text = (PATCHES_DIR / name).read_text()
                body = text[text.index("\ndiff --git ") + 1:]
                files = re.findall(r"^diff --git a/(\S+) b/\S+$", body, re.M)
                self.assertEqual(files, [str(DTS)])
                lines = body.splitlines()
                removed = [l[1:] for l in lines if l.startswith("-") and not l.startswith("--- ")]
                added = [l[1:] for l in lines if l.startswith("+") and not l.startswith("+++ ")]
                for line in removed + added:
                    self.assertRegex(line, r'^\t+status = "(okay|disabled)";$')
                if old_status is not None:
                    self.assertEqual(len(removed), 1)
                    self.assertEqual(len(added), 1)
                    self.assertIn('"okay"', removed[0])
                    self.assertIn('"disabled"', added[0])
                else:
                    self.assertEqual(removed, [])
                    self.assertEqual(len(added), 1)
                    self.assertIn('"disabled"', added[0])
                self.assertIn(context_needle, body)
                if name == PMU1_PATCH:
                    self.assertIn("reg = <0x34>;", body)


@unittest.skipUnless(os.environ.get("ORANGEPI_UNPOPULATED_KERNEL_SOURCE"),
                     "Set ORANGEPI_UNPOPULATED_KERNEL_SOURCE to vendor sources prepared through 1019")
class UnpopulatedDevicesDtbTest(unittest.TestCase):
    def test_stepwise_status_deltas_preconditions_and_header_equivalence(self):
        source = Path(os.environ["ORANGEPI_UNPOPULATED_KERNEL_SOURCE"]).resolve()
        with tempfile.TemporaryDirectory(prefix="zero3w-unpop-test-") as directory:
            work = Path(directory)
            (work / DTS).parent.mkdir(parents=True)
            shutil.copyfile(source / DTS, work / DTS)

            before_nodes, before_res = compile_dts(source, work / DTS, work, "step0")
            syms = header.symbols(before_nodes)

            # Preconditions: fail loudly if upstream assumptions ever change.
            self.assertEqual(single_phandle(before_nodes, syms["ufs"], "vcc-supply"), syms["reg_dldo6"])
            dcdc8 = before_nodes[syms["reg_dcdc8"]]
            self.assertIn("regulator-always-on", dcdc8)
            self.assertIn("regulator-boot-on", dcdc8)

            self.assertTrue(header.enabled(before_nodes, syms["pmu0"]))
            self.assertIn("x-powers,axp8191", header.strings(before_nodes[syms["pmu0"]]["compatible"]))
            self.assertEqual(before_nodes[syms["pmu0"]]["reg"], struct.pack(">I", 0x36))
            self.assertNotIn("det_vbus_supply", before_nodes[syms["usbc0"]])

            fusb = [
                path for path, props in before_nodes.items()
                if "compatible" in props and any("fusb302" in c for c in header.strings(props["compatible"]))
            ]
            self.assertEqual(len(fusb), 1)
            self.assertEqual(single_phandle(before_nodes, fusb[0], "vbus-supply"), syms["reg_usb0_vbus"])

            pmu1_path = syms["pmu1"]
            pmu1_subtree = {p for p in before_nodes if p == pmu1_path or p.startswith(pmu1_path + "/")}
            pmu1_phandles = {
                struct.unpack(">I", before_nodes[p]["phandle"])[0]
                for p in pmu1_subtree if "phandle" in before_nodes[p]
            }
            for path, props in before_nodes.items():
                if path in pmu1_subtree or not header.enabled(before_nodes, path):
                    continue
                for prop, raw in props.items():
                    if prop.endswith("-supply") or prop.endswith("_supply") or prop in ("extcon", "power-supplies"):
                        if len(raw) % 4 == 0:
                            cells = struct.unpack(f">{len(raw) // 4}I", raw)
                            self.assertFalse(
                                any(c in pmu1_phandles for c in cells),
                                f"Enabled node {path}:{prop} references pmu1 subtree",
                            )

            for disp in ("dsi1", "dsi_panel", "backlight0", "pwm1_7"):
                self.assertFalse(header.enabled(before_nodes, syms[disp]), f"{disp} should be disabled")

            # Apply 1021, 1022, 1023 one at a time and check single-property delta each step.
            prev_nodes, prev_res = before_nodes, before_res
            for idx, (patch_name, label, expected_old, _) in enumerate(PATCH_SPECS, start=1):
                patch_path = PATCHES_DIR / patch_name
                subprocess.run(["git", "apply", "--check", str(patch_path)],
                               cwd=work, check=True, capture_output=True)
                subprocess.run(["git", "apply", str(patch_path)],
                               cwd=work, check=True, capture_output=True)
                cur_nodes, cur_res = compile_dts(source, work / DTS, work, f"step{idx}")
                target_path = syms[label]
                self.assertEqual(prev_nodes[target_path].get("status"), expected_old)
                expected = {p: dict(props) for p, props in prev_nodes.items()}
                expected[target_path]["status"] = b"disabled\0"
                self.assertEqual(cur_nodes, expected)
                self.assertEqual(cur_res, prev_res)
                self.assertEqual(cur_nodes["/aliases"], prev_nodes["/aliases"])
                self.assertEqual(cur_nodes["/__symbols__"], prev_nodes["/__symbols__"])
                prev_nodes, prev_res = cur_nodes, cur_res

            after_nodes = prev_nodes

            # Postconditions after all three patches.
            for p in pmu1_subtree:
                self.assertFalse(header.enabled(after_nodes, p), f"{p} should be disabled")
            self.assertFalse(header.enabled(after_nodes, syms["touchscreen"]))
            for keep in ("twi12", "s_twi0", "pmu0"):
                self.assertTrue(header.enabled(after_nodes, syms[keep]), f"{keep} must stay enabled")
            self.assertEqual(header.controller_pins(after_nodes, syms["twi12"]), {"PK24", "PK25"})

            bat_alias = header.strings(after_nodes["/aliases"]["bat_supply"])[0]
            self.assertIn(bat_alias, after_nodes)

            # Header tool equivalence across every single interface and every pair.
            interfaces = json.loads((ROOT / "board/header-overlays/interfaces.json").read_text())["interfaces"]
            names = sorted(interfaces.keys())
            selections = [[n] for n in names] + [list(pair) for pair in combinations(names, 2)]
            for sel in selections:
                def run_changes(tree):
                    try:
                        ch, _ = header.changes_for(tree, sel, interfaces)
                        return ("ok", ch)
                    except ValueError as exc:
                        return ("err", str(exc))
                self.assertEqual(run_changes(before_nodes), run_changes(after_nodes),
                                 f"Header selection {sel} diverged")


if __name__ == "__main__":
    unittest.main()
