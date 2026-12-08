"""Exercise CE probe/remove initialization order and unwind without a kernel."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1012-sunxi-ce-initialize-hardware-before-irq.patch"
CORE = Path("bsp/drivers/ce/sunxi_ce.c")


def extract_function(source, name):
    match = re.search(
        r"(?:#if LINUX_VERSION_CODE[^\n]*\n)?static (?:int|void) " + name + r"\([^)]*\)\n(?:#else\n[^\n]*\n#endif\n)?\{",
        source,
    )
    if not match:
        raise ValueError(f"Missing function: {name}")
    depth, end = 1, match.end()
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to 25-patch CE source before patch 1012")
class CeProbeOrderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-ce-probe-order-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")
        src = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve() / CORE
        cls.original = src.read_text()
        (cls.work / CORE).parent.mkdir(parents=True)
        shutil.copyfile(src, cls.work / CORE)
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=cls.work, check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=cls.work, check=True, capture_output=True)
        cls.patched = (cls.work / CORE).read_text()
        cls.patched_bin = cls.compile_source("patched", cls.patched, include_irq_helper=True)
        cls.original_bin = cls.compile_source("original", cls.original, include_irq_helper=False)

    @classmethod
    def compile_source(cls, stem, source, include_irq_helper):
        names = ["sunxi_ss_res_request", "sunxi_ss_res_release", "sunxi_ss_probe", "sunxi_ss_remove"]
        if include_irq_helper:
            names.insert(1, "sunxi_ss_irq_request")
        body = "\n\n".join(extract_function(source, n) for n in names)
        c_path = cls.work / f"{stem}.c"
        c_path.write_text(MOCKS + body + MAIN)
        out = cls.work / stem
        subprocess.run(
            [cls.cc, "-std=c11", "-Wall", "-Wextra", "-Werror",
             "-Wno-unused-function", "-Wno-unused-variable", str(c_path), "-o", str(out)],
            check=True, capture_output=True, text=True,
        )
        return out

    def test_probe_initializes_lock_completions_and_hw_before_request_irq(self):
        res = subprocess.run([str(self.patched_bin), "normal"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_probe_failure_paths_unwind_cleanly(self):
        for mode in ("fail-irq-map", "fail-hw-init", "fail-irq-req", "fail-alg-reg"):
            with self.subTest(mode=mode):
                res = subprocess.run([str(self.patched_bin), mode], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_original_source_requests_irq_before_hw_and_completions(self):
        res = subprocess.run([str(self.original_bin), "normal"], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("request_irq called before", res.stderr)


MOCKS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CONFIG_OF 1
#define SS_SUPPORT_CE_V5 1
#define TASK_DMA_POOL 1
#define SS_SCATTER_ENABLE 1
#define LINUX_VERSION_CODE 0x060662
#define KERNEL_VERSION(a,b,c) (((a) << 16) + ((b) << 8) + (c))
#define GFP_KERNEL 0
#define ENOMEM 12
#define ENXIO 6
#define EINVAL 22
#define EIO 5
#define SS_RES_INDEX 0
#define SS_FLOW_NUM 4
#define SUNXI_SS_DEV_NAME "ce"
#define DMA_BIT_MASK(n) ((1ULL << (n)) - 1ULL)
#define SS_DBG(...) do {} while (0)
#define SS_ERR(...) do {} while (0)

struct device_node { int dummy; };
struct device { uint64_t *dma_mask; uint64_t coherent_dma_mask; struct device_node *of_node; };
struct platform_device { struct device dev; };
struct ce_task_desc { int dummy; };
struct completion { int initialized; };
struct flow { struct completion done; int available; };
typedef struct {
    struct device *pdevice;
    struct platform_device *pdev;
    void *task_pool;
    void *base_addr;
    int irq;
    int lock;
    char dev_name[16];
    struct flow flows[SS_FLOW_NUM];
} sunxi_ce_cdev_t;

static sunxi_ce_cdev_t *ss_dev;
static void *drvdata;
static int io_mapped, irq_requested, hw_inited, alg_registered, sysfs_created, pool_live, lock_inited;
static int fail_irq_map, fail_hw_init, fail_irq_req, fail_alg_reg;

static void check(int cond, const char *msg) {
    if (!cond) { fprintf(stderr, "%s\n", msg); exit(1); }
}

static void *devm_kzalloc(struct device *d, size_t sz, int flags) {
    (void)d; (void)flags; return calloc(1, sz);
}
static void devm_kfree(struct device *d, void *p) { (void)d; free(p); }
static void spin_lock_init(int *l) { *l = 1; lock_inited = 1; }
static void init_completion(struct completion *c) { c->initialized = 1; }
static void *dma_pool_create(const char *n, struct device *d, size_t s, size_t a, size_t b) {
    (void)n; (void)d; (void)s; (void)a; (void)b;
    pool_live = 1; return (void *)0x1000;
}
static void dma_pool_destroy(void *p) { check(p == (void *)0x1000 && pool_live, "bad pool destroy"); pool_live = 0; }
static int dma_set_mask_and_coherent(struct device *d, uint64_t m) { (void)d; (void)m; return 0; }
static void platform_set_drvdata(struct platform_device *p, void *v) { (void)p; drvdata = v; }
static void *platform_get_drvdata(struct platform_device *p) { (void)p; return drvdata; }
static void *of_iomap(struct device_node *n, int idx) { (void)n; (void)idx; io_mapped = 1; return (void *)0x2000; }
static void iounmap(void *a) { check(a == (void *)0x2000 && io_mapped, "bad iounmap"); io_mapped = 0; }
static int irq_of_parse_and_map(struct device_node *n, int idx) {
    (void)n; (void)idx; return fail_irq_map ? 0 : 168;
}
static int sunxi_ss_irq_handler(int irq, void *id) { (void)irq; (void)id; return 0; }
static int request_irq(int irq, int (*fn)(int, void *), int flags, const char *name, void *id) {
    (void)fn; (void)flags; (void)name;
    sunxi_ce_cdev_t *s = id;
    check(irq == 168, "wrong irq");
    check(lock_inited && hw_inited && io_mapped, "request_irq called before lock/hw_init/iomap");
    for (int i = 0; i < SS_FLOW_NUM; ++i)
        check(s->flows[i].done.initialized == 1, "request_irq called before completion init");
    if (fail_irq_req) return -EIO;
    irq_requested = 1;
    return 0;
}
static void free_irq(int irq, void *id) {
    (void)id;
    check(irq == 168 && irq_requested, "bad free_irq");
    check(hw_inited && io_mapped, "free_irq must precede hw_exit and iounmap");
    irq_requested = 0;
}
static int sunxi_ss_hw_init(sunxi_ce_cdev_t *s) {
    check(io_mapped && s->pdev != NULL, "hw_init before iomap/pdev");
    if (fail_hw_init) return -EIO;
    hw_inited = 1;
    return 0;
}
static int sunxi_ss_hw_exit(sunxi_ce_cdev_t *s) {
    (void)s;
    check(hw_inited && !irq_requested && io_mapped, "hw_exit ordering violated");
    hw_inited = 0;
    return 0;
}
static int sunxi_ss_alg_register(void) {
    check(hw_inited && irq_requested, "alg_register before hw_init/irq");
    if (fail_alg_reg) return -EINVAL;
    alg_registered = 1;
    return 0;
}
static void sunxi_ss_alg_unregister(void) { check(alg_registered, "bad alg_unregister"); alg_registered = 0; }
static void sunxi_ss_sysfs_create(struct platform_device *p) { (void)p; sysfs_created = 1; }
static void sunxi_ss_sysfs_remove(struct platform_device *p) { (void)p; check(sysfs_created, "bad sysfs_remove"); sysfs_created = 0; }
static void ss_wait_idle(void) { check(hw_inited && io_mapped, "wait_idle after hw_exit"); }
'''

MAIN = r'''
int main(int argc, char **argv) {
    struct device_node node = {0};
    struct platform_device pdev = {0};
    pdev.dev.of_node = &node;
    check(argc == 2, "expected mode");
    if (!strcmp(argv[1], "normal")) {
        check(sunxi_ss_probe(&pdev) == 0, "probe failed");
        check(io_mapped && hw_inited && irq_requested && alg_registered && sysfs_created, "incomplete probe");
        check(sunxi_ss_remove(&pdev) == 0, "remove failed");
        check(!io_mapped && !hw_inited && !irq_requested && !alg_registered && !sysfs_created && !pool_live,
              "remove leaked resources");
    } else if (!strcmp(argv[1], "fail-irq-map")) {
        fail_irq_map = 1;
        check(sunxi_ss_probe(&pdev) == -EINVAL, "expected -EINVAL");
        check(!io_mapped && !hw_inited && !irq_requested && !pool_live, "leaked on irq-map fail");
    } else if (!strcmp(argv[1], "fail-hw-init")) {
        fail_hw_init = 1;
        check(sunxi_ss_probe(&pdev) == -EIO, "expected -EIO");
        check(!io_mapped && !hw_inited && !irq_requested && !pool_live, "leaked on hw-init fail");
    } else if (!strcmp(argv[1], "fail-irq-req")) {
        fail_irq_req = 1;
        check(sunxi_ss_probe(&pdev) == -EIO, "expected -EIO");
        check(!io_mapped && !hw_inited && !irq_requested && !pool_live, "leaked on irq-req fail");
    } else if (!strcmp(argv[1], "fail-alg-reg")) {
        fail_alg_reg = 1;
        check(sunxi_ss_probe(&pdev) == -EINVAL, "expected -EINVAL");
        check(!io_mapped && !hw_inited && !irq_requested && !alg_registered && !pool_live, "leaked on alg-reg fail");
    } else {
        check(0, "unknown mode");
    }
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
