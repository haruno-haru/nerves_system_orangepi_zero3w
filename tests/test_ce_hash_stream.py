"""Exercise streaming hash tail accumulation and multi-SG bounds without a kernel."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH_1015 = ROOT / "linux/patches/1015-sunxi-ce-fix-streaming-hash-tail-and-sg.patch"
COMM = Path("bsp/drivers/ce/sunxi_ce_proc_comm.c")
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
                     "Set ORANGEPI_CE_KERNEL_SOURCE to 28-patch CE source before patch 1015")
class CeHashStreamTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="zero3w-ce-hash-stream-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.work = Path(cls.tmp.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")
        src = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve()
        for rel in (Path("bsp/drivers/ce/sunxi_ce.c"), COMM, PROC):
            (cls.work / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / rel, cls.work / rel)
        cls.orig_comm = (cls.work / COMM).read_text()
        cls.orig_proc = (cls.work / PROC).read_text()
        subprocess.run(["git", "apply", "--check", str(PATCH_1015)], cwd=cls.work, check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH_1015)], cwd=cls.work, check=True, capture_output=True)
        cls.patched_comm = (cls.work / COMM).read_text()
        cls.patched_proc = (cls.work / PROC).read_text()
        cls.patched_bin = cls.build("patched", cls.patched_comm, cls.patched_proc)
        cls.orig_bin = cls.build("original", cls.orig_comm, cls.orig_proc)

    @classmethod
    def build(cls, name, comm_src, proc_src):
        comm_fns = [
            "ss_hash_blk_size", "ss_hash_hw_padding", "ss_hash_padding",
            "ss_hash_create_data_buf", "ss_hash_destroy_data_buf",
            "ss_hash_adjust_update_data", "ss_hash_one_req",
            "ss_hash_save_tail", "ss_hash_update", "ss_hash_final", "ss_hash_finup",
        ]
        proc_fns = ["ss_sg_config_len", "ss_sg_config", "ss_hash_start"]
        body = (
            MOCKS
            + "\n"
            + "\n\n".join(extract_fn(proc_src, fn) for fn in proc_fns)
            + "\n\n"
            + "\n\n".join(extract_fn(comm_src, fn) for fn in comm_fns)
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

    def test_streaming_chunks_and_multi_sg_deliver_exact_bytes(self):
        for mode in ("stream-28", "stream-4096", "multi-sg-tail", "oom-update-sg"):
            with self.subTest(mode=mode):
                res = subprocess.run([str(self.patched_bin), mode], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_original_28_patch_source_corrupts_stream_and_multi_sg(self):
        res1 = subprocess.run([str(self.orig_bin), "stream-28"], capture_output=True, text=True)
        self.assertNotEqual(res1.returncode, 0)
        res2 = subprocess.run([str(self.orig_bin), "multi-sg-tail"], capture_output=True, text=True)
        self.assertNotEqual(res2.returncode, 0)


MOCKS = r'''
#include <errno.h>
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

#define SS_HASH_HW_PADDING 1
#define SS_TOTAL_DATALEN_ENABLE 1
#define SS_HMAC_ENABLE 1
#define SS_SHA384_ENABLE 1
#define SS_SHA512_ENABLE 1
#define SS_SHA224_ENABLE 1
#define SHA1_BLOCK_SIZE 64
#define SHA512_BLOCK_SIZE 128
#define SHA224_DIGEST_SIZE 28
#define SHA256_DIGEST_SIZE 32
#define SHA384_DIGEST_SIZE 48
#define SHA512_DIGEST_SIZE 64
#define SS_HASH_PAD_SIZE 256
#define SS_WAIT_TIME 10000
#define SS_FLAG_HASH 0x20000
#define SS_FLAG_NEW_KEY 1
#define CE_SCATTERS_PER_TASK 8
#define DMA_TO_DEVICE 1
#define DMA_FROM_DEVICE 2
#define SRC_FLAG 1
#define DST_FLAG 2
#define GFP_KERNEL 0
#define DMA_MAPPING_ERROR UINTPTR_MAX
#define dma_mapping_error(dev, addr) ((addr) == DMA_MAPPING_ERROR)
#define SS_METHOD_MD5 16
#define SS_METHOD_SHA1 17
#define SS_METHOD_SHA224 18
#define SS_METHOD_SHA256 19
#define SS_METHOD_SHA384 20
#define SS_METHOD_SHA512 21
#define SS_METHOD_HMAC_SHA1 22
#define SS_METHOD_HMAC_SHA256 23
#define CE_METHOD_IS_HMAC(t) ((t) == SS_METHOD_HMAC_SHA1 || (t) == SS_METHOD_HMAC_SHA256)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define SS_DBG(...) ((void)0)
#define SS_ERR(...) ((void)0)
#define SS_ENTER() ((void)0)
#define WARN(c, ...) ((void)(c))
#define ss_print_hex(...) ((void)0)
#define ce_print_new_task_desc(...) ((void)0)
#define ss_sha_final() ((void)0)
#define ss_check_sha_end() ((void)0)
#define ss_ctrl_stop() ((void)0)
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
#define ss_aes_align_size(t, m) 16
#define ss_copy_from_user(...) 0

static void check(int cond, const char *msg) {
    if (!cond) { fprintf(stderr, "FAIL: %s\n", msg); exit(1); }
}

struct scatterlist { void *buf; unsigned int length; struct scatterlist *next; dma_addr_t dma_address; };
typedef struct { uintptr_t src_addr[1], dst_addr[1]; int src_len, dst_len; } ce_scatter_t;
typedef struct {
    ce_scatter_t ce_sg[CE_SCATTERS_PER_TASK];
    uintptr_t iv_addr[1], key_addr[1];
    u32 comm_ctl, data_len;
    u64 total_data_len;
    int is_last;
} ce_new_task_desc_t;
typedef struct { struct scatterlist *sg, *last_sg; int nents, has_padding, dir; void *padding; } ss_dma_info_t;
typedef struct {
    struct { u32 flow, flags; } comm;
    u8 md[SHA512_DIGEST_SIZE];
    u32 md_size;
    u8 pad[SS_HASH_PAD_SIZE];
    u32 tail_len;
    u32 cnt;
    u32 npackets;
    u8 key[64];
    u32 key_size;
    u8 *update_buf;
    struct scatterlist *update_sg;
} ss_hash_ctx_t;
typedef struct {
    int dir, type, mode;
    ss_dma_info_t dma_src, dma_dst;
    ss_hash_ctx_t *ctx;
} ss_aes_req_ctx_t;
struct ahash_request {
    struct { u32 flags; } base;
    struct scatterlist *src;
    u8 *result;
    u32 nbytes;
    ss_aes_req_ctx_t rctx;
};
struct platform { int dev; };
typedef struct {
    struct platform *pdev;
    int suspend;
    struct { ce_new_task_desc_t task; int done; } flows[1];
} sunxi_ce_cdev_t;

static struct platform platform;
static sunxi_ce_cdev_t device = {.pdev = &platform}, *ss_dev = &device;

static int alloc_fail_at, alloc_calls, active_allocs;
static void *guarded_alloc(size_t sz, int zero) {
    ++alloc_calls;
    if (alloc_fail_at && alloc_calls == alloc_fail_at) return NULL;
    /* Place 64 bytes of canary poison immediately BEFORE the returned pointer
     * so negative indexing (buf - k) reads 0xfe instead of valid plaintext. */
    uint8_t *raw = malloc(64 + sz + 64);
    check(raw != NULL, "host malloc");
    memset(raw, 0xfe, 64);
    memset(raw + 64 + sz, 0xfe, 64);
    if (zero) memset(raw + 64, 0, sz);
    ++active_allocs;
    return raw + 64;
}
static void guarded_free(void *p) {
    if (!p) return;
    --active_allocs;
    check(active_allocs >= 0, "double free detected");
    free((uint8_t *)p - 64);
}
#define kmalloc(sz, f) guarded_alloc((sz), 0)
#define kzalloc(sz, f) guarded_alloc((sz), 1)
#define kfree(p) guarded_free(p)

static ss_aes_req_ctx_t *ahash_request_ctx(struct ahash_request *req) { return &req->rctx; }
static void ss_dev_lock(void) {}
static void ss_dev_unlock(void) {}
static void ss_new_task_desc_init(ce_new_task_desc_t *t, int f) { (void)f; memset(t, 0, sizeof(*t)); }
static void ss_hmac_sha1_last(ce_new_task_desc_t *t) { t->is_last = 1; }
static void ss_hash_data_len_set(u32 bits, ce_new_task_desc_t *t) { t->data_len = bits; }
static void ss_hash_total_data_len_set(u64 bits, ce_new_task_desc_t *t) { t->total_data_len = bits; }
static void ce_task_addr_set(void *v, uintptr_t p, uintptr_t *out) { *out = p ? p : (uintptr_t)v; }
static void ss_md_get(u8 *dst, u8 *src, u32 sz) { memcpy(dst, src, sz); }
static struct scatterlist *sg_next(struct scatterlist *sg) { return sg->next; }
static dma_addr_t sg_dma_address(struct scatterlist *sg) { return sg->dma_address; }
static unsigned int sg_dma_len(struct scatterlist *sg) { return sg->length; }
static void sg_init_table(struct scatterlist *sg, unsigned int n) { memset(sg, 0, n * sizeof(*sg)); }
static void sg_set_buf(struct scatterlist *sg, const void *buf, unsigned int len) { sg->buf = (void *)buf; sg->length = len; }
static void sg_init_one(struct scatterlist *sg, const void *buf, unsigned int len) { sg_init_table(sg, 1); sg_set_buf(sg, buf, len); }

static int sg_nents_for_len(struct scatterlist *sg, int len) {
    int cnt = 0;
    while (sg && len > 0) { len -= (int)sg->length; ++cnt; sg = sg->next; }
    return len > 0 ? -EINVAL : cnt;
}
static int ss_sg_cnt(struct scatterlist *sg, int len) { return sg_nents_for_len(sg, len); }
static size_t sg_copy_to_buffer(struct scatterlist *sg, int nents, void *buf, size_t buflen) {
    uint8_t *out = buf;
    size_t copied = 0;
    for (int i = 0; i < nents && sg && copied < buflen; ++i, sg = sg->next) {
        size_t n = sg->length;
        if (copied + n > buflen) n = buflen - copied;
        memcpy(out + copied, sg->buf, n);
        copied += n;
    }
    return copied;
}
static dma_addr_t dma_map_single(void *dev, void *p, size_t sz, int dir) { (void)dev; (void)sz; (void)dir; return (dma_addr_t)p; }
static void dma_unmap_single(void *dev, dma_addr_t a, size_t sz, int dir) { (void)dev; (void)a; (void)sz; (void)dir; }
static int dma_map_sg(void *dev, struct scatterlist *sg, int nents, int dir) {
    (void)dev; (void)dir;
    check(nents > 0, "invalid nents in dma_map_sg");
    for (int i = 0; i < nents; ++i, sg = sg->next) {
        check(sg != NULL, "null sg in dma_map_sg");
        sg->dma_address = (dma_addr_t)sg->buf;
    }
    return nents;
}
static void dma_unmap_sg(void *dev, struct scatterlist *sg, int nents, int dir) { (void)dev; (void)sg; (void)nents; (void)dir; }

static u8 hw_stream[8192];
static size_t hw_len_total;
static u64 hw_last_total_bits;

static void ss_hash_rng_ctrl_start(ce_new_task_desc_t *task) {
    u32 packet_bytes = 0;
    for (int i = 0; i < CE_SCATTERS_PER_TASK; ++i) {
        check(task->ce_sg[i].src_len >= 0, "negative scatter src_len (underflow!)");
        if (task->ce_sg[i].src_len > 0) {
            check(hw_len_total + (size_t)task->ce_sg[i].src_len <= sizeof(hw_stream), "stream overflow");
            memcpy(hw_stream + hw_len_total, (void *)task->ce_sg[i].src_addr[0], (size_t)task->ce_sg[i].src_len);
            hw_len_total += (size_t)task->ce_sg[i].src_len;
            packet_bytes += (u32)task->ce_sg[i].src_len;
        }
    }
    check(packet_bytes * 8 == task->data_len, "scatter bytes != task->data_len");
    if (task->is_last) hw_last_total_bits = task->total_data_len;
}

static int ss_hash_blk_size(int type);
static u32 ss_hash_start(ss_hash_ctx_t *ctx, ss_aes_req_ctx_t *req_ctx, u32 len, u32 last);
'''

MAIN = r'''
static void init_req(struct ahash_request *req) {
    memset(req, 0, sizeof(*req));
    req->rctx.type = SS_METHOD_SHA256;
    req->rctx.ctx = kzalloc(sizeof(ss_hash_ctx_t), GFP_KERNEL);
    req->rctx.ctx->md_size = SHA256_DIGEST_SIZE;
    hw_len_total = 0;
    hw_last_total_bits = 0;
}

int main(int argc, char **argv) {
    check(argc == 2, "need mode");
    if (!strcmp(argv[1], "stream-28")) {
        const u8 msg[29] = "what do ya want for nothing?";
        u8 res[32];
        struct ahash_request req;
        struct scatterlist sg;
        init_req(&req);
        sg_init_one(&sg, msg, 1); req.src = &sg; req.nbytes = 1;
        check(ss_hash_update(&req) == 0, "chunk 1 failed");
        sg_init_one(&sg, msg + 1, 27); req.src = &sg; req.nbytes = 27; req.result = res;
        check(ss_hash_finup(&req) == 0, "finup 27 failed");
        check(hw_len_total == 28 && !memcmp(hw_stream, msg, 28), "stream-28 bytes corrupted");
        check(hw_last_total_bits == 28 * 8, "stream-28 total bits mismatch");
        check(active_allocs == 0, "stream-28 leaked memory");
    } else if (!strcmp(argv[1], "stream-4096")) {
        u8 msg[4096], res[32];
        for (size_t i = 0; i < sizeof(msg); ++i) msg[i] = (u8)(i * 73 + 19);
        const size_t chunks[] = {1, 63, 17, 128, 7, 500, 3380};
        struct ahash_request req;
        struct scatterlist sg;
        init_req(&req);
        size_t off = 0;
        for (size_t i = 0; i < 6; ++i) {
            sg_init_one(&sg, msg + off, (unsigned)chunks[i]);
            req.src = &sg; req.nbytes = (u32)chunks[i];
            check(ss_hash_update(&req) == 0, "stream-4096 update failed");
            off += chunks[i];
        }
        sg_init_one(&sg, msg + off, (unsigned)chunks[6]);
        req.src = &sg; req.nbytes = (u32)chunks[6]; req.result = res;
        check(ss_hash_finup(&req) == 0, "stream-4096 finup failed");
        check(hw_len_total == 4096 && !memcmp(hw_stream, msg, 4096), "stream-4096 bytes corrupted");
        check(hw_last_total_bits == 4096ULL * 8, "stream-4096 total bits mismatch");
        check(active_allocs == 0, "stream-4096 leaked memory");
    } else if (!strcmp(argv[1], "multi-sg-tail")) {
        u8 msg[145], res[32];
        for (size_t i = 0; i < sizeof(msg); ++i) msg[i] = (u8)(i + 5);
        struct ahash_request req;
        struct scatterlist sg[2];
        init_req(&req);
        sg_init_table(sg, 2);
        sg_set_buf(&sg[0], msg, 130); sg[0].next = &sg[1];
        sg_set_buf(&sg[1], msg + 130, 15); sg[1].next = NULL;
        req.src = sg; req.nbytes = 145; req.result = res;
        check(ss_hash_finup(&req) == 0, "multi-sg-tail finup failed");
        check(hw_len_total == 145 && !memcmp(hw_stream, msg, 145), "multi-sg-tail bytes corrupted");
        check(hw_last_total_bits == 145ULL * 8, "multi-sg-tail total bits mismatch");
        check(active_allocs == 0, "multi-sg-tail leaked memory");
    } else if (!strcmp(argv[1], "oom-update-sg")) {
        u8 msg[28];
        memset(msg, 0x33, sizeof(msg));
        struct ahash_request req;
        struct scatterlist sg;
        init_req(&req);
        sg_init_one(&sg, msg, 1); req.src = &sg; req.nbytes = 1;
        check(ss_hash_update(&req) == 0, "oom chunk 1 failed");
        alloc_calls = 0;
        alloc_fail_at = 2; /* 1 = update_buf succeeds, 2 = update_sg fails */
        sg_init_one(&sg, msg + 1, 27); req.src = &sg; req.nbytes = 27;
        check(ss_hash_update(&req) == -ENOMEM, "oom did not return -ENOMEM");
        ss_hash_destroy_data_buf(&req); /* must not double-free update_buf */
        kfree(req.rctx.ctx);
        check(active_allocs == 0, "oom-update-sg leaked or double-freed");
    } else {
        check(0, "unknown mode");
    }
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
