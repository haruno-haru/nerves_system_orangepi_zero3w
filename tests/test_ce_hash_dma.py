"""Exercise v5 hash DMA handles, unmap directions and error propagation without a kernel."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1013-sunxi-ce-v5-fix-hash-dma-and-errors.patch"
COMM = Path("bsp/drivers/ce/sunxi_ce_proc_comm.c")
PROC = Path("bsp/drivers/ce/v5/sunxi_ce_proc.c")


def extract_function(source, name):
    match = re.search(r"(?:static\s+)?(?:int|u32|void)\s+" + name + r"\([^)]*\)\n\{", source)
    if not match:
        raise ValueError(f"Missing function: {name}")
    depth, end = 1, match.end()
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to 25-patch CE source before patch 1013")
class CeHashDmaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-ce-hash-dma-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")
        src_root = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve()
        for rel in (COMM, PROC):
            (cls.work / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_root / rel, cls.work / rel)
        cls.orig_comm = (cls.work / COMM).read_text()
        cls.orig_proc = (cls.work / PROC).read_text()
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=cls.work, check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=cls.work, check=True, capture_output=True)
        cls.patched_comm = (cls.work / COMM).read_text()
        cls.patched_proc = (cls.work / PROC).read_text()
        cls.patched_bin = cls.compile_source("patched", cls.patched_comm, cls.patched_proc)
        cls.orig_bin = cls.compile_source("original", cls.orig_comm, cls.orig_proc)

    @classmethod
    def compile_source(cls, stem, comm_src, proc_src):
        proc_fn = extract_function(proc_src, "ss_hash_start")
        comm_fns = "\n\n".join(
            extract_function(comm_src, n)
            for n in ("ss_hash_save_tail", "ss_hash_update", "ss_hash_final", "ss_hash_finup", "ss_hash_digest")
        )
        c_path = cls.work / f"{stem}.c"
        c_path.write_text(MOCKS + proc_fn + "\n\n" + comm_fns + "\n\n" + MAIN)
        out = cls.work / stem
        res = subprocess.run(
            [cls.cc, "-std=c11", "-Wall", "-Wextra", "-Werror",
             "-Wno-unused-function", "-Wno-unused-variable", "-Wno-unused-but-set-variable",
             "-Wno-uninitialized", "-Wno-pointer-sign", "-Wno-sign-compare",
             str(c_path), "-o", str(out)],
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Compile failed for {stem}:\n{res.stderr}")
        return out

    def run_case(self, mode):
        res = subprocess.run([str(self.patched_bin), mode], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_plain_sha256_uses_bounced_digest_handle_and_matching_unmap_directions(self):
        self.run_case("sha256")

    def test_hmac_sha256_maps_and_unmaps_key_to_device(self):
        self.run_case("hmac")

    def test_timeout_and_hardware_error_propagate_and_free_ctx(self):
        for mode in ("timeout", "hw-error", "finup-update-fail"):
            with self.subTest(mode=mode):
                self.run_case(mode)

    def test_every_dma_mapping_failure_unwinds_cleanly(self):
        self.run_case("dma-failures")

    def test_original_source_fails_bounced_digest_and_direction_checks(self):
        for mode in ("sha256", "timeout"):
            with self.subTest(mode=mode):
                res = subprocess.run([str(self.orig_bin), mode], capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0)


MOCKS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef int8_t s8;
typedef uint32_t u32;
typedef int32_t s32;
typedef uint64_t u64;
typedef uintptr_t phys_addr_t;
typedef uintptr_t dma_addr_t;

#define LINUX_VERSION_CODE 0x060662
#define KERNEL_VERSION(a,b,c) (((a) << 16) + ((b) << 8) + (c))
#define SS_HMAC_ENABLE 1
#define SS_HASH_HW_PADDING 1
#define SS_TOTAL_DATALEN_ENABLE 1
#define SS_SHA224_ENABLE 1
#define SS_SHA384_ENABLE 1
#define GFP_KERNEL 0
#define ENOMEM 12
#define EINVAL 22
#define EAGAIN 11
#define EIO 5
#define ETIMEDOUT 110
#define DMA_TO_DEVICE 1
#define DMA_FROM_DEVICE 2
#define DMA_MAPPING_ERROR ((dma_addr_t)-1)
#define SHA1_BLOCK_SIZE 64
#define SHA224_DIGEST_SIZE 28
#define SHA256_DIGEST_SIZE 32
#define SHA384_DIGEST_SIZE 48
#define SHA512_DIGEST_SIZE 64
#define SHA512_BLOCK_SIZE 128
#define SS_DIGEST_SIZE 64
#define SS_HASH_PAD_SIZE 256
#define SS_FLAG_NEW_KEY 1
#define SS_FLAG_HASH 2
#define SRC_FLAG 0
#define SS_WAIT_TIME 100
#define SS_METHOD_SHA1 1
#define SS_METHOD_SHA224 2
#define SS_METHOD_SHA256 3
#define SS_METHOD_SHA384 4
#define SS_METHOD_SHA512 5
#define SS_METHOD_HMAC_SHA1 10
#define SS_METHOD_HMAC_SHA256 11
#define SS_METHOD_MD5 0
#define CE_METHOD_IS_HMAC(t) ((t) == SS_METHOD_HMAC_SHA1 || (t) == SS_METHOD_HMAC_SHA256)
#define SS_DBG(...) do {} while (0)
#define SS_ERR(...) do {} while (0)
#define SS_ENTER() do {} while (0)
#define virt_to_phys(p) ((phys_addr_t)(uintptr_t)(p))
#define msecs_to_jiffies(x) (x)

struct scatterlist { void *buf; u32 len; };
struct completion { int dummy; };
typedef struct { uintptr_t src_addr[1]; uintptr_t dst_addr[1]; u32 src_len; u32 dst_len; } ce_scatter_t;
typedef struct {
    u32 comm_ctl;
    uintptr_t iv_addr[1];
    uintptr_t key_addr[1];
    ce_scatter_t ce_sg[8];
} ce_new_task_desc_t;
typedef struct { u32 flow; u32 flags; } ss_comm_ctx_t;
typedef struct {
    ss_comm_ctx_t comm;
    u8 md[SS_DIGEST_SIZE];
    u8 pad[SS_HASH_PAD_SIZE];
    u8 key[SHA512_BLOCK_SIZE];
    u32 tail_len;
    u32 md_size;
    u32 key_size;
    u32 cnt;
    u32 npackets;
    u8 *update_buf;
    struct scatterlist *update_sg;
} ss_hash_ctx_t;
typedef struct { u32 nents; struct scatterlist *sg; } ss_dma_info_t;
typedef struct {
    u32 dir, type, mode;
    ss_dma_info_t dma_src;
    ss_hash_ctx_t *ctx;
} ss_aes_req_ctx_t;
struct crypto_ahash { int (*init)(void *); };
struct ahash_request {
    struct { u32 flags; } base;
    struct scatterlist *src;
    u8 *result;
    u32 nbytes;
    struct crypto_ahash *tfm;
    ss_aes_req_ctx_t req_ctx;
};
struct device { int dummy; };
struct platform_device { struct device dev; };
typedef struct {
    struct platform_device *pdev;
    int suspend;
    struct { ce_new_task_desc_t task; struct completion done; } flows[4];
} sunxi_ce_cdev_t;

static struct platform_device mock_pdev;
static sunxi_ce_cdev_t mock_dev = { .pdev = &mock_pdev };
static sunxi_ce_cdev_t *ss_dev = &mock_dev;

typedef struct { void *cpu; void *bounce; size_t size; int dir; int active; } map_rec_t;
static map_rec_t maps[16];
static int sg_mapped, lock_depth, started, irq_enabled, force_timeout, force_hw_err, fail_map_at, map_calls;
static int fail_sg_map, fail_update_alloc;
static u8 expected_digest[64];
static int ctx_allocs, ctx_frees;

static void check(int cond, const char *msg) {
    if (!cond) { fprintf(stderr, "%s\n", msg); exit(1); }
}

static void *kzalloc(size_t s, int g) { (void)g; return calloc(1, s); }
static void *kmalloc(size_t s, int g) {
    (void)g;
    if (fail_update_alloc) return NULL;
    return malloc(s);
}
static void kfree(void *p) { if (p) { if (p != NULL) free(p); } }
static void ss_dev_lock(void) { check(lock_depth == 0, "recursive lock"); lock_depth = 1; }
static void ss_dev_unlock(void) { check(lock_depth == 1, "unbalanced unlock"); lock_depth = 0; }
static int ss_hash_blk_size(int t) { (void)t; return 64; }
static int ss_hash_padding(ss_hash_ctx_t *c, int t) { (void)c; (void)t; return 256; }
static void ss_new_task_desc_init(ce_new_task_desc_t *t, int f) { (void)f; memset(t, 0, sizeof(*t)); }
static void ss_pending_clear(int f) { (void)f; }
static void ss_irq_enable(int f) { (void)f; irq_enabled = 1; }
static void ss_irq_disable(int f) { (void)f; irq_enabled = 0; }
static void ss_hmac_method_set(int m, ce_new_task_desc_t *t) { (void)m; (void)t; }
static void ss_hash_method_set(int m, ce_new_task_desc_t *t) { (void)m; (void)t; }
static void ss_hash_iv_set(void *p, int s, ce_new_task_desc_t *t) { (void)s; t->iv_addr[0] = (uintptr_t)p; }
static void ss_rng_key_set(void *p, int s, ce_new_task_desc_t *t) { (void)s; t->key_addr[0] = (uintptr_t)p; }
static void ss_hash_iv_mode_set(int m, ce_new_task_desc_t *t) { (void)m; (void)t; }
static void ss_hmac_sha1_last(ce_new_task_desc_t *t) { (void)t; }
static void ss_hash_data_len_set(u32 l, ce_new_task_desc_t *t) { (void)l; (void)t; }
static void ss_hash_total_data_len_set(u64 l, ce_new_task_desc_t *t) { (void)l; (void)t; }
static void ce_task_addr_set(void *v, phys_addr_t p, uintptr_t *dst) { *dst = v ? (uintptr_t)v : (uintptr_t)p; }
static void ce_print_new_task_desc(ce_new_task_desc_t *t) { (void)t; }
static void ss_print_hex(void *a, int b, void *c) { (void)a; (void)b; (void)c; }
static void init_completion(struct completion *c) { (void)c; }
static u32 ss_reg_rd(int r) { (void)r; return 0; }
static int ss_flow_err(int f) { (void)f; return force_hw_err; }
static void ss_reset(void) {}
static void ss_sha_final(void) {}
static void ss_check_sha_end(void) {}
static void ss_ctrl_stop(void) {}
static void ss_md_get(u8 *dst, u8 *src, int len) { memcpy(dst, src, len); }
#define CE_REG_TSR 0
#define CE_REG_ERR 1
#define CE_REG_ICR 2

static int ss_sg_cnt(struct scatterlist *sg, int len) { (void)sg; (void)len; return 1; }
static void sg_init_table(struct scatterlist *sg, int n) { memset(sg, 0, n * sizeof(*sg)); }
static void sg_set_buf(struct scatterlist *sg, void *buf, u32 len) { sg->buf = buf; sg->len = len; }
static void sg_copy_to_buffer(struct scatterlist *sg, int n, void *dst, u32 len) { (void)n; memcpy(dst, sg->buf, len); }
static int ss_sg_config(ce_scatter_t *s, ss_dma_info_t *i, int a, int b, int c, int d, u32 f) {
    (void)s; (void)i; (void)a; (void)b; (void)c; (void)d; (void)f; return 0;
}
static int ss_hash_adjust_update_data(struct ahash_request *r) { (void)r; return 0; }
static void ss_hash_destroy_data_buf(struct ahash_request *r) { (void)r; }
static ss_aes_req_ctx_t *ahash_request_ctx(struct ahash_request *r) { return &r->req_ctx; }
static struct crypto_ahash *crypto_ahash_reqtfm(struct ahash_request *r) { return r->tfm; }

static int dma_mapping_error(struct device *d, dma_addr_t a) { (void)d; return a == DMA_MAPPING_ERROR; }
static dma_addr_t dma_map_single(struct device *d, void *ptr, size_t size, int dir) {
    (void)d;
    ++map_calls;
    if (fail_map_at && map_calls == fail_map_at)
        return DMA_MAPPING_ERROR;
    for (int i = 0; i < 16; ++i) {
        if (!maps[i].active) {
            maps[i].cpu = ptr;
            maps[i].size = size;
            maps[i].dir = dir;
            maps[i].active = 1;
            if (dir == DMA_FROM_DEVICE) {
                maps[i].bounce = calloc(1, size);
                return (dma_addr_t)(uintptr_t)maps[i].bounce;
            }
            maps[i].bounce = NULL;
            return (dma_addr_t)(uintptr_t)ptr;
        }
    }
    check(0, "map table full");
    return DMA_MAPPING_ERROR;
}
static void dma_unmap_single(struct device *d, dma_addr_t addr, size_t size, int dir) {
    (void)d;
    for (int i = 0; i < 16; ++i) {
        if (maps[i].active) {
            dma_addr_t expected = maps[i].bounce ? (dma_addr_t)(uintptr_t)maps[i].bounce
                                                 : (dma_addr_t)(uintptr_t)maps[i].cpu;
            if (expected == addr) {
                check(maps[i].size == size, "unmap size mismatch");
                check(maps[i].dir == dir, "unmap direction mismatch");
                if (maps[i].bounce) {
                    memcpy(maps[i].cpu, maps[i].bounce, size);
                    free(maps[i].bounce);
                    maps[i].bounce = NULL;
                }
                maps[i].active = 0;
                return;
            }
        }
    }
    check(0, "unmap of unknown or unmapped handle");
}
static int dma_map_sg(struct device *d, struct scatterlist *sg, int n, int dir) {
    (void)d; (void)sg; (void)dir;
    if (fail_sg_map) return 0;
    check(!sg_mapped, "sg double mapped");
    sg_mapped = n;
    return n;
}
static void dma_unmap_sg(struct device *d, struct scatterlist *sg, int n, int dir) {
    (void)d; (void)sg; (void)dir;
    check(sg_mapped == n, "sg unmap mismatch");
    sg_mapped = 0;
}
static void ss_hash_rng_ctrl_start(ce_new_task_desc_t *task) {
    started++;
    /* Verify digest destination is a bounced DMA buffer, not raw CPU pointer */
    int found = 0;
    for (int i = 0; i < 16; ++i) {
        if (maps[i].active && maps[i].bounce && task->ce_sg[0].dst_addr[0] == (uintptr_t)maps[i].bounce) {
            memcpy(maps[i].bounce, expected_digest, 64);
            found = 1;
        }
    }
    check(found, "hardware digest descriptor ignored returned bounced DMA handle");
}
static int wait_for_completion_timeout(struct completion *c, int t) {
    (void)c; (void)t;
    return force_timeout ? 0 : 1;
}
u32 ss_hash_start(ss_hash_ctx_t *ctx, ss_aes_req_ctx_t *req_ctx, u32 len, u32 last);

static int ss_hash_one_req(sunxi_ce_cdev_t *s, struct ahash_request *req) {
    (void)s;
    ss_aes_req_ctx_t *rc = ahash_request_ctx(req);
    rc->dma_src.sg = req->src;
    ss_dev_lock();
    int ret = (int)ss_hash_start(rc->ctx, rc, req->nbytes, 0);
    ss_dev_unlock();
    return ret;
}
static int mock_hash_init(void *p) {
    struct ahash_request *req = p;
    ss_hash_ctx_t *c = calloc(1, sizeof(*c));
    c->md_size = 32;
    c->key_size = 32;
    req->req_ctx.ctx = c;
    ctx_allocs++;
    return 0;
}
static int active_maps(void) {
    int n = 0;
    for (int i = 0; i < 16; ++i) n += maps[i].active;
    return n;
}
'''

MAIN = r'''
static void reset_state(void) {
    memset(maps, 0, sizeof(maps));
    sg_mapped = lock_depth = started = irq_enabled = 0;
    force_timeout = force_hw_err = fail_map_at = map_calls = fail_sg_map = fail_update_alloc = 0;
    for (int i = 0; i < 64; ++i) expected_digest[i] = (u8)(0xa0 + i);
}

int main(int argc, char **argv) {
    check(argc == 2, "expected mode");
    reset_state();
    struct crypto_ahash tfm = { .init = mock_hash_init };
    u8 input[64] = {1, 2, 3};
    u8 out[64] = {0};
    struct scatterlist sg = { .buf = input, .len = 64 };
    struct ahash_request req = {0};
    req.tfm = &tfm;
    req.src = &sg;
    req.result = out;
    req.nbytes = 64;

    if (!strcmp(argv[1], "sha256")) {
        req.req_ctx.type = SS_METHOD_SHA256;
        check(ss_hash_digest(&req) == 0, "sha256 digest failed");
        check(!memcmp(out, expected_digest, 32), "bounced digest not copied back");
        check(active_maps() == 0 && !sg_mapped && lock_depth == 0, "leaked map or lock");
        check(req.req_ctx.ctx == NULL, "ctx not cleared");
    } else if (!strcmp(argv[1], "hmac")) {
        req.req_ctx.type = SS_METHOD_HMAC_SHA256;
        check(ss_hash_digest(&req) == 0, "hmac digest failed");
        check(!memcmp(out, expected_digest, 32), "hmac digest mismatch");
        check(active_maps() == 0 && !sg_mapped && lock_depth == 0, "leaked hmac map or lock");
    } else if (!strcmp(argv[1], "timeout")) {
        force_timeout = 1;
        req.req_ctx.type = SS_METHOD_SHA256;
        mock_hash_init(&req);
        check(ss_hash_final(&req) == -ETIMEDOUT, "timeout did not propagate");
        check(active_maps() == 0 && !sg_mapped && lock_depth == 0, "timeout leaked map/lock");
        check(req.req_ctx.ctx == NULL, "timeout leaked ctx");
    } else if (!strcmp(argv[1], "hw-error")) {
        force_hw_err = 1;
        req.req_ctx.type = SS_METHOD_SHA256;
        mock_hash_init(&req);
        check(ss_hash_final(&req) == -EINVAL, "hw error did not propagate");
        check(active_maps() == 0 && !sg_mapped && lock_depth == 0 && req.req_ctx.ctx == NULL, "hw error leak");
    } else if (!strcmp(argv[1], "finup-update-fail")) {
        req.req_ctx.type = SS_METHOD_SHA256;
        req.nbytes = 3;
        mock_hash_init(&req);
        fail_update_alloc = 1;
        check(ss_hash_finup(&req) == -ENOMEM, "finup did not propagate update error");
        check(req.req_ctx.ctx == NULL && lock_depth == 0, "finup leaked ctx");
    } else if (!strcmp(argv[1], "dma-failures")) {
        for (int fail = 1; fail <= 4; ++fail) {
            reset_state();
            fail_map_at = fail;
            req.req_ctx.type = SS_METHOD_HMAC_SHA256;
            mock_hash_init(&req);
            check(ss_hash_final(&req) == -EIO, "expected -EIO on dma map fail");
            check(started == 0 && active_maps() == 0 && !sg_mapped && lock_depth == 0,
                  "dma fail started hw or leaked");
        }
        reset_state();
        fail_sg_map = 1;
        req.req_ctx.type = SS_METHOD_SHA256;
        mock_hash_init(&req);
        check(ss_hash_final(&req) == -EIO, "expected -EIO on sg map fail");
        check(started == 0 && active_maps() == 0 && !sg_mapped && lock_depth == 0, "sg fail leak");
    } else {
        check(0, "unknown mode");
    }
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
