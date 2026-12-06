"""Exercise the vendor's actual CE registration functions without a kernel."""
import itertools
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1008-sunxi-ce-balance-algorithm-registration.patch"
CORE = Path("bsp/drivers/ce/sunxi_ce.c")


def function(source, name):
    match = re.search(r"static (?:int|void) " + name + r"\(void\)\n\{", source)
    if not match:
        raise ValueError(f"Missing function: {name}")
    depth, end = 1, match.end()
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


@unittest.skipUnless(os.environ.get("ORANGEPI_CE_KERNEL_SOURCE"),
                     "Set ORANGEPI_CE_KERNEL_SOURCE to vendor source before patch 1008")
class CeRegistrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-ce-registration-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")
        source = Path(os.environ["ORANGEPI_CE_KERNEL_SOURCE"]).resolve() / CORE
        cls.original = source.read_text()
        (cls.work / CORE).parent.mkdir(parents=True)
        shutil.copyfile(source, cls.work / CORE)
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=cls.work,
                       check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=cls.work,
                       check=True, capture_output=True)
        cls.patched = (cls.work / CORE).read_text()
        cls.programs = {}
        for hmac, gcm, hwrng in itertools.product((0, 1), repeat=3):
            flags = [f"-DCONFIG_AW_HWRNG_DRIVER={hwrng}"]
            if hmac:
                flags.append("-DSS_HMAC_ENABLE=1")
            if gcm:
                flags.append("-DSS_GCM_MODE_ENABLE=1")
            key = (hmac, gcm, hwrng)
            cls.programs[key] = cls.compile("patched-" + "".join(map(str, key)),
                                            cls.patched, flags)
        cls.unpatched = cls.compile("unpatched", cls.original,
                                    ["-DSS_HMAC_ENABLE=1", "-DSS_GCM_MODE_ENABLE=1",
                                     "-DCONFIG_AW_HWRNG_DRIVER=0"])

    @classmethod
    def compile(cls, stem, source, flags):
        functions = "\n".join(function(source, name) for name in
                              ("sunxi_ss_alg_register", "sunxi_ss_alg_unregister"))
        path = cls.work / (stem + ".c")
        path.write_text(MOCKS + functions + MAIN)
        binary = cls.work / stem
        subprocess.run([cls.cc, "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-Wno-unused-function", "-Wno-unused-variable", *flags,
                        str(path), "-o", str(binary)], check=True, capture_output=True)
        return binary

    def test_successful_remove_balances_every_optional_configuration(self):
        for configuration, program in self.programs.items():
            with self.subTest(configuration=configuration):
                subprocess.run([str(program), "normal"], check=True, capture_output=True)

    def test_every_registration_failure_unwinds_only_successes_in_reverse_order(self):
        for configuration, program in self.programs.items():
            with self.subTest(configuration=configuration):
                subprocess.run([str(program), "failures"], check=True, capture_output=True)

    def test_repeated_registration_removal_keeps_unrelated_algorithm(self):
        for configuration, program in self.programs.items():
            with self.subTest(configuration=configuration):
                subprocess.run([str(program), "cycles"], check=True, capture_output=True)

    def test_original_remove_leaves_gcm_registered(self):
        result = subprocess.run([str(self.unpatched), "original-remove"],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GCM remains registered", result.stderr)

    def test_original_partial_failure_leaves_earlier_algorithm_registered(self):
        result = subprocess.run([str(self.unpatched), "original-failure"],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Partial registrations remain", result.stderr)


MOCKS = r'''
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define ARRAY_SIZE(a) ((int)(sizeof(a) / sizeof((a)[0])))
#define IS_ENABLED(value) (value)
#define SS_DBG(...) do {} while (0)
#define SS_ERR(...) do {} while (0)
#define INIT_LIST_HEAD(pointer) do { *(pointer) = 0; } while (0)
#define SS_ALG_PRIORITY 260
#define THIS_MODULE ((void *)1)
typedef struct { int unused; } ss_aes_ctx_t;
static void sunxi_ss_skcipher_init(void) {}
static void sunxi_ss_skcipher_exit(void) {}
struct base { int cra_list, cra_priority, cra_ctxsize; void *cra_module; };
struct cipher { struct base base; void (*init)(void), (*exit)(void); };
struct hash { struct { struct base base; } halg; };
struct rng { struct base base; };
struct entry { struct { struct cipher skcipher; struct hash hash; struct rng rng; } alg; };
static struct entry sunxi_ss_algs[3], sunxi_ss_algs_hmac_hash[2];
static struct entry sunxi_ss_algs_rng[2], sunxi_ss_algs_hash[3];
static struct { struct base base; } sunxi_aes_gcm_alg;
static int unrelated, device;
static void *ss_dev = &device;
static void *live[32], *history[32], *removed[32];
static int live_count, history_count, removed_count, calls, fail_at, hwrng_live;

static void check(int condition, const char *message) {
    if (!condition) { fprintf(stderr, "%s\n", message); exit(1); }
}
static int register_alg(void *pointer) {
    ++calls;
    if (calls == fail_at)
        return -1000 - calls;
    for (int i = 0; i < live_count; ++i)
        check(live[i] != pointer, "Duplicate registration");
    check(live_count < ARRAY_SIZE(live), "Registry capacity");
    live[live_count++] = pointer;
    history[history_count++] = pointer;
    return 0;
}
static void unregister_alg(void *pointer) {
    check(pointer != &unrelated, "Removed unrelated algorithm");
    int i;
    for (i = 0; i < live_count && live[i] != pointer; ++i) {}
    check(i < live_count, "Unregistered failed or already removed algorithm");
    memmove(live + i, live + i + 1, (live_count - i - 1) * sizeof(*live));
    --live_count;
    removed[removed_count++] = pointer;
}
#define crypto_register_skcipher(a) register_alg(a)
#define crypto_register_ahash(a) register_alg(a)
#define crypto_register_rng(a) register_alg(a)
#define crypto_register_aead(a) register_alg(a)
#define crypto_unregister_skcipher(a) unregister_alg(a)
#define crypto_unregister_ahash(a) unregister_alg(a)
#define crypto_unregister_rng(a) unregister_alg(a)
#define crypto_unregister_aead(a) unregister_alg(a)
static void sunxi_ss_hmac_ahash_alg_init(void *alg) { (void)alg; }
static int sunxi_register_hwrng(void *dev) {
    check(dev == ss_dev, "Wrong hwrng device");
    if (++calls == fail_at)
        return -1000 - calls;
    hwrng_live = calls;
    return 0;
}
'''

MAIN = r'''
static void reset(int fail) {
    check(live_count == 0 || (live_count == 1 && live[0] == &unrelated),
          "Previous lifecycle leaked registrations");
    live[0] = &unrelated;
    live_count = 1;
    history_count = removed_count = calls = hwrng_live = 0;
    fail_at = fail;
}
static void balanced(void) {
    check(live_count == 1 && live[0] == &unrelated, "Partial registrations remain");
    check(removed_count == history_count, "Missing unregister call");
    for (int i = 0; i < removed_count; ++i)
        check(removed[i] == history[history_count - i - 1], "Wrong unwind order");
}
static int success(void) {
    check(sunxi_ss_alg_register() == 0, "Registration failed unexpectedly");
#if IS_ENABLED(CONFIG_AW_HWRNG_DRIVER)
    check(hwrng_live == calls, "hwrng registered before a fallible crypto registration");
#endif
    int total = calls;
    sunxi_ss_alg_unregister();
    balanced();
    /* The managed hwrng is released separately by the platform devres core. */
    hwrng_live = 0;
    return total;
}
int main(int argc, char **argv) {
    check(argc == 2, "Expected test mode");
    reset(0);
    if (!strcmp(argv[1], "original-remove")) {
        check(sunxi_ss_alg_register() == 0, "Original registration failed");
        sunxi_ss_alg_unregister();
        check(!(live_count == 2 && live[1] == &sunxi_aes_gcm_alg),
              "GCM remains registered");
        return 0;
    }
    if (!strcmp(argv[1], "original-failure")) {
        fail_at = 2;
        check(sunxi_ss_alg_register() == -1002, "Wrong error propagation");
        balanced();
        return 0;
    }
    int total = success();
    if (!strcmp(argv[1], "failures")) {
        for (int n = 1; n <= total; ++n) {
            reset(n);
            check(sunxi_ss_alg_register() == -1000 - n, "Wrong error propagation");
            check(calls == n, "Registration continued after failure");
            check(!hwrng_live, "hwrng left active on error");
            balanced();
        }
    } else if (!strcmp(argv[1], "cycles")) {
        for (int i = 0; i < 32; ++i) { reset(0); success(); }
    } else {
        check(!strcmp(argv[1], "normal"), "Unknown test mode");
    }
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
