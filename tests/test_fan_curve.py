"""Verify patches 1026 and 1027 give the Zero 3W pwm-fan a quiet, leak-free active curve."""
import hashlib
import importlib.util
import itertools
import json
import os
from pathlib import Path
import random
import re
import shutil
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCHES_DIR = ROOT / "linux/patches"
DTS = Path("arch/arm64/boot/dts/allwinner/sun60i-a733-orangepi-zero3w.dts")
PATCH_NAME = "1026-orangepizero3w-quiet-active-fan-curve.patch"
PATCH = PATCHES_DIR / PATCH_NAME
GOV_PATCH_NAME = "1027-thermal-step-wise-fix-shared-cdev-release.patch"
GOV_PATCH = PATCHES_DIR / GOV_PATCH_NAME
GOV_FILE = Path("drivers/thermal/gov_step_wise.c")
PRIOR_DTS_PATCHES = (
    "1021-orangepizero3w-disable-unpopulated-ufs.patch",
    "1022-orangepizero3w-disable-absent-axp515-bmu.patch",
    "1023-orangepizero3w-disable-orphan-dsi-touchscreen.patch",
)

THERMAL_TEMP_INVALID = -274000
ZONES = ("cpul", "cpub")

# 1026 as compiled; FanCurveDtbTest checks the DTB against the same values.
CURVE_TRIPS = [
    ("threshold", 70000, 2000, "passive"),
    ("target", 90000, 2000, "passive"),
    ("crit", 110000, 0, "critical"),
    ("fan-trip4", 80000, 3000, "active"),
    ("fan-trip3", 75000, 3000, "active"),
    ("fan-trip2", 70000, 3000, "active"),
    ("fan-trip1", 65000, 3000, "active"),
]
CURVE_FAN_MAPS = [(3, 4, 4), (4, 3, 3), (5, 2, 2), (6, 1, 1)]
COOLEST_FIRST_TRIPS = CURVE_TRIPS[:3] + list(reversed(CURVE_TRIPS[3:]))
COOLEST_FIRST_FAN_MAPS = [(3, 1, 1), (4, 2, 2), (5, 3, 3), (6, 4, 4)]
CURVE_SEQ = [
    60000, 66000, 71000, 76000, 81000,
    76000, 71000, 66000, 60000,
    81000, 60000, 81000, 72000,
]
CURVE_EXPECTED = [0, 1, 2, 3, 4, 3, 2, 1, 0, 4, 0, 4, 2]
LIVE_6_6_CPUB = [0, 1, 2, 3, 4, 3, 2, 1, 0, 4, 2, 4, 2]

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


def u32(raw):
    if len(raw) != 4:
        raise AssertionError(f"Expected 4 bytes, got {len(raw)}")
    return struct.unpack(">I", raw)[0]


def u32_list(raw):
    if len(raw) % 4 != 0:
        raise AssertionError(f"Expected multiple of 4 bytes, got {len(raw)}")
    return list(struct.unpack(f">{len(raw) // 4}I", raw))


def phandle_to_path(nodes):
    return {
        u32(props["phandle"]): path
        for path, props in nodes.items()
        if "phandle" in props and len(props["phandle"]) == 4
    }


