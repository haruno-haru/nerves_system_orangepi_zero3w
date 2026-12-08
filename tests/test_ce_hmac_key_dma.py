"""Exercise v5 HMAC key DMA flush size and setkey zero-padding without a kernel."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH_1016 = ROOT / "linux/patches/1016-sunxi-ce-v5-fix-hmac-key-dma-and-padding.patch"
CORE = Path("bsp/drivers/ce/sunxi_ce.c")
PROC = Path("bsp/drivers/ce/v5/sunxi_ce_proc.c")


def extract_fn(source, name):
    match = re.search(r"(?:static )?(?:u32|int|void) " + name + r"\([^;]*?\)\n\{", source)
    if not match:
        raise ValueError(f"Missing function: {name}")
    depth, end = 1, match.end()
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to 29-patch CE source before patch 1016")
class CeHmacKeyDmaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="zero3w-ce-hmac-key-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.work = Path(cls.tmp.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")
        src = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve()
        for rel in (CORE, PROC):
            (cls.work / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / rel, cls.work / rel)
        cls.orig_core = (cls.work / CORE).read_text()
        cls.orig_proc = (cls.work / PROC).read_text()
        subprocess.run(["git", "apply", "--check", str(PATCH_1016)], cwd=cls.work, check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH_1016)], cwd=cls.work, check=True, capture_output=True)
        cls.patched_core = (cls.work / CORE).read_text()
        cls.patched_proc = (cls.work / PROC).read_text()
        cls.patched_bin = cls.build("patched", cls.patched_core, cls.patched_proc)
        cls.orig_bin = cls.build("original", cls.orig_core, cls.orig_proc)

    @classmethod
    def build(cls, name, core_src, proc_src):
        body = (
            MOCKS
            + "\n"
            + extract_fn(core_src, "sunxi_ss_hmac_hash_setkey")
            + "\n\n"
            + extract_fn(proc_src, "ss_hash_start")
            + "\n\n"
            + MAIN
        )
        c_file = cls.work / f"{name}.c"
        c_file.write_text(body)
        exe = cls.work / name
        res = subprocess.run(
            [cls.cc, "-std=c11", "-Wall", "-Wextra", "-Werror",
             "-Wno-unused-function", "-Wno-unused-parameter",
             "-Wno-unused-but-set-variable", "-Wno-pointer-sign",
             str(c_file), "-o", str(exe)],
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(res.stderr)
        return exe

    def test_hmac_setkey_zero_pads_rekey_and_flushes_full_key_buffer(self):
        res = subprocess.run([str(self.patched_bin)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_original_29_patch_source_fails_short_dma_flush_and_rekey(self):
        res = subprocess.run([str(self.orig_bin)], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)


MOCKS = r'''
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef uintptr_t phys_addr_t;
typedef uintptr_t dma_addr_t;

#define SS_HMAC_ENABLE 1
#define SS_HASH_HW_PADDING 1
#define SS_TOTAL_DATALEN_ENABLE 1
#define SHA256_DIGEST_SIZE 32
#define SHA224_DIGEST_SIZE 28
#define SHA384_DIGEST_SIZE 48
#define SHA512_DIGEST_SIZE 64
#define SHA512_BLOCK_SIZE 128
#define SS_HASH_PAD_SIZE 256
#define SS_WAIT_TIME 10000
#define SS_FLAG_NEW_KEY 1
#define CE_SCATTERS_PER_TASK 8
#define DMA_TO_DEVICE 1
#define DMA_FROM_DEVICE 2
#define SRC_FLAG 1
#define GFP_KERNEL 0
#define DMA_MAPPING_ERROR UINTPTR_MAX
#define dma_mapping_error(dev, addr) ((addr) == DMA_MAPPING_ERROR)
#define SS_METHOD_SHA1 17
#define SS_METHOD_SHA224 18
#define SS_METHOD_SHA256 19
#define SS_METHOD_SHA384 20
#define SS_METHOD_HMAC_SHA1 22
#define SS_METHOD_HMAC_SHA256 23
#define CE_METHOD_IS_HMAC(t) ((t) == SS_METHOD_HMAC_SHA1 || (t) == SS_METHOD_HMAC_SHA256)
#define SS_DBG(...) ((void)0)
#define SS_ERR(...) ((void)0)
#define ss_print_hex(...) ((void)0)
#define ce_print_new_task_desc(...) ((void)0)
#define ss_reg_rd(x) 0
#define CE_REG_TSR 0
#define CE_REG_ERR 0
#define CE_REG_ICR 0
#define virt_to_phys(p) ((uintptr_t)(p))
#define msecs_to_jiffies(ms) (ms)
#define init_completion(c) ((void)(c))
#define wait_for_completion_timeout(c, t) 10
#define ss_reset() ((void)0)
#define ss_flow_err(f) 0
#define ss_pending_clear(f) ((void)(f))
#define ss_irq_enable(f) ((void)(f))
#define ss_irq_disable(f) ((void)(f))
#define ss_hash_method_set(t, task) ((void)(t))
#define ss_hmac_method_set(t, task) ((void)(t))
#define ss_hash_iv_set(iv, sz, task) ((void)(iv))
#define ss_hash_iv_mode_set(m, task) ((void)(m))
#define ss_rng_key_set(k, sz, task) ((void)(k))
#define ss_hmac_sha1_last(t) ((void)(t))
#define ss_hash_data_len_set(b, t) ((void)(b))
#define ss_hash_total_data_len_set(b, t) ((void)(b))
#define ss_new_task_desc_init(t, f) memset((t), 0, sizeof(*(t)))
#define ce_task_addr_set(v, p, out) (*(out) = (p) ? (p) : (uintptr_t)(v))
#define ss_hash_blk_size(t) 64
#define kzalloc(sz, f) calloc(1, (sz))
#define kfree(p) free(p)

static void check(int cond, const char *msg) {
    if (!cond) { fprintf(stderr, "FAIL: %s\n", msg); exit(1); }
}

struct scatterlist { int dummy; };
typedef struct { uintptr_t src_addr[1], dst_addr[1]; int src_len, dst_len; } ce_scatter_t;
typedef struct { ce_scatter_t ce_sg[CE_SCATTERS_PER_TASK]; uintptr_t iv_addr[1], key_addr[1]; u32 comm_ctl; } ce_new_task_desc_t;
typedef struct { struct scatterlist *sg; int nents; } ss_dma_info_t;
typedef struct {
    struct { u32 flow, flags; } comm;
    u8 md[SHA512_DIGEST_SIZE];
    u8 pad[SS_HASH_PAD_SIZE];
    u8 key[SHA512_BLOCK_SIZE];
    u32 tail_len, md_size, key_size, cnt, npackets;
} ss_hash_ctx_t;
typedef struct { int dir, type, mode; ss_dma_info_t dma_src; } ss_aes_req_ctx_t;
struct crypto_ahash { ss_hash_ctx_t ctx; };
struct crypto_tfm { int dummy; };
struct platform { int dev; };
typedef struct { struct platform *pdev; struct { ce_new_task_desc_t task; int done; } flows[1]; } sunxi_ce_cdev_t;

static struct platform platform;
static sunxi_ce_cdev_t device = {.pdev = &platform}, *ss_dev = &device;
static size_t key_map_size, key_unmap_size;
static u8 *tracked_key_ptr;

static ss_hash_ctx_t *crypto_ahash_ctx(struct crypto_ahash *tfm) { return &tfm->ctx; }
static struct crypto_tfm *crypto_ahash_tfm(struct crypto_ahash *tfm) { (void)tfm; return NULL; }
static int ss_aes_key_valid(struct crypto_tfm *tfm, int len) { (void)tfm; return len > 0 ? 0 : -EINVAL; }
static int sg_nents_for_len(struct scatterlist *sg, int len) { (void)sg; (void)len; return 1; }
static int ss_sg_cnt(struct scatterlist *sg, int len) { (void)sg; (void)len; return 1; }
static int dma_map_sg(void *d, struct scatterlist *sg, int n, int dir) { (void)d; (void)sg; (void)dir; return n; }
static void dma_unmap_sg(void *d, struct scatterlist *sg, int n, int dir) { (void)d; (void)sg; (void)n; (void)dir; }
static int ss_sg_config(ce_scatter_t *s, ss_dma_info_t *i, int t, int m, int tl, int h, u32 f) { (void)s;(void)i;(void)t;(void)m;(void)tl;(void)h;(void)f; return 0; }
static int ss_sg_config_len(ce_scatter_t *s, ss_dma_info_t *i, int t, int m, int tl, int h, u32 f, unsigned l) { (void)s;(void)i;(void)t;(void)m;(void)tl;(void)h;(void)f;(void)l; return 0; }
static void ss_hash_rng_ctrl_start(ce_new_task_desc_t *t) { (void)t; }

static dma_addr_t dma_map_single(void *dev, void *p, size_t sz, int dir) {
    (void)dev; (void)dir;
    if (p == tracked_key_ptr) key_map_size = sz;
    return (dma_addr_t)p;
}
static void dma_unmap_single(void *dev, dma_addr_t a, size_t sz, int dir) {
    (void)dev; (void)dir;
    if (a == (dma_addr_t)tracked_key_ptr) key_unmap_size = sz;
}
'''

MAIN = r'''
int main(void) {
    struct crypto_ahash tfm;
    memset(&tfm, 0xaa, sizeof(tfm));
    tfm.ctx.comm.flags = 0;
    tfm.ctx.comm.flow = 0;
    u8 k1[20];
    memset(k1, 0x0b, sizeof(k1));
    check(sunxi_ss_hmac_hash_setkey(&tfm, k1, sizeof(k1)) == 0, "first setkey failed");
    for (size_t i = 20; i < sizeof(tfm.ctx.key); ++i)
        check(tfm.ctx.key[i] == 0, "first setkey did not zero-pad trailing key bytes");

    /* Re-key with a shorter key (4 bytes): must succeed and clear bytes 4..19! */
    const u8 k2[4] = {'J', 'e', 'f', 'e'};
    check(sunxi_ss_hmac_hash_setkey(&tfm, k2, sizeof(k2)) == 0, "re-key failed");
    for (size_t i = 4; i < sizeof(tfm.ctx.key); ++i)
        check(tfm.ctx.key[i] == 0, "re-key left stale bytes from previous key");

    /* Execute v5 ss_hash_start and verify full sizeof(ctx->key) is DMA-flushed & unmapped */
    tfm.ctx.md_size = SHA256_DIGEST_SIZE;
    tfm.ctx.tail_len = 8;
    tfm.ctx.cnt = 8;
    tfm.ctx.npackets = 0;
    struct scatterlist sg = {0};
    ss_aes_req_ctx_t rctx = {.type = SS_METHOD_HMAC_SHA256, .dma_src = {.sg = &sg}};
    tracked_key_ptr = tfm.ctx.key;
    key_map_size = key_unmap_size = 0;
    check(ss_hash_start(&tfm.ctx, &rctx, SS_HASH_PAD_SIZE, 1) == 0, "ss_hash_start failed");
    check(key_map_size == sizeof(tfm.ctx.key), "HMAC key DMA map did not flush full key block");
    check(key_unmap_size == sizeof(tfm.ctx.key), "HMAC key DMA unmap size mismatch");
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
