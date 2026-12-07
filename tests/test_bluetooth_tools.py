"""Host regression checks for the local BlueZ diagnostic fixes."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "package/orangepi-bluetooth"
SOURCES = ("src/shared/shell.c", "monitor/control.c", "client/mgmt.c",
           "src/shared/util.c")


def function(source, declaration):
    start = source.index(declaration)
    end = source.index("{", start) + 1
    depth = 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


class BluetoothPatchIntegrationTest(unittest.TestCase):
    def test_patch_hashes_and_append_only_make_integration(self):
        expected = {}
        for line in (PACKAGE / "bluez5_utils.hash").read_text().splitlines():
            if not line or line.startswith("#"):
                continue
            algorithm, digest, name = line.split()
            self.assertEqual(algorithm, "sha256")
            expected[name] = digest
        patches = sorted(PACKAGE.glob("*.patch"))
        self.assertEqual(set(expected), {p.name for p in patches})
        for patch in patches:
            self.assertEqual(hashlib.sha256(patch.read_bytes()).hexdigest(),
                             expected[patch.name], patch.name)
        with tempfile.TemporaryDirectory(prefix="zero3w-bluez-make-test-") as directory:
            makefile = Path(directory) / "Makefile"
            makefile.write_text(
                "NERVES_DEFCONFIG_DIR := " + str(ROOT) + "\n"
                "BLUEZ5_UTILS_PATCH := upstream.patch\n"
                "BLUEZ5_UTILS_HASH_FILES := upstream.hash\n"
                "include " + str(PACKAGE / "orangepi-bluetooth.mk") + "\n"
                "$(info PATCH=$(BLUEZ5_UTILS_PATCH))\n"
                "$(info HASH=$(BLUEZ5_UTILS_HASH_FILES))\n"
                "all: ; @:\n")
            result = subprocess.run(["make", "--no-print-directory", "-f", str(makefile)],
                                    check=True, capture_output=True, text=True)
        lines = dict(line.split("=", 1) for line in result.stdout.splitlines())
        self.assertEqual(lines["PATCH"].split(), ["upstream.patch"] +
                         ["file+file://" + str(p) for p in patches])
        self.assertEqual(lines["HASH"].split(), ["upstream.hash",
                         str(PACKAGE / "bluez5_utils.hash")])


@unittest.skipUnless(os.environ.get("ORANGEPI_BUILDROOT_SOURCE"),
                     "Set ORANGEPI_BUILDROOT_SOURCE to test the actual download backend")
class BluetoothBuildrootDownloadTest(unittest.TestCase):
    def setUp(self):
        self.buildroot = Path(os.environ["ORANGEPI_BUILDROOT_SOURCE"]).resolve()
        self.temporary = tempfile.TemporaryDirectory(prefix="zero3w-bluez-download-")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        for name in ("build", "dl", "old-dl"):
            (self.work / name).mkdir()
        self.network_marker = self.work / "unexpected-network-backend"
        self.wget = self.work / "reject-wget"
        self.wget.write_text('#!/bin/sh\ntouch "$NETWORK_MARKER"\nexit 77\n')
        self.wget.chmod(0o755)

    def configured_uris(self, bare=False):
        makefile = self.work / "Makefile"
        makefile.write_text(
            "qstrip = $(strip $(subst \",,$(1)))\n"
            "DL_DIR := " + str(self.work / "dl") + "\n"
            "BR2_PRIMARY_SITE :=\nBR2_PRIMARY_SITE_ONLY :=\nBR2_BACKUP_SITE :=\n"
            "NERVES_DEFCONFIG_DIR := " + str(ROOT) + "\n"
            "include " + str(PACKAGE / "orangepi-bluetooth.mk") + "\n" +
            ("BLUEZ5_UTILS_PATCH := $(subst file+file://,file://,$(BLUEZ5_UTILS_PATCH))\n"
             if bare else "") +
            "include " + str(self.buildroot / "package/pkg-download.mk") + "\n"
            "$(foreach p,$(BLUEZ5_UTILS_PATCH),$(info URI=$(call DOWNLOAD_URIS,$(p),BLUEZ5_UTILS)))\n"
            "all: ; @:\n")
        result = subprocess.run(["make", "--no-print-directory", "-f", str(makefile)],
                                check=True, capture_output=True, text=True)
        return [line.removeprefix("URI=").strip() for line in result.stdout.splitlines()
                if line.startswith("URI=")]

    def download(self, patch, uri, local_hash=None):
        output = self.work / "dl" / patch.name
        env = dict(os.environ, BUILD_DIR=str(self.work / "build"), LOCALFILES="cp",
                   WGET=str(self.wget), NETWORK_MARKER=str(self.network_marker),
                   BR2_DOWNLOAD_FORCE_CHECK_HASHES="y")
        result = subprocess.run([
            str(self.buildroot / "support/download/dl-wrapper"),
            "-c", "5.86", "-d", str(self.work / "dl"),
            "-D", str(self.work / "old-dl"), "-f", patch.name,
            "-n", "bluez-5.86", "-N", "bluez5_utils", "-o", str(output),
            "-H", str(self.buildroot / "package/bluez5_utils/bluez5_utils.hash"),
            "-H", str(local_hash or PACKAGE / "bluez5_utils.hash"), "-u", uri
        ], cwd=self.buildroot, env=env, capture_output=True, text=True)
        return result, output

    def test_actual_backend_copies_and_checks_all_patches(self):
        patches = sorted(PACKAGE.glob("*.patch"))
        uris = self.configured_uris()
        self.assertEqual(len(uris), len(patches))
        for patch, uri in zip(patches, uris):
            result, output = self.download(patch, uri)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(output.read_bytes(), patch.read_bytes())
        self.assertFalse(self.network_marker.exists())

    def test_original_bare_file_uri_reaches_wrong_backend(self):
        patch = sorted(PACKAGE.glob("*.patch"))[0]
        result, output = self.download(patch, self.configured_uris(bare=True)[0])
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.network_marker.exists())
        self.assertFalse(output.exists())

    def test_actual_backend_rejects_wrong_hash(self):
        patch = sorted(PACKAGE.glob("*.patch"))[0]
        wrong_hash = self.work / "wrong.hash"
        wrong_hash.write_text("sha256  " + "0" * 64 + "  " + patch.name + "\n")
        result, output = self.download(patch, self.configured_uris()[0], wrong_hash)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())
        self.assertFalse(self.network_marker.exists())


@unittest.skipUnless(os.environ.get("ORANGEPI_BLUEZ_SOURCE"),
                     "Set ORANGEPI_BLUEZ_SOURCE to unpatched BlueZ 5.86 sources")
class BluetoothToolsSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(os.environ["ORANGEPI_BLUEZ_SOURCE"]).resolve()
        cls.temporary = tempfile.TemporaryDirectory(prefix="zero3w-bluez-source-test-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("A host C compiler is required")
        for name in SOURCES:
            (cls.work / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cls.source / name, cls.work / name)
        for patch in sorted(PACKAGE.glob("*.patch")):
            subprocess.run(["git", "apply", "--check", str(patch)], cwd=cls.work,
                           check=True, capture_output=True)
            subprocess.run(["git", "apply", str(patch)], cwd=cls.work,
                           check=True, capture_output=True)

    def compile_function(self, stem, source, declaration, mocks, main):
        path = self.work / (stem + ".c")
        path.write_text(mocks + function(source, declaration) + main)
        binary = self.work / stem
        subprocess.run([self.cc, "-std=c11", "-Wall", "-Werror", str(path),
                        "-o", str(binary)], check=True, capture_output=True)
        return binary

    def test_printf_with_and_without_input_in_both_modes(self):
        source = (self.work / SOURCES[0]).read_text()
        binary = self.compile_function("shell", source, "void bt_shell_printf(",
                                       SHELL_MOCKS, SHELL_MAIN)
        for mode, inputs, expected in ((1, 0, "result 42\n"), (1, 1, "result 42\n"),
                                       (0, 0, ""), (0, 1, "result 42\n")):
            with self.subTest(mode=mode, inputs=inputs):
                result = subprocess.run([str(binary), str(mode), str(inputs)],
                                        check=True, capture_output=True, text=True)
                self.assertEqual(result.stdout, expected)

    def test_filter_accepts_global_and_exact_full_width_index(self):
        source = (self.work / SOURCES[1]).read_text()
        binary = self.compile_function("filter", source, "static void attach_index_filter(",
                                       FILTER_MOCKS, FILTER_MAIN)
        indexes = (0, 1, 255, 256, 257, 65534)
        for selected in indexes:
            for packet in (*indexes, 65535):
                with self.subTest(selected=selected, packet=packet):
                    result = subprocess.run([str(binary), str(selected), str(packet)],
                                            check=True, capture_output=True, text=True)
                    self.assertEqual(result.stdout.strip(),
                                     str(int(packet in (selected, 65535))))

    @unittest.skipUnless(sys.platform == "linux", "Target CLI uses Linux wordexp semantics")
    def test_phy_menu_dispatches_all_fifteen_tokens_and_retains_argument_bound(self):
        shell = (self.work / "src/shared/shell.c").read_text()
        util = (self.work / "src/shared/util.c").read_text()

        def compile_phy(stem, mgmt):
            table_start = mgmt.index("static const char *phys_str[] =")
            table_end = mgmt.index("\n};", table_start) + 3
            menu_start = mgmt.index('\t{ "phy",\t\t"[LE1MTX]')
            menu_end = mgmt.index('\n\t{ "wbs",', menu_start)
            menu = mgmt[menu_start:menu_end].strip().removesuffix(",")
            source = (
                PHY_MOCKS +
                function(util, "char *strdelimit(") +
                function(util, "int strsuffix(") +
                mgmt[table_start:table_end] +
                function(mgmt, "static bool str2phy(") +
                function(mgmt, "static void cmd_phy(") +
                function(shell, "static int parse_args(") +
                function(shell, "static int cmd_exec(") +
                "\nstatic const struct bt_shell_menu_entry phy_entry = " + menu + ";\n" +
                PHY_MAIN)
            path = self.work / (stem + ".c")
            path.write_text(source)
            binary = self.work / stem
            compiled = subprocess.run([self.cc, "-std=c11", "-Wall", str(path),
                                       "-o", str(binary)], capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            return binary

        original = compile_phy("phy-original", (self.source / "client/mgmt.c").read_text())
        fixed = compile_phy("phy-fixed", (self.work / "client/mgmt.c").read_text())
        tokens = (
            "BR1M1SLOT BR1M3SLOT BR1M5SLOT EDR2M1SLOT EDR2M3SLOT EDR2M5SLOT "
            "EDR3M1SLOT EDR3M3SLOT EDR3M5SLOT LE1MTX LE1MRX LE2MTX LE2MRX "
            "LECODEDTX LECODEDRX").split()

        def run(binary, arguments):
            result = subprocess.run([str(binary), *arguments], check=True,
                                    capture_output=True, text=True)
            return tuple(map(int, result.stdout.strip().split()))

        self.assertEqual(run(original, tokens[:13]), (0, 1, 0, 0x1fff))
        self.assertEqual(run(original, tokens), (-22, 0, 0, 0))
        self.assertEqual(run(fixed, []), (0, 0, 1, 0))
        self.assertEqual(run(fixed, tokens[:11]), (0, 1, 0, 0x7ff))
        self.assertEqual(run(fixed, tokens[:14]), (0, 1, 0, 0x3fff))
        self.assertEqual(run(fixed, tokens), (0, 1, 0, 0x7fff))
        self.assertEqual(run(fixed, sorted(tokens)), (0, 1, 0, 0x7fff))
        self.assertEqual(run(fixed, tokens + [tokens[0]]), (-22, 0, 0, 0))


SHELL_MOCKS = r'''
#include <assert.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { MODE_INTERACTIVE, MODE_NON_INTERACTIVE };
static struct { int mode; void *inputs; bool saved_prompt, monitor; char *name; } data;
static int rl_point, rl_end, readline_calls;
#define queue_isempty(q) (!(q))
#define RL_STATE_DONE 1
#define RL_ISSTATE(s) 1
#define rl_copy_text(a, b) ((void)(a), (void)(b), (char *)0)
#define rl_save_prompt() ((void)readline_calls++)
#define rl_clear_visible_line() ((void)readline_calls++)
#define rl_reset_line_state() ((void)readline_calls++)
#define rl_restore_prompt() ((void)readline_calls++)
#define rl_replace_line(line, clear) ((void)(line), (void)(clear), (void)readline_calls++)
#define rl_redisplay() ((void)readline_calls++)
#define LOG_INFO 6
#define bt_log_vprintf(...) ((void)0)
'''

SHELL_MAIN = r'''
int main(int argc, char **argv)
{
    assert(argc == 3);
    data.mode = atoi(argv[1]);
    data.inputs = (void *)(uintptr_t)atoi(argv[2]);
    bt_shell_printf("result %d\n", 42);
    assert(readline_calls == 0);
    return 0;
}
'''

FILTER_MOCKS = r'''
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
struct mgmt_hdr { uint16_t opcode, index, len; };
struct sock_filter { uint16_t code; uint8_t jt, jf; uint32_t k; };
struct sock_fprog { unsigned short len; struct sock_filter *filter; };
#define BPF_LD 0x00
#define BPF_H 0x08
#define BPF_B 0x10
#define BPF_ABS 0x20
#define BPF_JMP 0x05
#define BPF_JEQ 0x10
#define BPF_K 0x00
#define BPF_RET 0x06
#define BPF_STMT(code, k) { (unsigned short)(code), 0, 0, k }
#define BPF_JUMP(code, k, jt, jf) { (unsigned short)(code), jt, jf, k }
#define HCI_DEV_NONE 0xffff
#define SOL_SOCKET 1
#define SO_ATTACH_FILTER 26
#define bswap_16(value) __builtin_bswap16(value)
static uint16_t packet_index;
static int setsockopt(int fd, int level, int opt, const void *value, size_t size)
{
    const struct sock_fprog *p = value;
    uint8_t packet[6] = {0, 0, packet_index & 255, packet_index >> 8, 0, 0};
    uint32_t accumulator = 0;
    (void)fd;
    assert(level == SOL_SOCKET && opt == SO_ATTACH_FILTER && size == sizeof(*p));
    for (unsigned pc = 0; pc < p->len; pc++) {
        const struct sock_filter *i = &p->filter[pc];
        switch (i->code) {
        case BPF_LD + BPF_B + BPF_ABS:
            assert(i->k < sizeof(packet));
            accumulator = packet[i->k];
            break;
        case BPF_LD + BPF_H + BPF_ABS:
            assert(i->k + 1 < sizeof(packet));
            accumulator = ((uint16_t)packet[i->k] << 8) | packet[i->k + 1];
            break;
        case BPF_JMP + BPF_JEQ + BPF_K:
            pc += accumulator == i->k ? i->jt : i->jf;
            break;
        case BPF_RET + BPF_K:
            printf("%d\n", i->k != 0);
            return 0;
        default: assert(0);
        }
    }
    assert(0);
    return -1;
}
'''

FILTER_MAIN = r'''
int main(int argc, char **argv)
{
    assert(argc == 3);
    uint16_t selected = (uint16_t)strtoul(argv[1], NULL, 10);
    packet_index = (uint16_t)strtoul(argv[2], NULL, 10);
    attach_index_filter(0, selected);
    return 0;
}
'''

PHY_MOCKS = r'''
#define _GNU_SOURCE
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <wordexp.h>
struct bt_shell_menu_entry {
    const char *cmd, *arg;
    void (*func)(int, char **);
    const char *desc;
};
static struct { const struct bt_shell_menu_entry *exec; } data;
struct mgmt_cp_set_phy_confguration { uint32_t selected_phys; };
static void *mgmt;
static int mgmt_index, sends, queries;
static uint32_t sent_mask;
#define NELEM(array) (sizeof(array) / sizeof((array)[0]))
#define MGMT_INDEX_NONE 0xffff
#define MGMT_OP_SET_PHY_CONFIGURATION 0x0045
#define cpu_to_le32(value) (value)
#define CMD_LENGTH 25
#define COLOR_HIGHLIGHT ""
#define COLOR_OFF ""
#define print_text(...) ((void)0)
#define error(...) ((void)0)
#define mgmt_opstr(op) "Set PHY Configuration"
static void get_phy(void) { queries++; }
static void bt_shell_noninteractive_quit(int status) { (void)status; }
static void set_phy_rsp(uint8_t status, uint16_t len, const void *param, void *data) {}
static unsigned int mgmt_send(void *instance, uint16_t op, uint16_t index,
    uint16_t len, const void *param,
    void (*callback)(uint8_t, uint16_t, const void *, void *),
    void *user_data, void *destroy) {
    if (op != MGMT_OP_SET_PHY_CONFIGURATION || index != 0 ||
        len != sizeof(struct mgmt_cp_set_phy_confguration)) abort();
    sent_mask = ((const struct mgmt_cp_set_phy_confguration *)param)->selected_phys;
    sends++;
    return 1;
}
'''

PHY_MAIN = r'''
int main(int argc, char **argv)
{
    int result = cmd_exec(&phy_entry, argc, argv);
    printf("%d %d %d %u\n", result, sends, queries, sent_mask);
    return 0;
}
'''