def extract_zone_model(nodes, zone_path):
    """Extract ordered trips and cooling-map instances for step_wise simulation."""
    p2p = phandle_to_path(nodes)
    trips_root = zone_path + "/trips"
    trip_paths = [
        p for p in nodes
        if p.startswith(trips_root + "/") and "/" not in p[len(trips_root) + 1:]
    ]
    trips = []
    trip_index = {}
    for idx, tp in enumerate(trip_paths):
        props = nodes[tp]
        for req in ("temperature", "hysteresis", "type"):
            if req not in props:
                raise AssertionError(f"Trip {tp} missing required property {req}")
        trips.append((tp.rsplit("/", 1)[1], u32(props["temperature"]),
                      u32(props["hysteresis"]), header.strings(props["type"])[0]))
        trip_index[tp] = idx

    maps_root = zone_path + "/cooling-maps"
    map_paths = [
        p for p in nodes
        if p.startswith(maps_root + "/") and "/" not in p[len(maps_root) + 1:]
    ]
    maps = []
    for mp in map_paths:
        props = nodes[mp]
        trip_path = p2p[u32(props["trip"])]
        cdev_cells = u32_list(props["cooling-device"])
        if len(cdev_cells) != 3:
            raise AssertionError(f"Expected 3 cells in {mp}:cooling-device, got {len(cdev_cells)}")
        cdev_path = p2p[cdev_cells[0]]
        lower, upper = cdev_cells[1], cdev_cells[2]
        contrib = u32(props["contribution"]) if "contribution" in props else None
        maps.append({
            "name": mp.rsplit("/", 1)[1],
            "trip_idx": trip_index[trip_path],
            "trip_name": trip_path.rsplit("/", 1)[1],
            "cdev_path": cdev_path,
            "lower": lower,
            "upper": upper,
            "contribution": contrib,
        })
    return trips, maps


class SimInstance:
    def __init__(self, trip, lo, hi):
        self.trip = trip
        self.lo = lo
        self.hi = hi
        self.target = None
        self.init = False


class SimFan:
    def __init__(self, initial_state, max_state, instances):
        self.state = initial_state
        self.max_state = max_state
        self.all = instances


def clamp(v, lo, hi):
    return max(lo, min(v, hi))


def step_wise_target(inst, cur, trend, throttle, patched):
    """get_target_state() of Linux 6.6 gov_step_wise.c; patched=True adds patch 1027."""
    if not inst.init:
        return clamp(cur + 1, inst.lo, inst.hi) if throttle else None
    if throttle:
        return clamp(cur + 1, inst.lo, inst.hi) if trend > 0 else inst.target
    if trend >= 0:
        return inst.target
    if patched:
        if inst.target is None or inst.target <= inst.lo:
            return None
        return clamp(inst.target - 1, inst.lo, inst.hi)
    return None if cur <= inst.lo else clamp(cur - 1, inst.lo, inst.hi)


def step_wise_pass(temp, last, trips, insts, fan, patched=False):
    """One update of one zone: trips in DT order, fan re-evaluated after each trip.

    fan.all holds the fan instances of every zone: thermal_cdev_update() applies
    the highest target across all of them.
    """
    trend = (temp > last) - (temp < last)
    for idx, (_name, trip_temp, _hyst, _ttype) in enumerate(trips):
        throttle = temp >= trip_temp
        for inst in (i for i in insts if i.trip == idx):
            inst.target = step_wise_target(inst, fan.state, trend, throttle, patched)
            inst.init = True
        fan.state = max((x.target for x in fan.all if x.target is not None), default=0)


def fan_level(temp):
    """Level the 1026 curve asks for at a steady temperature."""
    return max((hi for idx, _lo, hi in CURVE_FAN_MAPS if temp >= CURVE_TRIPS[idx][1]), default=0)


class SharedFanRig:
    """cpul and cpub bound to one pwm-fan, as after patch 1026."""

    def __init__(self, patched, models=None):
        models = models or {z: (CURVE_TRIPS, CURVE_FAN_MAPS) for z in ZONES}
        self.patched = patched
        self.trips = {z: models[z][0] for z in ZONES}
        self.insts = {z: [SimInstance(idx, lo, hi) for idx, lo, hi in models[z][1]] for z in ZONES}
        self.fan = SimFan(4, 4, self.insts["cpul"] + self.insts["cpub"])
        self.last = {z: THERMAL_TEMP_INVALID for z in ZONES}

    def poll(self, zone, temp):
        """One update of `zone`: a 1000 ms poll, or the update an emul_temp write triggers."""
        step_wise_pass(temp, self.last[zone], self.trips[zone], self.insts[zone],
                       self.fan, self.patched)
        self.last[zone] = temp
        return self.fan.state

    def boot(self):
        self.poll("cpul", 53444)
        self.poll("cpub", 53382)
        return self

    def targets(self, zone):
        return {i.lo: i.target for i in self.insts[zone]}


