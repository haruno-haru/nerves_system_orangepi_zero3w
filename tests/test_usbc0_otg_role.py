"""Verify sunxi usbc0 otg_role store fix without a kernel build."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH_NAME = "1020-sunxi-usb-otg-role-fix-store-buffer-and-parsing.patch"
PATCH = ROOT / "linux/patches" / PATCH_NAME
TARGET_FILE = Path("bsp/drivers/usb/sunxi_usb/manager/usbc0_platform.c")
USB_DEBUG_SCRIPT = ROOT / "rootfs_overlay/usr/sbin/orangepi-usb-debug"


def extract_function(source, name):
    match = re.search(
        r"static (?:ssize_t|int|void) " + re.escape(name) + r"\([^)]*\)\n\{",
        source,
    )
    if not match:
        raise ValueError(f"Missing function: {name}")
    depth, end = 1, match.end()
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


def extract_role_enum(source_root):
    usb_dir = source_root / "bsp/drivers/usb/sunxi_usb"
    for header in sorted(usb_dir.rglob("*.h")):
        text = header.read_text(errors="replace")
        match = re.search(r"enum\s+sw_usb_role\s*\{[^}]*\}", text, re.S)
        if match:
            return match.group(0) + ";"
    raise AssertionError(f"Could not find enum sw_usb_role under {usb_dir}")


class Usbc0OtgRolePatchTest(unittest.TestCase):
    def test_patch_registered_in_series_and_manifest(self):
        series = (ROOT / "linux/patches/series").read_text().splitlines()
        self.assertIn(PATCH_NAME, series)

        manifest = json.loads((ROOT / "linux/source-manifest.json").read_text())
        entries = [p for p in manifest.get("local_patches", []) if p["name"] == PATCH_NAME]
        self.assertEqual(len(entries), 1)
        data = PATCH.read_bytes()
        self.assertEqual(entries[0]["size"], len(data))
        self.assertEqual(entries[0]["sha256"], hashlib.sha256(data).hexdigest())

    def test_patch_touches_only_usbc0_platform(self):
        text = PATCH.read_text()
        files = re.findall(r"^diff --git a/(\S+) b/\S+$", text, re.M)
        self.assertEqual(files, [str(TARGET_FILE)])

    def test_usb_debug_script_writes_only_exact_role_names(self):
        script = USB_DEBUG_SCRIPT.read_text()
        writes = re.findall(r"^\s*(.+?)\s*>\s*\"\$role\"\s*$", script, re.M)
        self.assertEqual(writes, ["printf 'null\\n'", "printf 'usb_device\\n'"])


@unittest.skipUnless(os.environ.get("ORANGEPI_USB_KERNEL_SOURCE"),
                     "Set ORANGEPI_USB_KERNEL_SOURCE to vendor sources before patch 1020")
class Usbc0OtgRoleHarnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-usbc0-test-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("Host C compiler is required")

        source_root = Path(os.environ["ORANGEPI_USB_KERNEL_SOURCE"]).resolve()
        cls.role_enum = extract_role_enum(source_root)
        src = source_root / TARGET_FILE
        cls.original = src.read_text()

        (cls.work / TARGET_FILE).parent.mkdir(parents=True)
        shutil.copyfile(src, cls.work / TARGET_FILE)
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=cls.work, check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=cls.work, check=True, capture_output=True)
        cls.patched = (cls.work / TARGET_FILE).read_text()

        cls.patched_bin = cls._compile(
            "patched",
            cls.patched,
            ["set_cc_status", "usbc0_force_role", "device_chose", "host_chose", "null_chose", "set_otg_role"],
            cast_qual=True,
        )
        cls.original_cast_qual = cls._compile_result(
            "original_cq",
            cls.original,
            ["set_cc_status", "device_chose", "host_chose", "null_chose", "set_otg_role"],
            cast_qual=True,
        )
        cls.original_bin = cls._compile(
            "original",
            cls.original,
            ["set_cc_status", "device_chose", "host_chose", "null_chose", "set_otg_role"],
            cast_qual=False,
        )

    @classmethod
    def _write_harness(cls, stem, source, fn_names):
        body = "\n\n".join(extract_function(source, name) for name in fn_names)
        c_path = cls.work / f"{stem}.c"
        c_path.write_text(MOCKS_HEAD + cls.role_enum + "\n\n" + MOCKS_TAIL + body + MAIN)
        return c_path

    @classmethod
    def _compile_result(cls, stem, source, fn_names, cast_qual):
        c_path = cls._write_harness(stem, source, fn_names)
        out = cls.work / stem
        flags = ["-std=c11", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter"]
        if cast_qual:
            flags.append("-Wcast-qual")
        return subprocess.run(
            [cls.cc, *flags, str(c_path), "-o", str(out)],
            capture_output=True, text=True,
        )

    @classmethod
    def _compile(cls, stem, source, fn_names, cast_qual):
        res = cls._compile_result(stem, source, fn_names, cast_qual)
        if res.returncode != 0:
            raise AssertionError(f"Compilation failed for {stem}:\n{res.stderr}")
        return cls.work / stem

    def test_patched_set_otg_role_and_show_abi(self):
        res = subprocess.run([str(self.patched_bin), "patched"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_original_fails_cast_qual_and_reproduces_bugs(self):
        self.assertNotEqual(self.original_cast_qual.returncode, 0)
        self.assertIn("cast", self.original_cast_qual.stderr.lower())
        res = subprocess.run([str(self.original_bin), "original"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)


MOCKS_HEAD = r'''
#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PAGE_SIZE 4096
#define POWER_SUPPLY_PROP_SCOPE 1
#define POWER_SUPPLY_SCOPE_SYSTEM 1
#define POWER_SUPPLY_SCOPE_DEVICE 2
#define USB_DETECT_TYPE_VBUS_PMU 1
#define DMSG_INFO(...) do {} while (0)
#define DMSG_ERR(...) do {} while (0)
'''

MOCKS_TAIL = r'''
struct device { int dummy; };
struct device_attribute { int dummy; };
struct power_supply { int dummy; };
union power_supply_propval { int intval; };
typedef struct { int v; } atomic_t;
struct mutex { int held; };

struct usb_port_info {
    int detect_type;
    struct power_supply *pmu_psy;
};

struct usb_cfg {
    struct mutex lock;
    struct usb_port_info port;
};

static struct usb_power_dummy { struct power_supply psy; } fake_psy;
static struct usb_cfg g_usb_cfg = {
    .lock = { 0 },
    .port = { .detect_type = USB_DETECT_TYPE_VBUS_PMU, .pmu_psy = &fake_psy.psy },
};
static atomic_t rolesw_suspend_flag;
static atomic_t thread_suspend_flag;
static atomic_t notify_suspend_flag;

static char event_log[512];
static const char *active_store_buf;
static size_t active_store_len;
static int emit_on_store;
static int emit_warn;

static void check(int cond, const char *msg) {
    if (!cond) {
        fprintf(stderr, "FAIL: %s\n", msg);
        exit(1);
    }
}

static void log_event(const char *ev) {
    if (event_log[0] != '\0')
        strcat(event_log, " ");
    strcat(event_log, ev);
}

static void mutex_lock(struct mutex *m) {
    check(!m->held, "mutex_lock called while already held");
    m->held = 1;
}

static void mutex_unlock(struct mutex *m) {
    check(m->held, "mutex_unlock called when not held");
    m->held = 0;
}

static void atomic_set(atomic_t *a, int v) { a->v = v; }
static int atomic_read(const atomic_t *a) { return a->v; }

static void hw_rmmod_usb_host(void) { check(g_usb_cfg.lock.held, "rh unlocked"); log_event("rh"); }
static void hw_rmmod_usb_device(void) { check(g_usb_cfg.lock.held, "rd unlocked"); log_event("rd"); }
static void hw_insmod_usb_host(void) { check(g_usb_cfg.lock.held, "ih unlocked"); log_event("ih"); }
static void hw_insmod_usb_device(void) { check(g_usb_cfg.lock.held, "id unlocked"); log_event("id"); }
static void usb_msg_center(struct usb_cfg *cfg) {
    check(cfg == &g_usb_cfg && g_usb_cfg.lock.held, "mc unlocked");
    log_event("mc");
}

static int power_supply_set_property(struct power_supply *psy, int prop,
                                     const union power_supply_propval *val) {
    check(psy == &fake_psy.psy && prop == POWER_SUPPLY_PROP_SCOPE, "bad psy call");
    check(g_usb_cfg.lock.held, "cc unlocked");
    if (val->intval == POWER_SUPPLY_SCOPE_SYSTEM)
        log_event("cc1");
    else if (val->intval == POWER_SUPPLY_SCOPE_DEVICE)
        log_event("cc2");
    else
        log_event("cc?");
    return 0;
}

/* Matches Linux lib/string.c sysfs_streq(). */
static inline bool sysfs_streq(const char *s1, const char *s2) {
    while (*s1 && *s1 == *s2) {
        s1++;
        s2++;
    }
    if (*s1 == *s2)
        return true;
    if (!*s1 && *s2 == '\n' && !s2[1])
        return true;
    if (*s1 == '\n' && !s1[1] && !*s2)
        return true;
    return false;
}

static int kstrtoint(const char *s, unsigned int base, int *res) {
    if (!s || !*s)
        return -EINVAL;
    if (isspace((unsigned char)s[0]))
        return -EINVAL;
    errno = 0;
    char *end = NULL;
    long v = strtol(s, &end, (int)base);
    if (end == s)
        return -EINVAL;
    if (errno == ERANGE || v < INT_MIN || v > INT_MAX)
        return -ERANGE;
    if (*end == '\n')
        end++;
    if (*end != '\0')
        return -EINVAL;
    *res = (int)v;
    return 0;
}

static int sysfs_emit(char *buf, const char *fmt, ...) {
    if (active_store_buf &&
        buf >= active_store_buf &&
        buf < active_store_buf + active_store_len) {
        emit_on_store++;
    }
    if (!buf || ((uintptr_t)buf & (PAGE_SIZE - 1))) {
        emit_warn++;
        return 0;
    }
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, PAGE_SIZE, fmt, ap);
    va_end(ap);
    return n < 0 ? 0 : (n >= PAGE_SIZE ? PAGE_SIZE - 1 : n);
}

static void reset_state(void) {
    event_log[0] = '\0';
    atomic_set(&rolesw_suspend_flag, 0);
    atomic_set(&thread_suspend_flag, 0);
    atomic_set(&notify_suspend_flag, 0);
    g_usb_cfg.lock.held = 0;
    emit_on_store = 0;
    emit_warn = 0;
    active_store_buf = NULL;
    active_store_len = 0;
}
'''

MAIN = r'''
static ssize_t run_store(const char *input) {
    struct device dev = {0};
    struct device_attribute attr = {0};
    size_t len = strlen(input);
    /* Force a deliberately non-page-aligned kmalloc-like buffer for kernfs writes. */
    char *raw = malloc(len + 16);
    check(raw != NULL, "oom");
    char *buf = (((uintptr_t)raw & (PAGE_SIZE - 1)) == 0) ? raw + 8 : raw;
    memcpy(buf, input, len + 1);
    active_store_buf = buf;
    active_store_len = len + 1;
    ssize_t rc = set_otg_role(&dev, &attr, buf, len);
    active_store_buf = NULL;
    active_store_len = 0;
    check(!g_usb_cfg.lock.held, "lock leaked after store");
    free(raw);
    return rc;
}

static int max_role_value(void) {
    int m = SW_USB_ROLE_NULL;
    if ((int)SW_USB_ROLE_HOST > m) m = SW_USB_ROLE_HOST;
    if ((int)SW_USB_ROLE_DEVICE > m) m = SW_USB_ROLE_DEVICE;
    return m;
}

static void assert_valid_store(const char *input, const char *expected_log) {
    reset_state();
    ssize_t rc = run_store(input);
    check(rc == (ssize_t)strlen(input), "expected count return");
    check(strcmp(event_log, expected_log) == 0, "unexpected event log");
    check(atomic_read(&rolesw_suspend_flag) == 1 &&
          atomic_read(&thread_suspend_flag) == 1 &&
          atomic_read(&notify_suspend_flag) == 1, "suspend flags not set");
    check(emit_on_store == 0 && emit_warn == 0, "sysfs_emit called on store");
}

static void assert_invalid_store(const char *input, ssize_t expected_rc) {
    reset_state();
    ssize_t rc = run_store(input);
    check(rc == expected_rc, "unexpected error code");
    check(event_log[0] == '\0', "side effect on invalid store");
    check(atomic_read(&rolesw_suspend_flag) == 0 &&
          atomic_read(&thread_suspend_flag) == 0 &&
          atomic_read(&notify_suspend_flag) == 0, "suspend flags changed on invalid store");
    check(emit_on_store == 0 && emit_warn == 0, "sysfs_emit called on invalid store");
}

static void assert_show_abi(ssize_t (*fn)(struct device *, struct device_attribute *, char *),
                            const char *expected_str, const char *expected_log) {
    struct device dev = {0};
    struct device_attribute attr = {0};
    void *page = NULL;
    check(posix_memalign(&page, PAGE_SIZE, PAGE_SIZE) == 0 && page != NULL, "memalign");
    memset(page, 0, PAGE_SIZE);
    reset_state();
    ssize_t rc = fn(&dev, &attr, (char *)page);
    check(rc == (ssize_t)strlen(expected_str), "show length mismatch");
    check(strcmp((char *)page, expected_str) == 0, "show string mismatch");
    check(strcmp(event_log, expected_log) == 0, "show event log mismatch");
    check(!g_usb_cfg.lock.held, "lock leaked after show");
    check(emit_on_store == 0 && emit_warn == 0, "unexpected emit warning on show");
    free(page);
}

int main(int argc, char **argv) {
    check(argc == 2, "expected mode");
    char numbuf[32];
    int highest = max_role_value();

    if (strcmp(argv[1], "patched") == 0) {
        assert_valid_store("usb_device\n", "rh rd mc id mc cc2");
        assert_valid_store("usb_device",   "rh rd mc id mc cc2");
        assert_valid_store("usb_host\n",   "rh rd mc ih mc cc1");
        assert_valid_store("null\n",       "rh rd mc");
        assert_valid_store("null",         "rh rd mc");

        snprintf(numbuf, sizeof(numbuf), "%d\n", (int)SW_USB_ROLE_NULL);
        assert_valid_store(numbuf, "rh rd mc");
        snprintf(numbuf, sizeof(numbuf), "%d\n", (int)SW_USB_ROLE_HOST);
        assert_valid_store(numbuf, "rh rd mc ih mc cc1");
        snprintf(numbuf, sizeof(numbuf), "%d\n", (int)SW_USB_ROLE_DEVICE);
        assert_valid_store(numbuf, "rh rd mc id mc cc2");

        const char *invalids[] = {
            "usb_devicex", "usb_hostname", "nullx", " usb_device",
            "USB_DEVICE", "usb_device\n\n", "\n", "bogus", "-1",
        };
        for (size_t i = 0; i < sizeof(invalids) / sizeof(invalids[0]); ++i)
            assert_invalid_store(invalids[i], -EINVAL);

        snprintf(numbuf, sizeof(numbuf), "%d\n", highest + 1);
        assert_invalid_store(numbuf, -EINVAL);
        assert_invalid_store("99999999999", -ERANGE);

        assert_show_abi(device_chose, "device_chose finished, otg disabled!\n", "rh rd mc id mc cc2");
        assert_show_abi(host_chose,   "host_chose finished, otg disabled!\n",   "rh rd mc ih mc cc1");
        assert_show_abi(null_chose,   "null_chose finished, otg disabled!\n",   "rh rd mc");
    } else if (strcmp(argv[1], "original") == 0) {
        reset_state();
        ssize_t rc = run_store("usb_device\n");
        check(rc == 11, "original usb_device rc");
        check(emit_on_store == 1 && emit_warn == 1, "original did not reproduce sysfs_emit bug");

        reset_state();
        rc = run_store("usb_devicex");
        check(rc == 11, "original did not reproduce prefix match bug");

        reset_state();
        snprintf(numbuf, sizeof(numbuf), "%d\n", highest + 1);
        rc = run_store(numbuf);
        check(rc == (ssize_t)strlen(numbuf) && strcmp(event_log, "rh rd mc") == 0,
              "original did not reproduce unknown integer null-forcing bug");
    } else {
        check(0, "unknown mode");
    }
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
