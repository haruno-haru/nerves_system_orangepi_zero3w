"""Host C regression tests for patch 1018 (DE352 CDC output CSC format & CSC2 output range)."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
PATCH = ROOT / "linux/patches/1018-sunxi-de-fix-cdc-ocsc-format-and-csc2-output-range.patch"
CDC_REL = "bsp/drivers/drm/sunxi_device/hardware/lowlevel_de/cdc/de_cdc.c"
CSC_REL = "bsp/drivers/drm/sunxi_device/hardware/lowlevel_de/csc/de_csc.c"


def extract_function(source, signature):
    start = source.index(signature)
    brace = source.index("{", start)
    depth = 0
    for idx in range(brace, len(source)):
        if source[idx] == "{":
            depth += 1
        elif source[idx] == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise RuntimeError(f"Unbalanced braces for {signature}")


HARNESS_PREFIX = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef int32_t s32;

enum de_format_space {
    DE_FORMAT_SPACE_RGB = 0,
    DE_FORMAT_SPACE_YUV = 1,
    DE_FORMAT_SPACE_GRAY = 2,
    DE_FORMAT_SPACE_IPT = 3,
};

enum de_eotf {
    DE_EOTF_RESERVED = 0,
    DE_EOTF_BT709 = 1,
    DE_EOTF_GAMMA22 = 4,
    DE_EOTF_SMPTE2084 = 0x10,
    DE_EOTF_ARIB_STD_B67 = 0x12,
};

enum de_color_space {
    DE_COLOR_SPACE_GBR = 0,
    DE_COLOR_SPACE_BT709 = 1,
    DE_COLOR_SPACE_BT601 = 4,
    DE_COLOR_SPACE_BT2020NC = 7,
    DE_COLOR_SPACE_BT2020C = 8,
};

enum de_color_range {
    DE_COLOR_RANGE_DEFAULT = 0,
    DE_COLOR_RANGE_0_255 = 1,
    DE_COLOR_RANGE_16_235 = 2,
};

enum { DE_SDR = 0, DE_WCG = 1, DE_HDR10 = 2, DE_HLG = 3 };
enum {
    DE_TFC_SDR2SDR = 0, DE_TFC_SDR2WCG, DE_TFC_SDR2HDR10, DE_TFC_SDR2HLG,
    DE_TFC_WCG2SDR, DE_TFC_WCG2WCG, DE_TFC_WCG2HDR10, DE_TFC_WCG2HLG,
    DE_TFC_HDR102SDR, DE_TFC_HDR102WCG, DE_TFC_HDR102HDR10, DE_TFC_HDR102HLG,
    DE_TFC_HLG2SDR, DE_TFC_HLG2WCG, DE_TFC_HLG2HDR10, DE_TFC_HLG2HLG,
    DE_TFC_INIT = 0xff
};

struct de_csc_info {
    enum de_format_space px_fmt_space;
    enum de_color_space color_space;
    enum de_color_range color_range;
    enum de_eotf eotf;
    u32 width, height;
};

#define DE_CDC_LUT_NUM 8
#define CDC_REG_BLK_CTL 0
#define CDC_REG_BLK_LUT0 1
#define DRM_ERROR(...) ((void)0)
#define DRM_DEBUG_DRIVER(...) ((void)0)

struct cdc_reg {
    union { u32 dwval; struct { u32 en:1; u32 gtm_en:1; } bits; } ctl;
    union { u32 dwval; struct { u32 cdc_width:13; u32 cdc_height:13; } bits; } cdc_size;
};

struct de_cdc_desc { bool support_csc; };
struct de_csc_handle { int tag; };
struct de_cdc_private {
    int lock;
    struct de_cdc_desc *desc;
    struct de_csc_handle *icsc;
    struct de_csc_handle *ocsc;
    u32 convert_type;
    enum de_format_space in_px_fmt_space;
    struct cdc_reg shadow;
};
struct de_cdc_handle {
    bool support_gtm;
    struct de_cdc_private *private;
};

static void mutex_lock(int *m) { (void)m; }
static void mutex_unlock(int *m) { (void)m; }
static struct cdc_reg *de35x_get_cdc_shadow_reg(struct de_cdc_private *p) { return &p->shadow; }
static void de_cdc_request_update(struct de_cdc_private *p, u32 blk, u32 d) { (void)p; (void)blk; (void)d; }
static void de35x_cdc_set_csc_coeff(struct cdc_reg *r, u32 *ic, u32 *oc) { (void)r; (void)ic; (void)oc; }
static void de35x_cdc_set_lut(struct cdc_reg *r, u32 **l) { (void)r; (void)l; }
static s32 de_cdc_enable(struct de_cdc_handle *h, u32 en) { (void)h; (void)en; return 0; }

static u32 dummy_lut[1];
static u32 *cdc_lut_ptr_r[16][DE_CDC_LUT_NUM];
static u32 *cdc_lut_ptr_y[16][DE_CDC_LUT_NUM];

static struct de_csc_info captured_icsc_in, captured_icsc_out;
static struct de_csc_info captured_ocsc_in, captured_ocsc_out;
static int icsc_calls, ocsc_calls;

static s32 de_csc_apply(struct de_csc_handle *hdl, struct de_csc_info *in_info,
                        struct de_csc_info *out_info, u32 *coeff, bool apply, bool en) {
    (void)apply; (void)en;
    if (coeff) memset(coeff, 0, 16 * sizeof(u32));
    if (hdl->tag == 1) {
        captured_icsc_in = *in_info;
        captured_icsc_out = *out_info;
        icsc_calls++;
    } else if (hdl->tag == 2) {
        captured_ocsc_in = *in_info;
        captured_ocsc_out = *out_info;
        ocsc_calls++;
    }
    return 0;
}

static const int rgb2rgb_17bit_fp[7][16];
static const int rgb2yuv_17bit_fp[12][16];
static const int yuv2rgb_17bit_fp[12][16];
"""