def run_emulated_curve(rig, hot, cool_temp):
    """step(): emul_temp on `hot`, sleep 2 s (two polls per zone, hot first), read cur_state."""
    cool = ZONES[1 - ZONES.index(hot)]
    got = []
    for step, temp in enumerate(CURVE_SEQ):
        for second in (0, 1):
            rig.poll(hot, temp)
            rig.poll(cool, cool_temp(step, second))
        got.append(rig.fan.state)
    return got


def flat_cool(step, second):
    return 53444


def live_cool(step, second):
    """Cool zone in the failing run: one tick down during the 81 C hold, one during 60 C."""
    if (step, second) < (9, 0):
        return 53444
    return 53134 if (step, second) < (10, 0) else 53000


def forced_cool(step, second):
    """Hardware check H3: the cool zone is emulated 0.3 C lower after every hot write."""
    return 52700 - 300 * step


def build_fan_sim(nodes, zone_path, fan_path, initial_state=4):
    trips, maps = extract_zone_model(nodes, zone_path)
    max_state = len(u32_list(nodes[fan_path]["cooling-levels"])) - 1
    insts = []
    for m in maps:
        if m["cdev_path"] != fan_path:
            continue
        lo = 0 if m["lower"] == 0xFFFFFFFF else m["lower"]
        hi = max_state if m["upper"] == 0xFFFFFFFF else m["upper"]
        insts.append(SimInstance(m["trip_idx"], lo, hi))
    fan = SimFan(initial_state, max_state, insts)
    return trips, insts, fan


def props_equal_modulo_phandles(props_a, props_b, p2p_a, p2p_b):
    keys_a = {k for k in props_a if k != "phandle"}
    keys_b = {k for k in props_b if k != "phandle"}
    if keys_a != keys_b:
        return False
    for k in keys_a:
        va, vb = props_a[k], props_b[k]
        if va == vb:
            continue
        if len(va) != len(vb) or len(va) % 4 != 0:
            return False
        ca, cb = u32_list(va), u32_list(vb)
        for a, b in zip(ca, cb):
            if a == b:
                continue
            if a in p2p_a and b in p2p_b and p2p_a[a] == p2p_b[b]:
                continue
            return False
    return True


class FanCurveStaticTest(unittest.TestCase):
    def test_patch_registered_in_series_and_manifest(self):
        series = (PATCHES_DIR / "series").read_text().splitlines()
        self.assertIn(PATCH_NAME, series)
        manifest = json.loads((ROOT / "linux/source-manifest.json").read_text())
        entries = [p for p in manifest["local_patches"] if p["name"] == PATCH_NAME]
        self.assertEqual(len(entries), 1)
        data = PATCH.read_bytes()
        self.assertEqual(entries[0]["size"], len(data))
        self.assertEqual(entries[0]["sha256"], hashlib.sha256(data).hexdigest())

    def test_patch_structure_and_target(self):
        text = PATCH.read_text()
        body = text[text.index("\ndiff --git ") + 1:]
        files = re.findall(r"^diff --git a/(\S+) b/\S+$", body, re.M)
        self.assertEqual(files, [str(DTS)])
        self.assertIn("-&cpul_threshold {", body)
        self.assertIn("-&cpub_threshold {", body)
        self.assertIn("-\ttemperature = <55000>;", body)
        for zone in ("cpul", "cpub"):
            for lvl in (4, 3, 2, 1):
                self.assertIn(f"+\t\t{zone}_fan{lvl}: fan-trip{lvl} {{", body)
                self.assertIn(f"+\t\t\tcooling-device = <&fan0 {lvl} {lvl}>;", body)


