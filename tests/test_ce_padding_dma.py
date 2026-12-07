"""Exercise v5 padding with non-identity DMA mappings and injected map failures."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import test_ce_ctr as ctr


ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1010-sunxi-ce-v5-padding-dma-addresses.patch"


def replace_once(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"Expected one mock extension point: {before}")
    return source.replace(before, after, 1)


def mocks():
    source = replace_once(ctr.MOCKS, "typedef uintptr_t phys_addr_t;",
                          "typedef uintptr_t phys_addr_t;\ntypedef uintptr_t dma_addr_t;")
    source = replace_once(source, "CE_SCATTERS_PER_TASK = 8, GFP_KERNEL = 0",
                          "CE_SCATTERS_PER_TASK = 8, GFP_KERNEL = 0, DMA_NONE = 3")
    source = replace_once(source, "struct scatterlist *next;", "struct scatterlist *next; uintptr_t dma_address;")
    source = replace_once(source, "void *padding; } ss_dma_info_t;",
                          "void *padding; struct { void *virt_addr; u32 data_len; } mapping[8]; } ss_dma_info_t;")
    source = replace_once(source, "#define sg_dma_address(sg) ((uintptr_t)((sg)->data))",
                          "#define sg_dma_address(sg) ((sg)->dma_address)")
    source = replace_once(source, "static void *padding_ptr[2];", """static void *padding_ptr[2], *padding_dma[2];
