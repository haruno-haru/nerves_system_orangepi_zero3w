"""Exercise extracted v5 CTR request and DMA lifecycle code without hardware."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1009-sunxi-ce-v5-ctr-request-state.patch"
CORE = Path("bsp/drivers/ce/sunxi_ce.c")
PROC = Path("bsp/drivers/ce/v5/sunxi_ce_proc.c")


def function(source, name):
    match = re.search(r"(?:static )?(?:int|void) " + name + r"\([^;]*?\)\n\{", source)
    if not match:
        raise ValueError(f"Missing function: {name}")
    depth, end = 1, match.end()
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to vendor source before patch 1009")
class CeCtrTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-ce-ctr-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")
        source = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve()
        cls.original = {}
        for name in (CORE, PROC):
            cls.original[name] = (source / name).read_text()
            (cls.work / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, cls.work / name)
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=cls.work,
                       check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=cls.work,
                       check=True, capture_output=True)
        cls.patched = {name: (cls.work / name).read_text() for name in (CORE, PROC)}
        cls.program = cls.request_program("patched", cls.patched[PROC])
        cls.old_program = cls.request_program("original", cls.original[PROC])
        unsafe = cls.patched[PROC].replace(
            "if (!ret && CE_IS_AES_MODE(req_ctx->type, req_ctx->mode, CTR))",
            "if (CE_IS_AES_MODE(req_ctx->type, req_ctx->mode, CTR))")
        if unsafe == cls.patched[PROC]:
            raise ValueError("Missing successful-writeback guard")
        cls.unsafe_program = cls.request_program("unguarded-writeback", unsafe)

    @classmethod
    def compile(cls, name, source, flags=()):
        path = cls.work / (name + ".c")
        path.write_text(source)
        program = cls.work / name
        result = subprocess.run([cls.cc, "-std=c11", "-Wall", "-Wextra", "-Werror",
                                 "-Wno-unused-function", "-Wno-unused-parameter",
                                 "-Wno-unused-but-set-variable", "-Wno-pointer-sign", *flags,
                                 str(path), "-o", str(program)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)
        return program

    @classmethod
    def request_program(cls, name, source):
        configuration = (("ss_sg_config_len", "ss_sg_config")
                         if "static int ss_sg_config_len(" in source else ("ss_sg_config",))
        names = ("ss_aes_align_size", *configuration, "ss_aes_map_padding", "ss_aes_unmap_padding",
                 "ss_aes_unpadding", "ss_aes_start", "ss_load_iv", "ss_aes_one_req")
        actual = "\n\n".join(function(source, item) for item in names)
        return cls.compile(name, MOCKS + "\n#undef memcpy\n#define memcpy traced_memcpy\n" + actual +
                           "\n#undef memcpy\n" + MAIN)

    def run_case(self, mode):
        subprocess.run([str(self.program), mode], check=True, capture_output=True)

    def test_independent_reused_and_continued_requests_take_caller_iv(self):
        self.run_case("requests")

    def test_next_iv_is_returned_before_unlock(self):
        self.run_case("writeback")

    def test_hardware_error_and_timeout_do_not_write_request_iv(self):
        self.run_case("errors")

    def test_partial_lengths_unmap_before_copy_free_and_preserve_tail_guard(self):
        self.run_case("padding")

    def test_zero_length_is_noop_even_without_scatterlists(self):
        self.run_case("zero")

    def test_single_and_multi_sg_extents_are_limited_to_request_without_truncating_chain(self):
        self.run_case("extents")

    def test_short_scatterlist_and_padding_allocation_fail_before_submission(self):
        self.run_case("allocation")

    def test_in_place_partial_requests_preserve_unrequested_bytes(self):
        self.run_case("inplace")

    def test_cbc_request_iv_behavior_is_not_changed(self):
        self.run_case("cbc")

    def test_original_source_fails_each_regression(self):
        for mode, message in [("requests", "request IV not loaded"),
                              ("writeback", "next IV not returned before unlock"),
                              ("padding", "CPU access before DMA ownership returned"),
                              ("extents", "padding read exceeds requested input"),
                              ("errors", "timeout did not propagate"),
                              ("zero", "zero-length CTR is not a no-op")]:
            with self.subTest(mode=mode):
                result = subprocess.run([str(self.old_program), mode], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)

    def test_negative_control_rejects_writeback_on_failure_even_if_bytes_match(self):
        result = subprocess.run([str(self.unsafe_program), "errors"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("request IV written on failure", result.stderr)

    def registration_program(self, original, v5):
        source = (self.original if original else self.patched)[CORE]
        start = source.index("#define DECLARE_SS_AES_")
        end = source.index("#ifdef SS_XTS_MODE_ENABLE", start)
        macros = source[start:end]
        start = source.index("static struct sunxi_crypto_tmp sunxi_ss_algs[] = {")
        end = source.index("#ifdef SS_XTS_MODE_ENABLE", start)
        entries = source[start:end] + "};\n"
        return self.compile(f"registration-{original}-{v5}", REGISTRATION_MOCKS + macros +
                            entries + REGISTRATION_MAIN, ("-DSS_SUPPORT_CE_V5=1",) if v5 else ())

    def test_v5_ctr_blocksize_one_chunksize_sixteen_other_modes_unchanged(self):
        subprocess.run([str(self.registration_program(False, True))], check=True, capture_output=True)

    def test_other_generations_keep_existing_registration(self):
        subprocess.run([str(self.registration_program(False, False))], check=True, capture_output=True)

    def test_original_v5_registration_fails_stream_cipher_contract(self):
        result = subprocess.run([str(self.registration_program(True, True))], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("v5 CTR must have blocksize 1 and chunksize 16", result.stderr)


MOCKS = r'''
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
typedef uintptr_t phys_addr_t;
enum { SS_METHOD_AES, SS_METHOD_RSA, SS_METHOD_DH, SS_METHOD_ECC,
       SS_METHOD_DES, SS_METHOD_3DES };
enum { SS_AES_MODE_ECB, SS_AES_MODE_CBC, SS_AES_MODE_CTR, SS_AES_MODE_CTS,
       SS_AES_MODE_CFB, SS_AES_MODE_XTS, SS_AES_MODE_GCM };
enum { DMA_TO_DEVICE = 1, DMA_FROM_DEVICE, SRC_FLAG = 1, DST_FLAG = 2,
       AES_BLOCK_SIZE = 16, DES_BLOCK_SIZE = 8, CE_RSA_OP_M_MUL = 1,
       SS_FLAG_NEW_KEY = 1, SS_WAIT_TIME = 10000, CE_REG_TSR, CE_REG_ERR,
       CE_SCATTERS_PER_TASK = 8, GFP_KERNEL = 0 };
#define CE_METHOD_IS_AES(type) ((type) == SS_METHOD_AES)
#define CE_METHOD_IS_HMAC(type) 0
#define CE_IS_AES_MODE(type, mode, wanted) (CE_METHOD_IS_AES(type) && (mode) == SS_AES_MODE_##wanted)
#define DIV_ROUND_UP(n, d) (((n) + (d) - 1) / (d))
#define min(a, b) ((a) < (b) ? (a) : (b))
#define WARN(...) ((void)0)
#define SS_DBG(...) ((void)0)
#define SS_ERR(...) ((void)0)
#define SS_ENTER() ((void)0)
#define SS_CTR_MODE_ENABLE 1
struct scatterlist { int length; unsigned char data[128]; struct scatterlist *next; };
typedef struct { uintptr_t src_addr[1], dst_addr[1]; int src_len, dst_len; } ce_scatter_t;
typedef struct { ce_scatter_t ce_sg[8]; u32 comm_ctl, sym_ctl, asym_ctl, data_len; } ce_task_desc_t;
typedef struct { struct scatterlist *sg, *last_sg; int nents, has_padding, dir; void *padding; } ss_dma_info_t;
typedef struct { int dir, type, mode; ss_dma_info_t dma_src, dma_dst; } ss_aes_req_ctx_t;
typedef struct { struct { u32 flow, flags; } comm; unsigned char key[32], iv[32], next_iv[32];
                 u32 key_size, iv_size, cnt; } ss_aes_ctx_t;
struct crypto_skcipher { ss_aes_ctx_t ctx; };
struct skcipher_request { struct crypto_skcipher *tfm; ss_aes_req_ctx_t ctx;
                          struct scatterlist *src, *dst; unsigned char *iv; unsigned cryptlen; };
struct platform { int dev; };
typedef struct { struct platform *pdev; struct { ce_task_desc_t task; int done; } flows[1]; } sunxi_ce_cdev_t;
static struct platform platform;
static sunxi_ce_cdev_t device = {.pdev = &platform}, *ss_dev = &device;
static struct skcipher_request *current;
static unsigned char expected_iv[16], next_iv[16];
static int locked, started, timeout_fault, hardware_fault, writeback_checks, iv_writes;
static int mapped_src, mapped_dst, mapped_padding[2], padded_len[2];
static int allocation_calls, allocation_failure;
static void *padding_ptr[2];

static void check(int condition, const char *message) {
    if (!condition) { fprintf(stderr, "%s\n", message); exit(1); }
}
static void *traced_memcpy(void *to, const void *from, size_t size) {
    if (current && to == current->iv) {
        check(locked, "request IV written outside device lock");
        check(!timeout_fault && !hardware_fault, "request IV written on failure");
        ++iv_writes;
    }
    return memcpy(to, from, size);
}
static void ss_dev_lock(void) { check(!locked, "recursive lock"); locked = 1; }
static void ss_dev_unlock(void) {
    check(locked, "unlock without lock");
    if (writeback_checks && !timeout_fault && !hardware_fault)
        check(iv_writes == 1 && !memcmp(current->iv, next_iv, 16),
              "next IV not returned before unlock");
    locked = 0;
}
#define crypto_skcipher_reqtfm(req) ((req)->tfm)
#define skcipher_request_ctx(req) (&(req)->ctx)
#define crypto_skcipher_ctx(tfm) (&(tfm)->ctx)
#define crypto_skcipher_ivsize(tfm) 16
#define ss_print_hex(...) ((void)0)
#define virt_to_phys(p) ((uintptr_t)(p))
#define ce_task_addr_get(p) ((p)[0])
#define sg_dma_address(sg) ((uintptr_t)((sg)->data))
#define sg_dma_len(sg) ((sg)->length)
#define sg_next(sg) ((sg)->next)
#define ss_task_desc_init(task, flow) memset((task), 0, sizeof(*(task)))
#define ss_pending_clear(...) ((void)0)
#define ss_irq_enable(...) ((void)0)
#define ss_irq_disable(...) ((void)0)
#define ss_method_set(...) ((void)0)
#define ss_rsa_width_set(...) ((void)0)
#define ss_rsa_op_mode_set(...) ((void)0)
#define ss_ecc_width_set(...) ((void)0)
#define ss_ecc_op_mode_set(...) ((void)0)
#define ss_aes_mode_set(...) ((void)0)
#define ss_key_set(...) ((void)0)
#define ss_iv_set(...) ((void)0)
#define ss_cnt_set(...) ((void)0)
#define ss_cts_last(...) ((void)0)
#define ss_xts_first(...) ((void)0)
#define ss_xts_last(...) ((void)0)
#define ce_print_task_desc(...) ((void)0)
#define init_completion(...) ((void)0)
#define msecs_to_jiffies(ms) (ms)
#define wait_for_completion_timeout(...) (timeout_fault ? 0 : 17)
#define ss_reset() ((void)0)
#define ss_reg_rd(reg) 0
#define ss_flow_err(flow) (hardware_fault)
static void ss_data_len_set(int length, ce_task_desc_t *task) { task->data_len = length; }
static int sg_nents_for_len(struct scatterlist *sg, int len) {
    int count = 0;
    while (sg && len > 0) { len -= sg->length; ++count; sg = sg->next; }
    return len > 0 ? -EINVAL : count;
}
static int ss_sg_cnt(struct scatterlist *sg, int len) {
    int count = sg_nents_for_len(sg, len);
    for (int i = 1; i < count; ++i) sg = sg->next;
    if (sg && count > 0) sg->next = NULL;
    return count;
}
static int ss_sg_len(struct scatterlist *sg, int len) { (void)sg; return len; }
static void ce_task_addr_set(void *virtual_address, uintptr_t physical, uintptr_t *out) {
    *out = physical ? physical : (uintptr_t)virtual_address;
}
static void *kzalloc(int size, int flags) {
    (void)flags;
    if (++allocation_calls == allocation_failure) return NULL;
    return calloc(1, size);
}
static int ss_copy_from_user(void *to, struct scatterlist *from, u32 length) {
    check(length <= (unsigned)from->length, "padding input exceeds scatterlist");
    unsigned remaining = current->cryptlen;
    struct scatterlist *sg = current->src;
    while (sg && sg != from) sg = sg->next;
    sg = sg ? current->src : current->dst;
    while (sg != from) { check(sg && remaining > (unsigned)sg->length, "wrong final source");
        remaining -= sg->length; sg = sg->next; }
    check(length == remaining, "padding read exceeds requested input");
    memcpy(to, from->data, length);
    return 0;
}
static void dma_map_single(void *dev, void *pointer, int size, int dir) {
    (void)dev; (void)dir;
    if (current && pointer) {
        if (pointer == current->ctx.dma_src.padding) padding_ptr[0] = pointer;
        if (pointer == current->ctx.dma_dst.padding) padding_ptr[1] = pointer;
    }
    for (int i = 0; i < 2; ++i) if (pointer && pointer == padding_ptr[i]) {
        check(!mapped_padding[i], "invalid padding map");
        mapped_padding[i] = 1; padded_len[i] = size;
    }
}
static void dma_unmap_single(void *dev, uintptr_t address, int size, int dir) {
    (void)dev; (void)dir;
    for (int i = 0; i < 2; ++i) if (address && address == (uintptr_t)padding_ptr[i]) {
        check(mapped_padding[i] && size == padded_len[i], "invalid padding unmap");
        mapped_padding[i] = 0;
    }
}
static void dma_map_sg(void *dev, struct scatterlist *sg, int count, int dir) {
    (void)dev; (void)sg; (void)count;
    if (dir == DMA_TO_DEVICE) mapped_src = 1; else mapped_dst = 1;
}
static void dma_unmap_sg(void *dev, struct scatterlist *sg, int count, int dir) {
    (void)dev; (void)sg; (void)count;
    if (dir == DMA_TO_DEVICE) { check(mapped_src, "source already unmapped"); mapped_src = 0; }
    else { check(mapped_dst, "destination already unmapped"); mapped_dst = 0; }
}
static int ss_copy_to_user(struct scatterlist *to, void *from, u32 length) {
    check(!mapped_src && !mapped_dst && !mapped_padding[0] && !mapped_padding[1],
          "CPU access before DMA ownership returned");
    unsigned remaining = current->cryptlen;
    struct scatterlist *sg = current->dst;
    while (sg != to) { check(sg && remaining > (unsigned)sg->length, "wrong final destination");
        remaining -= sg->length; sg = sg->next; }
    check(length == remaining, "padded bytes escaped output");
    memcpy(to->data, from, length);
    return 0;
}
static void mock_free(void *pointer) {
    for (int i = 0; i < 2; ++i) if (pointer && pointer == padding_ptr[i]) {
        check(!mapped_padding[i], "padding freed while DMA mapped");
        padding_ptr[i] = NULL;
    }
    free(pointer);
}
#define kfree(pointer) mock_free(pointer)
static void ss_ctrl_start(ce_task_desc_t *task, int type, int mode) {
    (void)type; (void)mode;
    ss_aes_ctx_t *ctx = &current->tfm->ctx;
    check(locked, "hardware started outside lock");
    check(!memcmp(ctx->iv, expected_iv, 16), "request IV not loaded");
    check(task->data_len == DIV_ROUND_UP(current->cryptlen, 16) * 16,
          "partial hardware length not rounded to AES block");
    unsigned src_size = 0, dst_size = 0;
    for (int i = 0; i < 8; ++i) { src_size += task->ce_sg[i].src_len; dst_size += task->ce_sg[i].dst_len; }
    check(src_size == task->data_len && dst_size == task->data_len,
          "descriptor extent differs from request");
    memcpy(next_iv, expected_iv, 16);
    for (unsigned block = 0; block < DIV_ROUND_UP(current->cryptlen, 16); ++block)
        for (int i = 15; i >= 0 && ++next_iv[i] == 0; --i) {}
    memcpy(ctx->next_iv, next_iv, 16);
    for (int i = 0; i < 8 && task->ce_sg[i].dst_len; ++i)
        memset((void *)task->ce_sg[i].dst_addr[0], 0x5a, task->ce_sg[i].dst_len);
    ++started;
}
'''

MAIN = r'''
static int perform(struct skcipher_request *req) {
    current = req; iv_writes = 0;
    memcpy(expected_iv, req->iv, 16);
    int result = ss_aes_one_req(&device, req);
    check(!locked && !mapped_src && !mapped_dst && !mapped_padding[0] && !mapped_padding[1],
          "request leaked DMA ownership or lock");
    check(!padding_ptr[0] && !padding_ptr[1], "request leaked padded buffer");
    return result;
}
int main(int argc, char **argv) {
    check(argc == 2, "expected case name");
    struct crypto_skcipher tfm = {0};
    struct scatterlist source = {.length = 64}, destination = {.length = 64};
    unsigned char iv[16] = {0};
    struct skcipher_request req = {.tfm = &tfm, .ctx = {.type = SS_METHOD_AES, .mode = SS_AES_MODE_CTR},
                                   .src = &source, .dst = &destination, .iv = iv, .cryptlen = 64};
    tfm.ctx.key_size = 16;
    writeback_checks = strcmp(argv[1], "requests") && strcmp(argv[1], "errors") && strcmp(argv[1], "cbc");
    if (!strcmp(argv[1], "requests")) {
        tfm.ctx.cnt = 99; memset(tfm.ctx.iv, 0xa5, 16);
        for (int i = 0; i < 4; ++i) {
            memset(iv, i % 2 ? 0x35 : 0xff, 16); req.ctx.dir = i % 2;
            check(perform(&req) == 0, "independent request failed");
        }
        check(perform(&req) == 0, "continued request failed");
    } else if (!strcmp(argv[1], "writeback")) {
        memset(iv, 0xff, 16);
        check(perform(&req) == 0 && iv[15] == 3, "counter carry writeback failed");
    } else if (!strcmp(argv[1], "errors")) {
        timeout_fault = 1;
        check(perform(&req) == -ETIMEDOUT, "timeout did not propagate");
        check(!iv_writes && !memcmp(iv, expected_iv, 16), "timeout modified request IV");
        timeout_fault = 0; hardware_fault = 1;
        check(perform(&req) == -EINVAL, "hardware error did not propagate");
        check(!iv_writes && !memcmp(iv, expected_iv, 16), "hardware error modified request IV");
    } else if (!strcmp(argv[1], "padding")) {
        const unsigned lengths[] = {1, 15, 17, 31, 33, 63, 65};
        for (unsigned i = 0; i < sizeof(lengths) / sizeof(*lengths); ++i) {
            source.length = destination.length = req.cryptlen = lengths[i];
            memset(destination.data, 0xee, sizeof(destination.data));
            check(perform(&req) == 0, "partial request failed");
            for (unsigned n = 0; n < sizeof(destination.data); ++n)
                check(destination.data[n] == (n < lengths[i] ? 0x5a : 0xee), "tail guard changed");
        }
    } else if (!strcmp(argv[1], "zero")) {
        req.cryptlen = 0; req.src = req.dst = NULL; writeback_checks = 0;
        check(perform(&req) == 0 && !started && !iv_writes && !memcmp(iv, expected_iv, 16),
              "zero-length CTR is not a no-op");
    } else if (!strcmp(argv[1], "extents")) {
        struct scatterlist source_last = {.length = 64}, destination_last = {.length = 64};
        struct scatterlist source_unused = {.length = 16}, destination_unused = {.length = 16};
        const unsigned lengths[] = {1, 15, 16, 17, 31, 32, 33};
        for (int multi = 0; multi < 2; ++multi) {
            source.length = destination.length = multi ? 8 : 64;
            source.next = multi ? &source_last : &source_unused;
            destination.next = multi ? &destination_last : &destination_unused;
            source_last.next = &source_unused; destination_last.next = &destination_unused;
            for (unsigned i = 0; i < sizeof(lengths) / sizeof(*lengths); ++i) {
                req.cryptlen = lengths[i];
                memset(destination.data, 0xee, sizeof(destination.data));
                memset(destination_last.data, 0xee, sizeof(destination_last.data));
                memset(destination_unused.data, 0xee, sizeof(destination_unused.data));
                check(perform(&req) == 0, "bounded scatterlist request failed");
                unsigned first = multi && lengths[i] > 8 ? 8 : lengths[i];
                unsigned second = lengths[i] - first;
                for (unsigned n = 0; n < 128; ++n) {
                    check(destination.data[n] == (n < first ? 0x5a : 0xee), "first SG guard changed");
                    check(destination_last.data[n] == (n < second ? 0x5a : 0xee), "last SG guard changed");
                    check(destination_unused.data[n] == 0xee, "unused SG changed");
                }
                check(source.next == (multi ? &source_last : &source_unused) &&
                      destination.next == (multi ? &destination_last : &destination_unused) &&
                      source_last.next == &source_unused && destination_last.next == &destination_unused,
                      "caller scatterlist chain was truncated");
            }
        }
    } else if (!strcmp(argv[1], "inplace")) {
        req.dst = &source;
        const unsigned lengths[] = {1, 15, 17, 31, 33, 63};
        for (unsigned i = 0; i < sizeof(lengths) / sizeof(*lengths); ++i) {
            req.cryptlen = lengths[i];
            memset(source.data, 0xee, sizeof(source.data));
            check(perform(&req) == 0, "in-place request failed");
            for (unsigned n = 0; n < sizeof(source.data); ++n)
                check(source.data[n] == (n < lengths[i] ? 0x5a : 0xee), "in-place tail guard changed");
        }
    } else if (!strcmp(argv[1], "allocation")) {
        writeback_checks = 0;
        req.cryptlen = 65;
        check(perform(&req) == -EINVAL && !started, "short SG reached hardware");
        req.cryptlen = source.length = destination.length = 17;
        for (allocation_failure = 1; allocation_failure <= 2; ++allocation_failure) {
            allocation_calls = 0;
            check(perform(&req) == -ENOMEM && !started && !iv_writes,
                  "padding allocation failure reached hardware or changed IV");
        }
    } else {
        check(!strcmp(argv[1], "cbc"), "unknown case");
        req.ctx.mode = SS_AES_MODE_CBC; tfm.ctx.cnt = 20; memset(tfm.ctx.iv, 0xff, 16);
        check(perform(&req) == 0 && !iv_writes && !memcmp(iv, expected_iv, 16),
              "CBC behavior changed");
    }
    return 0;
}
'''

REGISTRATION_MOCKS = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { ALG_TYPE_CIPHER, CRYPTO_ALG_ASYNC = 1, AES_BLOCK_SIZE = 16,
       AES_MIN_KEY_SIZE = 16, AES_MAX_KEY_SIZE = 32 };
struct sunxi_crypto_tmp { int type; struct { struct {
    struct { const char *cra_name, *cra_driver_name; int cra_flags, cra_blocksize, cra_alignmask; } base;
    void *setkey, *encrypt, *decrypt; int min_keysize, max_keysize, ivsize, chunksize;
} skcipher; } alg; };
#define ss_aes_setkey 0
#define ss_aes_ecb_encrypt 0
#define ss_aes_ecb_decrypt 0
#define ss_aes_cbc_encrypt 0
#define ss_aes_cbc_decrypt 0
#define ss_aes_ctr_encrypt 0
#define ss_aes_ctr_decrypt 0
#define ss_aes_cts_encrypt 0
#define ss_aes_cts_decrypt 0
static void check(int condition, const char *message) {
    if (!condition) { fprintf(stderr, "%s\n", message); exit(1); }
}
'''

REGISTRATION_MAIN = r'''
int main(void) {
    check(sizeof(sunxi_ss_algs) / sizeof(*sunxi_ss_algs) == 4, "unexpected extracted algorithms");
    check(!strcmp(sunxi_ss_algs[2].alg.skcipher.base.cra_driver_name, "ss-ctr-aes"), "wrong CTR entry");
    for (int i = 0; i < 4; ++i)
        if (i != 2) check(sunxi_ss_algs[i].alg.skcipher.base.cra_blocksize == 16 &&
              sunxi_ss_algs[i].alg.skcipher.chunksize == 0, "non-CTR registration changed");
#ifdef SS_SUPPORT_CE_V5
    check(sunxi_ss_algs[2].alg.skcipher.base.cra_blocksize == 1 &&
          sunxi_ss_algs[2].alg.skcipher.chunksize == 16,
          "v5 CTR must have blocksize 1 and chunksize 16");
#else
    check(sunxi_ss_algs[2].alg.skcipher.base.cra_blocksize == 16 &&
          sunxi_ss_algs[2].alg.skcipher.chunksize == 0, "other backend registration changed");
#endif
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