class StepWiseGovernorPatchStaticTest(unittest.TestCase):
    def test_registered_in_series_and_manifest(self):
        series = (PATCHES_DIR / "series").read_text().splitlines()
        self.assertIn(GOV_PATCH_NAME, series)
        self.assertLess(series.index(PATCH_NAME), series.index(GOV_PATCH_NAME))
        manifest = json.loads((ROOT / "linux/source-manifest.json").read_text())
        entries = [p for p in manifest["local_patches"] if p["name"] == GOV_PATCH_NAME]
        self.assertEqual(len(entries), 1)
        data = GOV_PATCH.read_bytes()
        self.assertEqual(entries[0]["size"], len(data))
        self.assertEqual(entries[0]["sha256"], hashlib.sha256(data).hexdigest())

    def test_changes_only_the_not_crossed_branch(self):
        text = GOV_PATCH.read_text()
        body = text[text.index("\ndiff --git ") + 1:]
        self.assertEqual(re.findall(r"^diff --git a/(\S+) b/\S+$", body, re.M), [str(GOV_FILE)])
        removed = [line[1:].strip() for line in body.splitlines()
                   if line.startswith("-") and not line.startswith("---")]
        self.assertEqual(removed, [
            "if (cur_state <= instance->lower)",
            "next_target = clamp((cur_state - 1), instance->lower, instance->upper);",
        ])
        self.assertIn("+\t\t\tif (instance->target == THERMAL_NO_TARGET ||\n", body)


