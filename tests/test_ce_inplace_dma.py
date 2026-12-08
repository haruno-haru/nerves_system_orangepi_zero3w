"""Exercise v5 same-SG in-place DMA and safe priority/GCM configuration without a kernel."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import test_ce_ctr as ctr
import test_ce_next_iv_dma as next_iv
import test_ce_padding_dma as padding


ROOT = Path(__file__).resolve().parent.parent
PATCH_1013 = ROOT / "linux/patches/1013-sunxi-ce-v5-fix-hash-dma-and-errors.patch"
PATCH_1014 = ROOT / "linux/patches/1014-sunxi-ce-v5-inplace-dma-and-safe-registration.patch"
CDEV_H = Path("bsp/drivers/ce/sunxi_ce_cdev.h")


def inplace_mocks():
    source = next_iv.mocks()
    source = padding.replace_once(
        source,
        "CE_SCATTERS_PER_TASK = 8, GFP_KERNEL = 0, DMA_NONE = 3",
        "CE_SCATTERS_PER_TASK = 8, GFP_KERNEL = 0, DMA_NONE = 3, DMA_BIDIRECTIONAL = 4",
    )
    source = padding.replace_once(
        source,
        "static int dma_map_calls, dma_fail_at, padding_allocations;",
        "static int dma_map_calls, dma_fail_at, padding_allocations, sg_map_fail_at, sg_map_calls;\n"
        "#define max(a, b) ((a) > (b) ? (a) : (b))",
    )
    source = padding.replace_once(
        source,
        """static void dma_map_sg(void *dev, struct scatterlist *sg, int count, int dir) {
    (void)dev;
    if (dir == DMA_TO_DEVICE) mapped_src = 1; else mapped_dst = 1;
    for (int i = 0; i < count; ++i, sg = sg->next) {
        if (dir == DMA_TO_DEVICE) sg->dma_address = (uintptr_t)sg->data;
        else {
            void *buffer = malloc(sg->length);
            check(buffer != NULL, "original SG bounce allocation");
            memcpy(buffer, sg->data, sg->length); sg->dma_address = (uintptr_t)buffer;
        }
    }
}
static void dma_unmap_sg(void *dev, struct scatterlist *sg, int count, int dir) {
    (void)dev;
    if (dir == DMA_TO_DEVICE) { check(mapped_src, "source already unmapped"); mapped_src = 0; }
    else {
        check(mapped_dst, "destination already unmapped"); mapped_dst = 0;
        for (int i = 0; i < count; ++i, sg = sg->next) {
            memcpy(sg->data, (void *)sg->dma_address, sg->length);
            free((void *)sg->dma_address); sg->dma_address = 0;
        }
    }
}""",
        """static int dma_map_sg(void *dev, struct scatterlist *sg, int count, int dir) {
    (void)dev;
    ++sg_map_calls;
    if (sg_map_fail_at && sg_map_calls == sg_map_fail_at) return 0;
    if (dir == DMA_BIDIRECTIONAL) {
        check(!mapped_src && !mapped_dst, "bidirectional SG already mapped");
        mapped_src = mapped_dst = 1;
        for (int i = 0; i < count; ++i, sg = sg->next) {
            void *buffer = malloc(sg->length);
            check(buffer != NULL, "bidirectional SG bounce allocation");
            memcpy(buffer, sg->data, sg->length);
            sg->dma_address = (uintptr_t)buffer;
        }
        return count;
    }
    if (dir == DMA_TO_DEVICE) {
        check(!mapped_src, "source SG already mapped");
        mapped_src = 1;
    } else {
        check(!mapped_dst, "destination SG already mapped");
        if (mapped_src && sg == current->src)
            check(0, "same-SG in-place request double-mapped src and dst separately");
        mapped_dst = 1;
    }
    for (int i = 0; i < count; ++i, sg = sg->next) {
        if (dir == DMA_TO_DEVICE) sg->dma_address = (uintptr_t)sg->data;
        else {
            void *buffer = malloc(sg->length);
            check(buffer != NULL, "original SG bounce allocation");
            memcpy(buffer, sg->data, sg->length); sg->dma_address = (uintptr_t)buffer;
        }
    }
    return count;
}
static void dma_unmap_sg(void *dev, struct scatterlist *sg, int count, int dir) {
    (void)dev;
    if (dir == DMA_BIDIRECTIONAL) {
        check(mapped_src && mapped_dst, "bidirectional SG not mapped");
        mapped_src = mapped_dst = 0;
        for (int i = 0; i < count; ++i, sg = sg->next) {
            memcpy(sg->data, (void *)sg->dma_address, sg->length);
            free((void *)sg->dma_address); sg->dma_address = 0;
        }
        return;
    }
    if (dir == DMA_TO_DEVICE) { check(mapped_src, "source already unmapped"); mapped_src = 0; }
    else {
        check(mapped_dst, "destination already unmapped"); mapped_dst = 0;
        for (int i = 0; i < count; ++i, sg = sg->next) {
            memcpy(sg->data, (void *)sg->dma_address, sg->length);
            free((void *)sg->dma_address); sg->dma_address = 0;
        }
    }
}""",
    )
    return source


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to 25-patch CE source before patches 1013/1014")
class CeInplaceDmaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-ce-inplace-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")
        src_root = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve()
        for rel in (CDEV_H, Path("bsp/drivers/ce/sunxi_ce_proc_comm.c"), ctr.PROC):
            (cls.work / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_root / rel, cls.work / rel)
        cls.orig_proc = (cls.work / ctr.PROC).read_text()
        for patch in (PATCH_1013, PATCH_1014):
            subprocess.run(["git", "apply", "--check", str(patch)], cwd=cls.work, check=True, capture_output=True)
            subprocess.run(["git", "apply", str(patch)], cwd=cls.work, check=True, capture_output=True)
        cls.patched_proc = (cls.work / ctr.PROC).read_text()
        cls.patched_h = (cls.work / CDEV_H).read_text()
        cls.patched_bin = cls.compile_source("patched", cls.patched_proc)
        cls.orig_bin = cls.compile_source("original", cls.orig_proc)

    @classmethod
    def compile_source(cls, name, source):
        names = ["ss_aes_align_size", "ss_sg_config_len", "ss_sg_config", "ss_map_padding",
                 "ss_aes_map_padding", "ss_aes_unmap_padding", "ss_aes_unpadding",
                 "ss_aes_start", "ss_load_iv", "ss_aes_one_req"]
        functions = "\n\n".join(ctr.function(source, item) for item in names)
        main = padding.replace_once(
            ctr.MAIN,
            '    } else if (!strcmp(argv[1], "allocation")) {',
            INPLACE_MAIN + '\n    } else if (!strcmp(argv[1], "allocation")) {',
        )
        return ctr.CeCtrTest.compile.__func__(
            cls, name,
            inplace_mocks() + "\n#undef memcpy\n#define memcpy traced_memcpy\n" + functions + "\n#undef memcpy\n" + main,
        )

    def test_v5_header_lowers_priority_and_disables_broken_gcm(self):
        before_debug = self.patched_h.split("/* For debug */", 1)[0]
        macro_only = "\n".join(
            line for line in before_debug.splitlines()
            if not line.lstrip().startswith("#include")
        ) + "\n#endif\n"
        (self.work / "cdev_macros.h").write_text(macro_only)
        for arch_macro, expect_v5 in (("CONFIG_ARCH_SUN60IW2", True), ("CONFIG_ARCH_SUN50IW10", False)):
            probe_c = self.work / f"header_check_{arch_macro}.c"
            probe_c.write_text(
                "#define IS_ENABLED(x) x\n"
                "#define BIT(x) (1U << (x))\n"
                "#define LINUX_VERSION_CODE 0x060600\n"
                "#define KERNEL_VERSION(a,b,c) (((a)<<16)|((b)<<8)|(c))\n"
                f"#define {arch_macro} 1\n"
                "#define SHA512_DIGEST_SIZE 64\n"
                "#define SHA512_BLOCK_SIZE 128\n"
                "#define SHA256_DIGEST_SIZE 32\n"
                "#define SHA1_BLOCK_SIZE 64\n"
                "#define SZ_8K 8192\n"
                f'#include "{self.work / "cdev_macros.h"}"\n'
                "int main(void) {\n"
                + (
                    "#ifdef SS_GCM_MODE_ENABLE\n"
                    "  return 1;\n"
                    "#endif\n"
                    "  return (SS_ALG_PRIORITY == 50) ? 0 : 2;\n"
                    if expect_v5 else
                    "#ifndef SS_GCM_MODE_ENABLE\n"
                    "  return 1;\n"
                    "#endif\n"
                    "  return (SS_ALG_PRIORITY == 260) ? 0 : 2;\n"
                )
                + "}\n"
            )
            out = self.work / f"header_check_{arch_macro}"
            comp = subprocess.run([self.cc, "-std=c11", str(probe_c), "-o", str(out)], capture_output=True, text=True)
            self.assertEqual(comp.returncode, 0, comp.stderr)
            res = subprocess.run([str(out)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"{arch_macro} returned {res.returncode}")

    def test_inplace_cbc_and_partial_ctr_use_single_bidirectional_mapping(self):
        for mode in (
            "inplace-cbc", "inplace-ctr-partial", "sg-map-fail",
            "requests", "writeback", "errors", "padding", "zero", "extents", "inplace", "allocation", "cbc",
        ):
            with self.subTest(mode=mode):
                res = subprocess.run([str(self.patched_bin), mode], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_original_source_double_maps_inplace_sg(self):
        res = subprocess.run([str(self.orig_bin), "inplace-cbc"], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("double-mapped", res.stderr)


INPLACE_MAIN = r'''
    } else if (!strcmp(argv[1], "inplace-cbc")) {
        req.ctx.mode = SS_AES_MODE_CBC;
        req.src = &source;
        req.dst = &source;
        req.cryptlen = source.length = 64;
        writeback_checks = 0;
        memset(source.data, 0xee, sizeof(source.data));
        for (int i = 0; i < 64; ++i) source.data[i] = (unsigned char)(i + 1);
        check(perform(&req) == 0, "in-place CBC failed");
        for (int i = 0; i < 64; ++i)
            check(source.data[i] == 0x5a, "in-place CBC output mismatch");
        check(source.data[64] == 0xee, "in-place CBC overwrote past cryptlen");
        check(!mapped_src && !mapped_dst, "in-place CBC leaked SG mapping");
    } else if (!strcmp(argv[1], "inplace-ctr-partial")) {
        req.ctx.mode = SS_AES_MODE_CTR;
        req.src = &source;
        req.dst = &source;
        writeback_checks = 0;
        int lengths[] = {1, 15, 17, 31, 33, 63};
        for (int k = 0; k < 6; ++k) {
            int n = lengths[k];
            memset(source.data, 0xee, sizeof(source.data));
            for (int i = 0; i < n; ++i) source.data[i] = (unsigned char)(0x20 + i);
            req.cryptlen = n;
            source.length = n;
            check(perform(&req) == 0, "in-place partial CTR failed");
            for (int i = 0; i < n; ++i)
                check(source.data[i] == 0x5a, "in-place partial CTR output mismatch");
            check(source.data[n] == 0xee, "in-place partial CTR overwrote past cryptlen");
            check(!mapped_src && !mapped_dst && !padding_allocations, "in-place partial CTR leaked");
        }
    } else if (!strcmp(argv[1], "sg-map-fail")) {
        req.ctx.mode = SS_AES_MODE_CBC;
        req.src = &source;
        req.dst = &source;
        req.cryptlen = source.length = 32;
        writeback_checks = 0;
        sg_map_fail_at = 1;
        sg_map_calls = 0;
        check(perform(&req) == -EIO && !started, "in-place sg map fail did not abort");
        check(!mapped_src && !mapped_dst && !counter_mapped, "in-place sg map fail leaked");
        req.dst = &destination;
        destination.length = 32;
        for (sg_map_fail_at = 1; sg_map_fail_at <= 2; ++sg_map_fail_at) {
            sg_map_calls = 0;
            check(perform(&req) == -EIO && !started, "separate sg map fail did not abort");
            check(!mapped_src && !mapped_dst && !counter_mapped, "separate sg map fail leaked");
        }
'''


if __name__ == "__main__":
    unittest.main()
