"""Check the PCIe patch against supplied, unpatched vendor kernel inputs."""

import importlib.util
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1005-orangepizero3w-correct-pcie-sideband-gpios.patch"
DTS = Path("arch/arm64/boot/dts/allwinner/sun60i-a733-orangepi-zero3w.dts")
PLAT = Path("bsp/drivers/pci/controller/allwinner/pcie-sunxi-plat.c")
RC = Path("bsp/drivers/pci/controller/allwinner/pcie-sunxi-rc.c")
SPEC = importlib.util.spec_from_file_location("header", ROOT / "scripts/configure-header.py")
header = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(header)


def function(source, name):
    start = source.index("static void " + name + "(")
    opening = source.index("{", start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


@unittest.skipUnless(os.environ.get("ORANGEPI_PCIE_KERNEL_SOURCE"),
                     "Set ORANGEPI_PCIE_KERNEL_SOURCE to vendor sources before patch 1005")
class PcieConfigurationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(os.environ["ORANGEPI_PCIE_KERNEL_SOURCE"]).resolve()
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-pcie-test-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        cls.dtc = shutil.which("dtc")
        if not cls.cc or not cls.dtc:
            raise RuntimeError("Host cc and dtc are required")
        for name in (DTS, PLAT, RC):
            (cls.work / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cls.source / name, cls.work / name)
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=cls.work,
                       check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=cls.work,
                       check=True, capture_output=True)

    def compile_dts(self, source, stem):
        preprocessed = self.work / (stem + ".dts")
        blob = self.work / (stem + ".dtb")
        result = subprocess.run([
            self.cc, "-E", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
            "-I" + str(self.source / DTS.parent),
            "-I" + str(self.source / "scripts/dtc/include-prefixes"),
            "-I" + str(self.source / "bsp/include"), str(source)
        ], check=True, capture_output=True)
        preprocessed.write_bytes(result.stdout)
        subprocess.run([self.dtc, "-@", "-I", "dts", "-O", "dtb", "-o", str(blob),
                        str(preprocessed)], check=True, capture_output=True)
        return header.parse_fdt(blob.read_bytes())

    def test_compiled_tree_changes_only_pcie_sidebands(self):
        before, reservations = self.compile_dts(self.source / DTS, "before")
        after, new_reservations = self.compile_dts(self.work / DTS, "after")
        symbols = header.symbols(after)
        pcie = symbols["pcie_rc"]
        pio = after[symbols["pio"]]["phandle"]
        expected = dict(before[pcie])
        for name, pin, flags in (("power", 23, 0), ("reset", 22, 1), ("wake", 21, 1)):
            expected[name + "-gpios"] = pio + struct.pack(">3I", 3, pin, flags)
        self.assertEqual(after[pcie], expected)
        self.assertEqual(reservations, new_reservations)
        self.assertEqual(set(before), set(after))
        for path in before:
            if path != pcie:
                self.assertEqual(before[path], after[path], path)

    def test_actual_gpio_code_preserves_polarity_and_sequence(self):
        platform = (self.work / PLAT).read_text()
        rc = (self.work / RC).read_text()
        start = platform.index('\tpci->pwr_gpio = devm_gpiod_get(')
        stop = platform.index('\tpci->pcie3v3 = ', start)
        gpio_block = platform[start:stop]
        init = function(rc, "__sunxi_pcie_host_init")
        # WAKE has no further users, including failure, remove or PM paths.
        self.assertEqual(platform.count("pci->wake_gpio"), 2)
        self.assertNotIn("wake_gpio", rc)
        harness = self.work / "gpio-sequence.c"
        harness.write_text(MOCKS + "\nstatic void acquire(struct platform_device *pdev, "
                           "struct sunxi_pcie *pci) {\n" + gpio_block + "}\n" + init + MAIN)
        binary = self.work / "gpio-sequence"
        subprocess.run([self.cc, "-std=c11", "-Wall", "-Werror", str(harness),
                        "-o", str(binary)], check=True, capture_output=True)
        subprocess.run([str(binary)], check=True, capture_output=True)