class SharedFanStepWiseTest(unittest.TestCase):
    """cpul and cpub share pwm-fan. Pure model: runs without kernel sources."""

    def test_ftrace_replay(self):
        for patched, cool_targets, want in (
            (False, {4: None, 3: 3, 2: 2, 1: 1}, [4, 4, 3, 3, 3, 3, 3, 3, 3, 2, 2]),
            (True, {4: None, 3: None, 2: None, 1: None}, [4, 4, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
        ):
            with self.subTest(patched=patched):
                rig = SharedFanRig(patched).boot()
                self.assertEqual(rig.fan.state, 0)
                seen = [rig.poll("cpub", 81000)]
                seen.append(rig.poll("cpul", 53134))
                self.assertEqual(rig.targets("cpul"), cool_targets)
                seen.append(rig.poll("cpub", 60000))
                for _ in range(3):
                    seen += [rig.poll("cpul", 53134), rig.poll("cpub", 60000)]
                seen += [rig.poll("cpul", 53000), rig.poll("cpub", 60000)]
                self.assertEqual(seen, want)

    def test_emulated_curve_with_other_zone_ticking(self):
        cases = (
            (False, flat_cool, CURVE_EXPECTED, 0),
            (False, live_cool, LIVE_6_6_CPUB, 1),
            (False, forced_cool, LIVE_6_6_CPUB, 1),
            (True, flat_cool, CURVE_EXPECTED, 0),
            (True, live_cool, CURVE_EXPECTED, 0),
            (True, forced_cool, CURVE_EXPECTED, 0),
        )
        for patched, cool_temp, want, after_reset in cases:
            for hot in ZONES:
                with self.subTest(patched=patched, cool=cool_temp.__name__, hot=hot):
                    rig = SharedFanRig(patched).boot()
                    self.assertEqual(run_emulated_curve(rig, hot, cool_temp), want)
                    self.assertEqual(rig.poll(hot, 53500), after_reset)

    def test_released_zone_behind_hot_zone(self):
        """No phantom here: separates the full fix from a NO_TARGET check alone (H2)."""
        for patched, want in ((False, (4, 3, 2, 2)), (True, (4, 3, 0, 0))):
            with self.subTest(patched=patched):
                rig = SharedFanRig(patched).boot()
                rig.poll("cpul", 76000)
                seen = [rig.poll("cpub", 81000), rig.poll("cpub", 60000), rig.poll("cpul", 60000)]
                for _ in range(3):
                    rig.poll("cpub", 60000)
                    rig.poll("cpul", 60000)
                self.assertEqual((*seen, rig.fan.state), want)

    def test_throttle_check_release(self):
        """emul 91000 on cpub, one cpul tick, then echo 0: the live run stopped at 3."""
        for patched, want in ((False, 3), (True, 0)):
            with self.subTest(patched=patched):
                rig = SharedFanRig(patched).boot()
                rig.poll("cpub", 91000)
                rig.poll("cpul", 53134)
                rig.poll("cpub", 91000)
                self.assertEqual(rig.poll("cpub", 53500), want)

    def test_trip_order_no_longer_matters(self):
        models = {z: (COOLEST_FIRST_TRIPS, COOLEST_FIRST_FAN_MAPS) for z in ZONES}
        for patched, want in ((False, [0, 1, 2, 3, 4, 3, 2, 1, 0, 4, 3, 4, 3]),
                              (True, CURVE_EXPECTED)):
            with self.subTest(patched=patched):
                rig = SharedFanRig(patched, models).boot()
                self.assertEqual(run_emulated_curve(rig, "cpub", flat_cool), want)

    def test_random_two_zone_traces(self):
        """Patched: fan == max(level(cpul), level(cpub)) after every update. 6.6: never below."""
        for patched in (False, True):
            with self.subTest(patched=patched):
                rng = random.Random(20261215)
                rig = SharedFanRig(patched).boot()
                over = 0
                for _ in range(5000):
                    zone = rng.choice(ZONES)
                    if rng.random() < 0.2:
                        temp = rng.randrange(50000, 88001, 100)
                    else:
                        temp = rig.last[zone] + rng.choice((-300, -100, 0, 100, 300))
                        temp = min(88000, max(50000, temp))
                    fan = rig.poll(zone, temp)
                    want = max(fan_level(rig.last["cpul"]), fan_level(rig.last["cpub"]))
                    self.assertGreaterEqual(fan, want)
                    if patched:
                        self.assertEqual(fan, want)
                    over += fan > want
                if not patched:
                    self.assertGreater(over, 0, "6.6 model never over-cooled: trace too weak")

    def test_patch_is_identity_for_single_instance_cdevs(self):
        """cpufreq and idle-injection cdevs have one instance, so cur_state == target (or 0)."""
        for init, lo, hi, trend, throttle in itertools.product(
                (False, True), range(5), range(5), (-1, 0, 1), (False, True)):
            if lo > hi:
                continue
            for target in [None, *range(lo, hi + 1)]:
                inst = SimInstance(0, lo, hi)
                inst.init, inst.target = init, target
                cur = 0 if target is None else target
                self.assertEqual(step_wise_target(inst, cur, trend, throttle, True),
                                 step_wise_target(inst, cur, trend, throttle, False))


GTS_HEAD = r'''
#include <stdbool.h>
#include <stdio.h>

#define THERMAL_NO_TARGET -1UL
#define dev_dbg(...) do { } while (0)
#define clamp(v, lo, hi) ((v) < (lo) ? (lo) : (v) > (hi) ? (hi) : (v))

enum thermal_trend { THERMAL_TREND_STABLE, THERMAL_TREND_RAISING, THERMAL_TREND_DROPPING };
struct thermal_cooling_device;
struct thermal_cooling_device_ops {
	int (*get_cur_state)(struct thermal_cooling_device *, unsigned long *);
};
struct thermal_cooling_device {
	const struct thermal_cooling_device_ops *ops;
	unsigned long state;
	int device;
};
struct thermal_instance {
	struct thermal_cooling_device *cdev;
	unsigned long target, lower, upper;
	bool initialized;
};

static int get_cur(struct thermal_cooling_device *cdev, unsigned long *state)
{
	*state = cdev->state;
	return 0;
}

'''

GTS_MAIN = r'''

int main(void)
{
	static const struct thermal_cooling_device_ops ops = { .get_cur_state = get_cur };
	static const enum thermal_trend trends[] = {
		THERMAL_TREND_DROPPING, THERMAL_TREND_STABLE, THERMAL_TREND_RAISING,
	};
	struct thermal_cooling_device cdev = { .ops = &ops };
	struct thermal_instance inst = { .cdev = &cdev };

	for (int init = 0; init < 2; init++)
	 for (long tgt = -1; tgt <= 4; tgt++)
	  for (unsigned long cur = 0; cur <= 4; cur++)
	   for (unsigned long lo = 0; lo <= 4; lo++)
	    for (unsigned long hi = lo; hi <= 4; hi++)
	     for (int t = 0; t < 3; t++)
	      for (int thr = 0; thr < 2; thr++) {
		unsigned long r;

		inst.initialized = init;
		inst.target = tgt < 0 ? THERMAL_NO_TARGET : (unsigned long)tgt;
		inst.lower = lo;
		inst.upper = hi;
		cdev.state = cur;
		r = get_target_state(&inst, trends[t], thr);
		printf("%d %ld %lu %lu %lu %d %d %ld\n", init, tgt, cur, lo, hi, t - 1, thr,
		       r == THERMAL_NO_TARGET ? -1L : (long)r);
	      }
	return 0;
}
'''


@unittest.skipUnless(os.environ.get("ORANGEPI_THERMAL_KERNEL_SOURCE"),
                     "Set ORANGEPI_THERMAL_KERNEL_SOURCE to vendor sources prepared through 1019")
class StepWiseCHarnessTest(unittest.TestCase):
    """Run the real get_target_state(), before and after 1027, on every small input."""

    def rows(self, work, stem, source):
        match = re.search(r"static unsigned long get_target_state\([^)]*\)\n\{", source)
        self.assertIsNotNone(match, "get_target_state() not found")
        depth, end = 1, match.end()
        while depth:
            depth += (source[end] == "{") - (source[end] == "}")
            end += 1
        c_path, exe = work / f"{stem}.c", work / stem
        c_path.write_text(GTS_HEAD + source[match.start():end] + GTS_MAIN)
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", str(c_path), "-o", str(exe)],
                       check=True, capture_output=True)
        out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
        return [tuple(map(int, line.split())) for line in out.splitlines()]

    def test_model_matches_c_before_and_after_patch(self):
        source = Path(os.environ["ORANGEPI_THERMAL_KERNEL_SOURCE"]).resolve()
        with tempfile.TemporaryDirectory(prefix="zero3w-step-wise-") as directory:
            work = Path(directory)
            (work / GOV_FILE).parent.mkdir(parents=True)
            shutil.copyfile(source / GOV_FILE, work / GOV_FILE)
            original = (work / GOV_FILE).read_text()
            subprocess.run(["git", "apply", "--check", str(GOV_PATCH)],
                           cwd=work, check=True, capture_output=True)
            subprocess.run(["git", "apply", str(GOV_PATCH)], cwd=work, check=True, capture_output=True)
            patched_text = (work / GOV_FILE).read_text()
            for patched, text in ((False, original), (True, patched_text)):
                rows = self.rows(work, f"gts{int(patched)}", text)
                self.assertEqual(len(rows), 2 * 6 * 5 * 15 * 3 * 2)
                for init, tgt, cur, lo, hi, trend, thr, res in rows:
                    inst = SimInstance(0, lo, hi)
                    inst.init, inst.target = bool(init), (None if tgt < 0 else tgt)
                    self.assertEqual(None if res < 0 else res,
                                     step_wise_target(inst, cur, trend, bool(thr), patched),
                                     f"patched={patched} input={(init, tgt, cur, lo, hi, trend, thr)}")


@unittest.skipUnless(os.environ.get("ORANGEPI_THERMAL_KERNEL_SOURCE"),
                     "Set ORANGEPI_THERMAL_KERNEL_SOURCE to vendor sources prepared through 1019")
class FanCurveDtbTest(unittest.TestCase):
    def test_compiled_dtb_curve_isolation_and_step_wise_behaviour(self):
        source = Path(os.environ["ORANGEPI_THERMAL_KERNEL_SOURCE"]).resolve()
        with tempfile.TemporaryDirectory(prefix="zero3w-fan-test-") as directory:
            work = Path(directory)
            (work / DTS).parent.mkdir(parents=True)
            shutil.copyfile(source / DTS, work / DTS)

            for prior in PRIOR_DTS_PATCHES:
                chk = subprocess.run(["git", "apply", "--check", str(PATCHES_DIR / prior)],
                                     cwd=work, capture_output=True)
                if chk.returncode == 0:
                    subprocess.run(["git", "apply", str(PATCHES_DIR / prior)],
                                   cwd=work, check=True, capture_output=True)
                else:
                    rev = subprocess.run(["git", "apply", "--reverse", "--check", str(PATCHES_DIR / prior)],
                                         cwd=work, capture_output=True)
                    self.assertEqual(rev.returncode, 0,
                                     f"Prior patch {prior} neither applies nor is already applied")

            before_nodes, before_res = compile_dts(source, work / DTS, work, "before")
            subprocess.run(["git", "apply", "--check", str(PATCH)],
                           cwd=work, check=True, capture_output=True)
            subprocess.run(["git", "apply", str(PATCH)],
                           cwd=work, check=True, capture_output=True)
            after_nodes, after_res = compile_dts(source, work / DTS, work, "after")

            syms_before = header.symbols(before_nodes)
            syms_after = header.symbols(after_nodes)
            fan_path = syms_after["fan0"]
            levels = u32_list(after_nodes[fan_path]["cooling-levels"])
            max_state = len(levels) - 1
            self.assertEqual(max_state, 4)

            expected_new_syms = {
                f"{z}_fan{lvl}" for z in ("cpul", "cpub") for lvl in (1, 2, 3, 4)
            }
            self.assertEqual(set(syms_after) - set(syms_before), expected_new_syms)
            self.assertEqual(set(syms_before) - set(syms_after), set())

            for zone, cpu_sym in (("cpul_thermal_zone", "cpu0"), ("cpub_thermal_zone", "cpu6")):
                zpath = syms_after[zone]
                trips, maps = extract_zone_model(after_nodes, zpath)
                self.assertEqual(
                    [(t[1], t[2], t[3]) for t in trips],
                    [
                        (70000, 2000, "passive"),
                        (90000, 2000, "passive"),
                        (110000, 0, "critical"),
                        (80000, 3000, "active"),
                        (75000, 3000, "active"),
                        (70000, 3000, "active"),
                        (65000, 3000, "active"),
                    ],
                )
                self.assertEqual([t[0] for t in trips[3:]],
                                 ["fan-trip4", "fan-trip3", "fan-trip2", "fan-trip1"])

                fan_maps = [m for m in maps if m["cdev_path"] == fan_path]
                self.assertEqual(len(fan_maps), 4)
                bound = {}
                for m in fan_maps:
                    tname, ttemp, thyst, ttype = trips[m["trip_idx"]]
                    self.assertEqual(ttype, "active")
                    self.assertEqual(m["lower"], m["upper"])
                    self.assertLessEqual(m["upper"], max_state)
                    bound[tname] = (m["lower"], m["upper"], ttemp, thyst)
                self.assertEqual(
                    {k: v[:2] for k, v in bound.items()},
                    {"fan-trip1": (1, 1), "fan-trip2": (2, 2),
                     "fan-trip3": (3, 3), "fan-trip4": (4, 4)},
                )
                fan_temps = [t[1] for t in trips[3:]]
                self.assertEqual(fan_temps, sorted(fan_temps, reverse=True))
                self.assertLessEqual(max(fan_temps), trips[1][1] - 10000)
                spacings = [a - b for a, b in zip(fan_temps, fan_temps[1:])]
                for t in trips[3:]:
                    self.assertLess(t[2], min(spacings))

                before_trips, before_maps = extract_zone_model(before_nodes, syms_before[zone])
                cpu_maps_before = [m for m in before_maps if m["name"] == "map0"]
                cpu_maps_after = [m for m in maps if m["name"] == "map0"]
                self.assertEqual(len(cpu_maps_after), 1)
                self.assertEqual(cpu_maps_after[0]["cdev_path"], syms_after[cpu_sym])
                self.assertEqual(cpu_maps_after[0]["lower"], 0xFFFFFFFF)
                self.assertEqual(cpu_maps_after[0]["upper"], 0xFFFFFFFF)
                self.assertEqual(cpu_maps_after[0]["contribution"], 1024)
                self.assertEqual(cpu_maps_after[0]["trip_idx"], cpu_maps_before[0]["trip_idx"])

            self.assertEqual(after_res, before_res)
            p2p_before = phandle_to_path(before_nodes)
            p2p_after = phandle_to_path(after_nodes)
            zone_prefixes = (
                syms_after["cpul_thermal_zone"] + "/",
                syms_after["cpub_thermal_zone"] + "/",
            )
            outside_before = {
                p for p in before_nodes
                if p != "/__symbols__" and not p.startswith(zone_prefixes)
            }
            outside_after = {
                p for p in after_nodes
                if p != "/__symbols__" and not p.startswith(zone_prefixes)
            }
            self.assertEqual(outside_after, outside_before)
            for path in outside_after:
                self.assertTrue(
                    props_equal_modulo_phandles(before_nodes[path], after_nodes[path],
                                                p2p_before, p2p_after),
                    f"Node {path} changed unexpectedly",
                )

            idle_walk = [55500, 56000, 56500, 55800, 56800, 56200, 57000, 56400]
            for zone in ("cpul_thermal_zone", "cpub_thermal_zone"):
                b_trips, b_insts, b_fan = build_fan_sim(
                    before_nodes, syms_before[zone], syms_before["fan0"], initial_state=4)
                last = 55000
                for t in idle_walk:
                    step_wise_pass(t, last, b_trips, b_insts, b_fan)
                    last = t
                self.assertEqual(b_fan.state, 4, "Before tree did not reproduce fan stuck at 4")

                a_trips, a_insts, a_fan = build_fan_sim(
                    after_nodes, syms_after[zone], syms_after["fan0"], initial_state=4)
                last = 55000
                for t in idle_walk:
                    step_wise_pass(t, last, a_trips, a_insts, a_fan)
                    last = t
                self.assertEqual(a_fan.state, 0, "After tree did not stay at 0 during idle walk")

                got = []
                last = 56000
                for t in CURVE_SEQ:
                    step_wise_pass(t, last, a_trips, a_insts, a_fan)
                    got.append(a_fan.state)
                    last = t
                self.assertEqual(got, CURVE_EXPECTED, f"{zone} curve mismatch: {got} != {CURVE_EXPECTED}")

            # Tie the compiled DTB directly into the two-zone shared-fan model.
            models = {}
            for z in ZONES:
                z_trips, z_maps = extract_zone_model(after_nodes, syms_after[f"{z}_thermal_zone"])
                models[z] = (z_trips, [(m["trip_idx"], m["lower"], m["upper"])
                                       for m in z_maps if m["cdev_path"] == fan_path])
            for patched, want in ((False, LIVE_6_6_CPUB), (True, CURVE_EXPECTED)):
                rig = SharedFanRig(patched, models).boot()
                self.assertEqual(run_emulated_curve(rig, "cpub", forced_cool), want)


if __name__ == "__main__":
    unittest.main()