HARNESS_MAIN = r"""
int main(int argc, char **argv) {
    int expect_fixed = (argc > 1 && strcmp(argv[1], "fixed") == 0);

    for (int t = 0; t < 16; t++)
        for (int i = 0; i < DE_CDC_LUT_NUM; i++) {
            cdc_lut_ptr_r[t][i] = dummy_lut;
            cdc_lut_ptr_y[t][i] = dummy_lut;
        }

    struct de_cdc_desc desc = { .support_csc = true };
    struct de_csc_handle icsc = { .tag = 1 };
    struct de_csc_handle ocsc = { .tag = 2 };
    struct de_cdc_private priv = {
        .desc = &desc, .icsc = &icsc, .ocsc = &ocsc,
        .convert_type = DE_TFC_INIT, .in_px_fmt_space = 0xFF
    };
    struct de_cdc_handle hdl = { .support_gtm = true, .private = &priv };

    // Case 1: RGB BT.709 SDR -> YUV BT.2020 HDR10 (exact HDMI HDR10 primary plane path!)
    struct de_csc_info in1 = {
        .px_fmt_space = DE_FORMAT_SPACE_RGB,
        .color_space = DE_COLOR_SPACE_BT709,
        .color_range = DE_COLOR_RANGE_0_255,
        .eotf = DE_EOTF_BT709, .width = 3840, .height = 2160
    };
    struct de_csc_info out1 = {
        .px_fmt_space = DE_FORMAT_SPACE_YUV,
        .color_space = DE_COLOR_SPACE_BT2020NC,
        .color_range = DE_COLOR_RANGE_16_235,
        .eotf = DE_EOTF_SMPTE2084, .width = 3840, .height = 2160
    };
    icsc_calls = ocsc_calls = 0;
    assert(de_cdc_apply(&hdl, &in1, &out1, false) == 0);
    assert(icsc_calls == 1 && ocsc_calls == 1);

    // Case 2: RGB Full BT.2020 -> YUV Limited BT.2020 in de_csc2_coeff_calc
    struct de_csc_info csc_in = {
        .px_fmt_space = DE_FORMAT_SPACE_RGB,
        .color_space = DE_COLOR_SPACE_BT2020NC,
        .color_range = DE_COLOR_RANGE_0_255,
        .eotf = DE_EOTF_SMPTE2084
    };
    struct de_csc_info csc_out = {
        .px_fmt_space = DE_FORMAT_SPACE_YUV,
        .color_space = DE_COLOR_SPACE_BT2020NC,
        .color_range = DE_COLOR_RANGE_16_235,
        .eotf = DE_EOTF_SMPTE2084
    };
    u32 mat_sum = 0;
    const int *mats[4] = {0};
    de_csc2_coeff_calc(&csc_in, &csc_out, &mat_sum, mats);
    assert(mat_sum == 1);

    // Case 3: YUV Limited BT.2020 WCG -> RGB Full BT.709 SDR (non-HDR102SDR YUV input!)
    struct de_csc_info in3 = {
        .px_fmt_space = DE_FORMAT_SPACE_YUV,
        .color_space = DE_COLOR_SPACE_BT2020NC,
        .color_range = DE_COLOR_RANGE_16_235,
        .eotf = DE_EOTF_BT709, .width = 1920, .height = 1080
    };
    struct de_csc_info out3 = {
        .px_fmt_space = DE_FORMAT_SPACE_RGB,
        .color_space = DE_COLOR_SPACE_BT709,
        .color_range = DE_COLOR_RANGE_0_255,
        .eotf = DE_EOTF_GAMMA22, .width = 1920, .height = 1080
    };
    icsc_calls = ocsc_calls = 0;
    assert(de_cdc_apply(&hdl, &in3, &out3, false) == 0);
    assert(ocsc_calls == 1);

    // Case 4: RGB Full BT.709 SDR -> YUV Limited BT.2020 WCG (SDR2WCG RGB input!)
    struct de_csc_info in4 = {
        .px_fmt_space = DE_FORMAT_SPACE_RGB,
        .color_space = DE_COLOR_SPACE_BT709,
        .color_range = DE_COLOR_RANGE_0_255,
        .eotf = DE_EOTF_BT709, .width = 1920, .height = 1080
    };
    struct de_csc_info out4 = {
        .px_fmt_space = DE_FORMAT_SPACE_YUV,
        .color_space = DE_COLOR_SPACE_BT2020NC,
        .color_range = DE_COLOR_RANGE_16_235,
        .eotf = DE_EOTF_GAMMA22, .width = 1920, .height = 1080
    };
    struct de_csc_info ocsc_in_case3 = captured_ocsc_in;
    icsc_calls = ocsc_calls = 0;
    assert(de_cdc_apply(&hdl, &in4, &out4, false) == 0);
    assert(ocsc_calls == 1);
    struct de_csc_info ocsc_in_case4 = captured_ocsc_in;
    icsc_calls = ocsc_calls = 0;
    assert(de_cdc_apply(&hdl, &in1, &out1, false) == 0);
    assert(ocsc_calls == 1);
    struct de_csc_info ocsc_in_case1 = captured_ocsc_in;

    // Also test Limit RGB -> Limit YCbCr BT.2020 (index 11)
    struct de_csc_info csc_in_lim = csc_in;
    csc_in_lim.color_range = DE_COLOR_RANGE_16_235;
    u32 mat_sum_lim = 0;
    const int *mats_lim[4] = {0};
    de_csc2_coeff_calc(&csc_in_lim, &csc_out, &mat_sum_lim, mats_lim);
    assert(mat_sum_lim == 1);

    if (expect_fixed) {
        assert(ocsc_in_case1.px_fmt_space == DE_FORMAT_SPACE_RGB);
        assert(ocsc_in_case1.color_range == DE_COLOR_RANGE_0_255);
        assert(ocsc_in_case3.px_fmt_space == DE_FORMAT_SPACE_YUV);
        assert(ocsc_in_case4.px_fmt_space == DE_FORMAT_SPACE_RGB);
        assert(ocsc_in_case4.color_range == DE_COLOR_RANGE_0_255);
        // Full RGB (in_r=0) -> Limit YCbCr BT.2020 (out_r=1, out_m=2) => index 0*6 + 1*3 + 2 = 5
        assert(mats[0] == rgb2yuv_17bit_fp[5]);
        // Limit RGB (in_r=1) -> Limit YCbCr BT.2020 (out_r=1, out_m=2) => index 1*6 + 1*3 + 2 = 11
        assert(mats_lim[0] == rgb2yuv_17bit_fp[11]);
        printf("PASS: fixed de_cdc_apply and de_csc2_coeff_calc\n");
    } else {
        // Prove unpatched vendor source fails both bugs!
        assert(ocsc_in_case1.px_fmt_space == DE_FORMAT_SPACE_YUV);
        assert(ocsc_in_case3.px_fmt_space == DE_FORMAT_SPACE_RGB);
        assert(ocsc_in_case4.px_fmt_space == DE_FORMAT_SPACE_YUV);
        assert(mats[0] == rgb2yuv_17bit_fp[2]); // wrongly picked Full YCbCr instead of Limit!
        printf("CONFIRMED: unpatched vendor code exhibits both CDC ocsc and CSC2 out_r bugs\n");
    }
    return 0;
}
"""


