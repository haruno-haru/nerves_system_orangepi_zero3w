"""Exercise actual CE address writers from supplied vendor sources, without MMIO."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1007-sunxi-ce-v5-complete-dma-addresses.patch"
CORE = Path("bsp/drivers/ce/sunxi_ce.c")
REG = Path("bsp/drivers/ce/v5/sunxi_ce_reg.c")
HEADER = Path("bsp/drivers/ce/sunxi_ce_cdev.h")


def function(source, name):
    start = source.index("void " + name + "(")
    opening = source.index("{", start)
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to vendor source before patch 1007")
class CeDmaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve()
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-ce-dma-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")
        for name in (CORE, REG, HEADER):
            (cls.work / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cls.source / name, cls.work / name)
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=cls.work,
                       check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=cls.work,
                       check=True, capture_output=True)

    def compile(self, stem, source, flags=()):
        path = self.work / (stem + ".c")
        binary = self.work / stem
        path.write_text(source)
        subprocess.run([self.cc, "-std=c11", "-Wall", "-Werror", *flags,
                        str(path), "-o", str(binary)], check=True, capture_output=True)
        return binary

    def address_program(self, original):
        source = ((self.source if original else self.work) / REG).read_text()
        names = ("ce_task_addr_set", "ss_ctrl_start", "ss_ctrl_hash_start", "ss_hash_rng_ctrl_start")
        mask = re.search(r"^#define CE_ADDR_MASK\s+(\S+)",
                         (self.work / HEADER).read_text(), re.M).group(1)
        return self.compile("original-address" if original else "patched-address",
                            ADDRESS_MOCKS + "\n#define CE_ADDR_MASK " + mask + "\n" +
                            "\n".join(function(source, name) for name in names) + ADDRESS_MAIN)

    def test_descriptor_bytes_cover_40_bits_and_clear_previous_upper_byte(self):
        program = self.address_program(False)
        subprocess.run([str(program), "descriptor"], check=True, capture_output=True)

    def test_all_three_task_start_paths_write_both_registers(self):
        program = self.address_program(False)
        subprocess.run([str(program), "task"], check=True, capture_output=True)

    def test_unpatched_source_fails_both_high_to_low_transition_checks(self):
        program = self.address_program(True)
        for mode in ("descriptor", "task"):
            with self.subTest(mode=mode):
                result = subprocess.run([str(program), mode], capture_output=True)
                self.assertNotEqual(result.returncode, 0)

    def mask_program(self, v5):
        source = (self.work / CORE).read_text()
        start = source.rindex("#ifdef SS_SUPPORT_CE_V5", 0, source.index("DMA_BIT_MASK(40)"))
        end = source.index("\n#endif\n#endif", start) + len("\n#endif")
        block = source[start:end]
        body = (MASK_MOCKS + "\nstatic int configure(void) {\n"
                "struct platform_device *pdev = &device; int err = 0;\n" + block +
                "\nreturn 0;\nerr1: return err;\n}\n" + MASK_MAIN)
        return self.compile("mask-v5" if v5 else "mask-legacy", body,
                            ("-DSS_SUPPORT_CE_V5=1",) if v5 else ())

    def test_v5_uses_exact_40_bit_mask_and_refuses_32_bit_fallback(self):
        subprocess.run([str(self.mask_program(True))], check=True, capture_output=True)

    def test_other_ce_generations_keep_existing_mask_fallback(self):
        subprocess.run([str(self.mask_program(False))], check=True, capture_output=True)


ADDRESS_MOCKS = r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#undef assert
#define assert(condition) do { if (!(condition)) exit(1); } while (0)
typedef uint8_t u8;
typedef uint64_t phys_addr_t;
typedef struct { uint64_t task_phy_addr; } ce_task_desc_t;
typedef ce_task_desc_t ce_new_task_desc_t;
enum { CE_REG_TSK0, CE_REG_TSK1, CE_REG_TLR, SS_METHOD_RAES = 1,
       SS_AES_MODE_XTS = 2, CE_REG_TLR_RAES_TYPE_SHIFT = 15,
       CE_REG_TLR_SYMM_TYPE_SHIFT = 0, CE_REG_TLR_ASYM_TYPE_SHIFT = 5,
       CE_REG_TLR_HASH_RBG_TYPE_SHIFT = 10 };
#define CE_METHOD_IS_AES(type) ((type) == 0)
static uint64_t virtual_physical;
static uint32_t registers[3];
static unsigned address_writes;
static phys_addr_t virt_to_phys(const void *address) {
    (void)address; return virtual_physical;
}
static void ss_writel(unsigned index, uint32_t value) {
    if (index != CE_REG_TLR) address_writes++;
    registers[index] = value;
}
'''

ADDRESS_MAIN = r'''
int main(int argc, char **argv) {
    const uint64_t addresses[] = {
        UINT64_C(0xffffffffff), UINT64_C(0x40000000), 0,
        UINT64_C(0xffffffff), UINT64_C(0x100000000),
        UINT64_C(0x33fffffff), 1
    };
    assert(argc == 2);
    if (!strcmp(argv[1], "descriptor")) {
        unsigned char storage[7];
        memset(storage, 0xa5, sizeof(storage));
        for (unsigned i = 0; i < sizeof(addresses) / sizeof(*addresses); i++) {
            virtual_physical = addresses[i];
            ce_task_addr_set(storage, addresses[i], storage + 1);
            assert(storage[0] == 0xa5 && storage[6] == 0xa5);
            for (unsigned byte = 0; byte < 5; byte++)
                assert(storage[byte + 1] == ((addresses[i] >> (byte * 8)) & 255));
        }
    } else {
        assert(!strcmp(argv[1], "task"));
        for (unsigned path = 0; path < 3; path++) {
            registers[CE_REG_TSK1] = 0xff;
            for (unsigned i = 0; i < sizeof(addresses) / sizeof(*addresses); i++) {
                ce_task_desc_t task = {addresses[i]};
                virtual_physical = addresses[i];
                address_writes = 0;
                if (!path) ss_ctrl_start(&task, 0, 0);
                else if (path == 1) ss_ctrl_hash_start(&task, 0, 0);
                else ss_hash_rng_ctrl_start(&task);
                assert(address_writes == 2);
                assert(registers[CE_REG_TSK0] == (uint32_t)addresses[i]);
                assert(registers[CE_REG_TSK1] == (addresses[i] >> 32));
            }
        }
    }
    return 0;
}
'''

MASK_MOCKS = r'''
#include <assert.h>
#include <stdint.h>
#define DMA_BIT_MASK(n) (UINT64_MAX >> (64 - (n)))
#define EIO 5
#define SS_ERR(...) ((void)0)
struct platform_device { int dev; };
static struct platform_device device;
static uint64_t supported, observed[2];
static unsigned calls;
static int dma_set_mask_and_coherent(int *dev, uint64_t mask) {
    assert(dev == &device.dev && calls < 2);
    observed[calls++] = mask;
    return mask <= supported ? 0 : -EIO;
}
'''

MASK_MAIN = r'''
int main(void) {
    const unsigned widths[] = {64, 40, 32, 16};
    for (unsigned i = 0; i < 4; i++) {
        supported = DMA_BIT_MASK(widths[i]); calls = 0;
        int result = configure();
#ifdef SS_SUPPORT_CE_V5
        assert(calls == 1 && observed[0] == DMA_BIT_MASK(40));
        assert(result == (widths[i] >= 40 ? 0 : -EIO));
#else
        assert(calls == (widths[i] == 64 ? 1u : 2u) && observed[0] == UINT64_MAX);
        if (calls == 2) assert(observed[1] == DMA_BIT_MASK(32));
        assert(result == (widths[i] >= 32 ? 0 : -EIO));
#endif
    }
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