static int dma_map_calls, dma_fail_at, padding_allocations;
#define DMA_MAPPING_ERROR UINTPTR_MAX
#define dma_mapping_error(dev, address) ((address) == DMA_MAPPING_ERROR)
""")
    source = replace_once(source, "return calloc(1, size);", "++padding_allocations; return calloc(1, size);")
    start = source.index("static void dma_map_single(")
    end = source.index("static int ss_copy_to_user(", start)
    source = source[:start] + DMA_MOCKS + source[end:]
    source = replace_once(source, "    free(pointer);", "    if (pointer) --padding_allocations;\n    free(pointer);")
    source = replace_once(source, "    unsigned src_size = 0, dst_size = 0;", """    for (int side = 0; side < 2; ++side) if (mapped_padding[side]) {
        int index = side ? current->ctx.dma_dst.nents - 1 : current->ctx.dma_src.nents - 1;
        uintptr_t programmed = side ? task->ce_sg[index].dst_addr[0] : task->ce_sg[index].src_addr[0];
        check(programmed == (uintptr_t)padding_dma[side], "descriptor ignored returned DMA address");
        check(programmed != (uintptr_t)padding_ptr[side], "test mapping unexpectedly used physical identity");
    }
    unsigned src_size = 0, dst_size = 0;""")
    return source + AEAD_MOCKS


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to vendor source before patch 1010")
class CePaddingDmaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-ce-padding-dma-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        source = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve() / ctr.PROC
        cls.original = source.read_text()
        (cls.work / ctr.PROC).parent.mkdir(parents=True)
        shutil.copyfile(source, cls.work / ctr.PROC)
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=cls.work, check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=cls.work, check=True, capture_output=True)
        cls.patched = (cls.work / ctr.PROC).read_text()
        cls.program = cls.compile_source("patched", cls.patched)
        cls.original_program = cls.compile_source("original", cls.original)
        unsafe = cls.patched.replace(
            "if (flags == SRC_FLAG) {\n\t\tlen = info->mapping[index].data_len;",
            "if (flags == SRC_FLAG) {\n\t\tlen = scatter[index].src_len;").replace(
            "} else {\n\t\tlen = info->mapping[index].data_len;",
            "} else {\n\t\tlen = scatter[index].dst_len;")
        if unsafe == cls.patched:
            raise ValueError("Missing saved mapped-length use")
        cls.unsafe_length_program = cls.compile_source("descriptor-length-unmap", unsafe)

    @classmethod
    def compile_source(cls, name, source):
        names = ["ss_aes_align_size", "ss_aead_sg_config", "ss_sg_config_len", "ss_sg_config"]
        if "static int ss_map_padding(" in source:
            names.append("ss_map_padding")
        names += ["ss_aes_map_padding", "ss_aead_map_padding", "ss_aes_unmap_padding",
                  "ss_aead_unmap_padding", "ss_aes_unpadding", "ss_aead_start",
                  "ss_aes_start", "ss_load_iv", "ss_aes_one_req"]
        functions = "\n\n".join(ctr.function(source, name) for name in names)
        main = replace_once(ctr.MAIN,
                            '    check(!padding_ptr[0] && !padding_ptr[1], "request leaked padded buffer");',
                            '    check(!padding_ptr[0] && !padding_ptr[1] && !padding_allocations, "request leaked padded buffer");')
        main = replace_once(main, '    } else if (!strcmp(argv[1], "allocation")) {',
                            MAP_FAILURE_MAIN + '\n    } else if (!strcmp(argv[1], "allocation")) {')
        return ctr.CeCtrTest.compile.__func__(cls, name, mocks() +
            "\n#undef memcpy\n#define memcpy traced_memcpy\n" + functions + "\n#undef memcpy\n" + main,
            ("-Wno-sign-compare",))

    def run_case(self, mode):
        result = subprocess.run([str(self.program), mode], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_partial_and_oversized_sg_with_padding_and_original_sg_bounce(self):
        for mode in ("padding", "extents"):
            with self.subTest(mode=mode):
                self.run_case(mode)

    def test_cipher_padding_mapping_failures_release_every_resource_without_submission(self):
        self.run_case("map-failures")

    def test_request_iv_error_and_zero_length_regressions_remain_valid(self):
        for mode in ("requests", "writeback", "errors", "zero", "cbc", "allocation"):
            with self.subTest(mode=mode):
                self.run_case(mode)

    def test_aead_padding_mapping_failures_propagate_and_unwind_both_indices(self):
        self.run_case("aead-map-failures")

    def test_original_source_programs_physical_instead_of_returned_dma_address(self):
        result = subprocess.run([str(self.original_program), "padding"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("descriptor ignored returned DMA address", result.stderr)

    def test_negative_control_rejects_changed_aead_descriptor_length_at_unmap(self):
        result = subprocess.run([str(self.unsafe_length_program), "aead-map-failures"],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid padding unmap", result.stderr)


DMA_MOCKS = r'''
static uintptr_t dma_map_single(void *dev, void *pointer, int size, int dir) {
    (void)dev;
    int side = -1;
    if (pointer && pointer == current->ctx.dma_src.padding) side = 0;
    if (pointer && pointer == current->ctx.dma_dst.padding) side = 1;
    if (side < 0) return (uintptr_t)pointer;
    if (++dma_map_calls == dma_fail_at) return DMA_MAPPING_ERROR;
    check(!mapped_padding[side], "padding already mapped");
    padding_ptr[side] = pointer; padded_len[side] = size;
    padding_dma[side] = malloc(size);
    check(padding_dma[side] && padding_dma[side] != pointer, "non-identity mapping allocation");
    memcpy(padding_dma[side], pointer, size);
    mapped_padding[side] = 1;
    (void)dir;
    return (uintptr_t)padding_dma[side];
}
static void dma_unmap_single(void *dev, uintptr_t address, int size, int dir) {
    (void)dev;
    for (int i = 0; i < 2; ++i) {
        check(!padding_ptr[i] || address != (uintptr_t)padding_ptr[i], "unmap ignored returned DMA address");
        if (address && address == (uintptr_t)padding_dma[i]) {
            check(mapped_padding[i] && size == padded_len[i], "invalid padding unmap");
            if (dir == DMA_FROM_DEVICE) memcpy(padding_ptr[i], padding_dma[i], size);
            free(padding_dma[i]); padding_dma[i] = NULL; mapped_padding[i] = 0;
        }
    }
}
static void dma_map_sg(void *dev, struct scatterlist *sg, int count, int dir) {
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
}
'''

AEAD_MOCKS = r'''
enum { SS_DIR_DECRYPT = 1, TAG_START = 0, IV_SIZE_START = 16, AAD_SIZE_START = 20, PT_SIZE_START = 24 };
typedef struct { struct { u32 flow, flags; } comm; unsigned char key[32], iv[32], task_iv[64], task_ctr[16], tag[16];
                 u32 key_size, iv_size, cryptlen, assoclen, tag_len; } ss_aead_ctx_t;
#define ss_aead_mode_set(...) ((void)0)
#define ss_gcm_cnt_set(...) ((void)0)
#define ss_tag_len_set(...) ((void)0)
#define ss_gcm_iv_mode(...) ((void)0)
#define ss_gcm_reserve_set(...) ((void)0)
static void ss_gcm_src_config(ce_scatter_t *scatter, uintptr_t address, int size) {
    scatter->src_addr[0] = address; scatter->src_len = size;
}
'''

MAP_FAILURE_MAIN = r'''
    } else if (!strcmp(argv[1], "map-failures")) {
        req.cryptlen = source.length = destination.length = 17;
        writeback_checks = 0;
        for (dma_fail_at = 1; dma_fail_at <= 2; ++dma_fail_at) {
            dma_map_calls = 0;
            check(perform(&req) == -EIO && !started && !iv_writes,
                  "padding map failure reached hardware or changed IV");
        }
    } else if (!strcmp(argv[1], "aead-map-failures")) {
        req.cryptlen = source.length = destination.length = 17;
        req.ctx.mode = SS_AES_MODE_GCM; req.ctx.dma_src.sg = &source; req.ctx.dma_dst.sg = &destination;
        ss_aead_ctx_t ctx = {.iv_size = 16, .key_size = 16, .tag_len = 16, .cryptlen = 17};
        writeback_checks = 0; current = &req;
        for (int decrypt = 0; decrypt < 2; ++decrypt)
            for (dma_fail_at = 1; dma_fail_at <= 2; ++dma_fail_at) {
                dma_map_calls = 0; locked = 1; req.ctx.dir = decrypt;
                source.dma_address = (uintptr_t)source.data;
                check(ss_aead_start(&ctx, &req.ctx) == -EIO && !started, "AEAD map failure reached hardware");
                locked = 0;
                check(!mapped_src && !mapped_dst && !mapped_padding[0] && !mapped_padding[1] &&
                      !padding_allocations && !padding_ptr[0] && !padding_ptr[1], "AEAD mapping failure leaked resources");
            }
'''


if __name__ == "__main__":
    unittest.main()
