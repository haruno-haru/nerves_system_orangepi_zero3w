"""Exercise v5 counter writeback using an independently allocated DMA buffer."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import test_ce_ctr as ctr
import test_ce_padding_dma as padding


ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1011-sunxi-ce-v5-next-iv-dma-address.patch"


def mocks():
    source = padding.mocks()
    source = padding.replace_once(source, "ce_scatter_t ce_sg[8]; u32",
                                  "ce_scatter_t ce_sg[8]; uintptr_t ctr_addr[1]; u32")
    source = padding.replace_once(source, "static int dma_map_calls, dma_fail_at, padding_allocations;", """static int dma_map_calls, dma_fail_at, padding_allocations;
static int counter_mapped, counter_fail, counter_maps, counter_unmaps, counter_size;
static int key_mapped, input_iv_mapped;
static void *counter_dma;
static unsigned char counter_before[32];""")
    source = padding.replace_once(source, '#define ss_cnt_set(...) ((void)0)', """static void ss_cnt_set(void *counter, int size, ce_task_desc_t *task) {
    (void)size; task->ctr_addr[0] = (uintptr_t)counter;
}""")
    source = padding.replace_once(source,
        '        check(locked, "request IV written outside device lock");',
        '        check(locked, "request IV written outside device lock");\n'
        '        check(!counter_mapped, "request IV published before counter DMA ownership returned");\n'
        '        check(!counter_fail, "request IV written after counter mapping failure");')
    source = padding.replace_once(source, "    int side = -1;", """    ss_aes_ctx_t *ctx = &current->tfm->ctx;
    if (pointer == ctx->key) { check(!key_mapped, "key already mapped"); key_mapped = 1; }
    if (pointer == ctx->iv) { check(!input_iv_mapped, "input IV already mapped"); input_iv_mapped = 1; }
    if (pointer == ctx->next_iv) {
        check(dir == DMA_FROM_DEVICE && size == 16, "wrong counter mapping contract");
        ++counter_maps;
        if (counter_fail) return DMA_MAPPING_ERROR;
        check(!counter_mapped, "counter already mapped");
        counter_dma = malloc(size); check(counter_dma != NULL, "counter bounce allocation");
        memcpy(counter_dma, pointer, size); memcpy(counter_before, pointer, size);
        counter_mapped = 1; counter_size = size;
        return (uintptr_t)counter_dma;
    }
    int side = -1;""")
    source = padding.replace_once(source,
        "static void dma_unmap_single(void *dev, uintptr_t address, int size, int dir) {\n    (void)dev;",
        """static void dma_unmap_single(void *dev, uintptr_t address, int size, int dir) {
    (void)dev;
    ss_aes_ctx_t *ctx = &current->tfm->ctx;
    check(address != (uintptr_t)ctx->next_iv, "counter unmap ignored returned handle");
    check(address != DMA_MAPPING_ERROR, "failed counter mapping was unmapped");
    if (address == (uintptr_t)ctx->key) { check(key_mapped, "key already unmapped"); key_mapped = 0; }
    if (address == (uintptr_t)ctx->iv) { check(input_iv_mapped, "input IV already unmapped"); input_iv_mapped = 0; }
    if (counter_dma && address == (uintptr_t)counter_dma) {
        check(counter_mapped && dir == DMA_FROM_DEVICE && size == counter_size,
              "counter unmap changed mapped length or direction");
        check(!input_iv_mapped, "counter copyback preceded input IV ownership return");
        memcpy(ctx->next_iv, counter_dma, size);
        free(counter_dma); counter_dma = NULL; counter_mapped = 0; ++counter_unmaps;
        return;
    }""")
    source = padding.replace_once(source, "    memcpy(ctx->next_iv, next_iv, 16);", """    check(counter_mapped && task->ctr_addr[0] == (uintptr_t)counter_dma,
          "counter descriptor ignored returned DMA handle");
    check(task->ctr_addr[0] != (uintptr_t)ctx->next_iv, "counter DMA mapping unexpectedly has identity");
    memcpy((void *)task->ctr_addr[0], next_iv, 16);
    check(!memcmp(ctx->next_iv, counter_before, 16), "hardware directly changed unmapped CPU counter");""")
    return source


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to vendor source before patch 1011")
class CeNextIvDmaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-ce-next-iv-dma-")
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
        unsafe = padding.replace_once(cls.patched,
            "dma_unmap_single(&ss_dev->pdev->dev, next_iv_dma,\n\t\t\tnext_iv_len, DMA_FROM_DEVICE);",
            "dma_unmap_single(&ss_dev->pdev->dev, next_iv_dma,\n\t\t\tnext_iv_len + 1, DMA_FROM_DEVICE);")
        cls.unsafe_size_program = cls.compile_source("wrong-unmap-size", unsafe)

    @classmethod
    def compile_source(cls, name, source):
        names = ["ss_aes_align_size", "ss_sg_config_len", "ss_sg_config", "ss_map_padding",
                 "ss_aes_map_padding", "ss_aes_unmap_padding", "ss_aes_unpadding",
                 "ss_aes_start", "ss_load_iv", "ss_aes_one_req"]
        functions = "\n\n".join(ctr.function(source, item) for item in names)
        main = padding.replace_once(ctr.MAIN,
            '    check(!padding_ptr[0] && !padding_ptr[1], "request leaked padded buffer");',
            '    check(!padding_ptr[0] && !padding_ptr[1] && !padding_allocations, "request leaked padded buffer");\n'
            '    check(!counter_mapped && !counter_dma && !key_mapped && !input_iv_mapped, "request leaked counter/key/IV mapping");')
        main = padding.replace_once(main, '    } else if (!strcmp(argv[1], "allocation")) {',
                                    COUNTER_FAILURE_MAIN + '\n    } else if (!strcmp(argv[1], "allocation")) {')
        return ctr.CeCtrTest.compile.__func__(cls, name, mocks() +
            "\n#undef memcpy\n#define memcpy traced_memcpy\n" + functions + "\n#undef memcpy\n" + main)

    def run_case(self, mode):
        result = subprocess.run([str(self.program), mode], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bounced_counter_is_unmapped_before_request_writeback_and_continuation(self):
        for mode in ("requests", "writeback", "padding", "extents"):
            with self.subTest(mode=mode):
                self.run_case(mode)

    def test_counter_mapping_failure_unwinds_key_and_input_iv_without_hardware(self):
        self.run_case("counter-map-failure")

    def test_later_padding_failures_also_release_counter_mapping(self):
        self.run_case("counter-downstream-failures")

    def test_existing_zero_length_hardware_error_timeout_and_allocation_cleanup(self):
        for mode in ("zero", "errors", "cbc", "allocation"):
            with self.subTest(mode=mode):
                self.run_case(mode)

    def test_original_source_ignores_returned_counter_dma_handle(self):
        result = subprocess.run([str(self.original_program), "writeback"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("counter descriptor ignored returned DMA handle", result.stderr)

    def test_negative_control_rejects_a_different_counter_unmap_size(self):
        result = subprocess.run([str(self.unsafe_size_program), "writeback"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("counter unmap changed mapped length or direction", result.stderr)


COUNTER_FAILURE_MAIN = r'''
    } else if (!strcmp(argv[1], "counter-map-failure")) {
        counter_fail = 1; writeback_checks = 0;
        check(perform(&req) == -EIO && !started && !iv_writes && counter_maps == 1 && !counter_unmaps,
              "counter mapping failure reached hardware, unmapped failure or changed IV");
        check(!memcmp(iv, expected_iv, 16), "failed counter mapping changed IV bytes");
    } else if (!strcmp(argv[1], "counter-downstream-failures")) {
        req.cryptlen = source.length = destination.length = 17; writeback_checks = 0;
        for (dma_fail_at = 1; dma_fail_at <= 2; ++dma_fail_at) {
            dma_map_calls = 0;
            check(perform(&req) == -EIO && !started && !iv_writes,
                  "downstream mapping failure reached hardware or changed IV");
            check(counter_maps == counter_unmaps, "downstream failure leaked counter mapping");
        }
'''


if __name__ == "__main__":
    unittest.main()