MOCKS = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
enum { GPIOD_IN, GPIOD_OUT_LOW, GPIOD_OUT_HIGH };
struct gpio_desc { int index, active_low, output, level; };
struct platform_device { int dev; };
struct sunxi_pcie_port { int unused; };
struct sunxi_pcie {
    struct gpio_desc *pwr_gpio, *rst_gpio, *wake_gpio;
    int dev, link_gen;
};
static struct gpio_desc gpios[3];
static struct sunxi_pcie pci_instance;
static unsigned missing, elapsed, power_time, reset_time, releases, assertions;
static bool acquiring, linked;
#define IS_ERR(p) ((uintptr_t)(p) == 1)
#define sunxi_warn(...) ((void)0)
#define sunxi_info(...) ((void)0)
static int gpiod_direction_output(struct gpio_desc *gpio, int logical)
{
    assert(!IS_ERR(gpio) && gpio->index != 2);
    gpio->output = 1;
    gpio->level = !!logical ^ gpio->active_low;
    if (gpio->index == 0 && acquiring) assert(gpio->level == 0);
    return 0;
}
static struct gpio_desc *devm_gpiod_get(int *dev, const char *name, int flag)
{
    int i = !strcmp(name, "power") ? 0 : !strcmp(name, "reset") ? 1 : 2;
    struct gpio_desc *gpio = &gpios[i];
    (void)dev;
    if (missing & (1u << i)) return (void *)(uintptr_t)1;
    if (flag == GPIOD_IN) gpio->output = 0;
    else gpiod_direction_output(gpio, flag == GPIOD_OUT_HIGH);
    return gpio;
}
static void gpiod_set_value(struct gpio_desc *gpio, int value)
{
    assert(gpio->index == 0 && !acquiring);
    if (!(missing & 2) && !linked && !releases) assert(gpios[1].level == 0);
    gpiod_direction_output(gpio, value);
    power_time = elapsed;
}
static void gpiod_set_raw_value(struct gpio_desc *gpio, int value)
{
    assert(!IS_ERR(gpio) && gpio->index == 1 && gpio->output);
    gpio->level = value;
    if (!value) { reset_time = elapsed; assertions++; }
    else {
        assert(elapsed - reset_time >= 100);
        if (!(missing & 1)) assert(elapsed - power_time >= 100);
        releases++;
    }
}
static void msleep(unsigned time) { elapsed += time; }
static struct sunxi_pcie *to_sunxi_pcie_from_pp(struct sunxi_pcie_port *p)
{ (void)p; return &pci_instance; }
static bool sunxi_pcie_host_is_link_up(struct sunxi_pcie_port *p)
{ (void)p; return linked; }
static void sunxi_pcie_plat_ltssm_disable(struct sunxi_pcie *p) { (void)p; }
static void sunxi_pcie_host_setup_rc(struct sunxi_pcie_port *p) { (void)p; }
static void sunxi_pcie_host_read_speed(struct sunxi_pcie *p) { (void)p; }
static void sunxi_pcie_host_establish_link(struct sunxi_pcie *p) { (void)p; }
static void sunxi_pcie_host_speed_change(struct sunxi_pcie *p, int generation)
{ (void)p; (void)generation; }
'''

MAIN = r'''
int main(void)
{
    struct platform_device dev = {0};
    struct sunxi_pcie_port port = {0};
    for (unsigned mask = 0; mask < 8; mask++) {
        for (unsigned already_up = 0; already_up < 2; already_up++) {
            missing = mask; linked = already_up;
            elapsed = power_time = reset_time = releases = assertions = 0;
            memset(&pci_instance, 0, sizeof(pci_instance));
            for (int i = 0; i < 3; i++)
                gpios[i] = (struct gpio_desc){i, i != 0, 0, -1};
            acquiring = true;
            acquire(&dev, &pci_instance);
            acquiring = false;
            if (!(mask & 1)) assert(gpios[0].output && gpios[0].level == 0);
            if (!(mask & 2)) assert(gpios[1].output && gpios[1].level == 0);
            for (int round = 1; round <= 2; round++) {
                __sunxi_pcie_host_init(&port);
                assert(!gpios[2].output);
                if (!(mask & 1)) assert(gpios[0].level == 1);
                if (!(mask & 2)) {
                    assert(gpios[1].level == 1);
                    assert(releases == (unsigned)round && assertions == releases);
                } else assert(releases == 0 && assertions == 0);
            }
        }
    }
    return 0;
}
'''