@unittest.skipUnless(
    os.environ.get("ORANGEPI_DE_KERNEL_SOURCE"),
    "Set ORANGEPI_DE_KERNEL_SOURCE to vendor kernel tree before patch 1018",
)
class DeCdcCscPatchTest(unittest.TestCase):
    def run_variant(self, workdir: Path, apply_patch: bool):
        src_root = Path(os.environ["ORANGEPI_DE_KERNEL_SOURCE"]).resolve()
        for rel in (CDC_REL, CSC_REL):
            dst = workdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_root / rel, dst)
        if apply_patch:
            subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=workdir, check=True, capture_output=True)
            subprocess.run(["git", "apply", str(PATCH)], cwd=workdir, check=True, capture_output=True)

        cdc_src = (workdir / CDC_REL).read_text()
        csc_src = (workdir / CSC_REL).read_text()
        body = "\n".join([
            HARNESS_PREFIX,
            extract_function(cdc_src, "static u32 de35x_cdc_get_wcg_type("),
            extract_function(cdc_src, "static u32 de35x_cdc_get_convert_type("),
            extract_function(cdc_src, "static u32 de35x_cdc_check_bypass("),
            extract_function(cdc_src, "s32 de_cdc_apply("),
            extract_function(csc_src, "static int get_csc2_color_space_index("),
            extract_function(csc_src, "static u32 get_csc2_mod_idx("),
            extract_function(csc_src, "static int de_csc2_coeff_calc("),
            HARNESS_MAIN,
        ])
        c_file = workdir / ("test_" + ("fixed" if apply_patch else "orig") + ".c")
        exe = workdir / ("test_" + ("fixed" if apply_patch else "orig"))
        c_file.write_text(body)
        cc = shutil.which("cc") or "gcc"
        compiled = subprocess.run([cc, "-std=c11", "-Wall", str(c_file), "-o", str(exe)], capture_output=True, text=True)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        res = subprocess.run([str(exe), "fixed" if apply_patch else "orig"], check=True, capture_output=True, text=True)
        return res.stdout.strip()

    def test_unpatched_reproduces_bugs_and_patch_1018_fixes_them(self):
        with tempfile.TemporaryDirectory(prefix="zero3w-de-cdc-orig-") as td1:
            out_orig = self.run_variant(Path(td1), apply_patch=False)
            self.assertIn("CONFIRMED", out_orig)
        with tempfile.TemporaryDirectory(prefix="zero3w-de-cdc-fixed-") as td2:
            out_fixed = self.run_variant(Path(td2), apply_patch=True)
            self.assertIn("PASS", out_fixed)


if __name__ == "__main__":
    unittest.main()
