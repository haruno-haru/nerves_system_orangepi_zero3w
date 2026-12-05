import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HEADERS = os.environ.get("VULKAN_HEADERS")
MOCK = r"""
#include <vulkan/vk_icd.h>
#include <string.h>
static int negotiated;
static VkResult enumerate(uint32_t *version) {
    if (!negotiated) return VK_ERROR_INITIALIZATION_FAILED;
    if (MODE == 2) return VK_ERROR_OUT_OF_HOST_MEMORY;
    *version = MODE == 7 ? VK_MAKE_API_VERSION(1, 1, 3, 277) :
               MODE == 9 ? 0 : VK_MAKE_API_VERSION(0, 1, 3, 277);
    return VK_SUCCESS;
}
static VkResult negotiate(uint32_t *version) {
    if (*version != 7) return VK_ERROR_INCOMPATIBLE_DRIVER;
    if (MODE == 5) return VK_ERROR_INCOMPATIBLE_DRIVER;
    *version = MODE == 6 ? 8 : 7;
    negotiated = 1;
    return VK_SUCCESS;
}
#if MODE != 3 && MODE != 4
VKAPI_ATTR VkResult VKAPI_CALL vk_icdNegotiateLoaderICDInterfaceVersion(uint32_t *v) {
    return negotiate(v);
}
#endif
#if MODE != 8
VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL vk_icdGetInstanceProcAddr(VkInstance instance, const char *name) {
    if (instance != VK_NULL_HANDLE) return NULL;
    if (!strcmp(name, "vk_icdNegotiateLoaderICDInterfaceVersion"))
        return MODE == 3 ? (PFN_vkVoidFunction)negotiate : NULL;
    if (!strcmp(name, "vkEnumerateInstanceVersion"))
        return MODE == 1 || MODE == 4 ? NULL : (PFN_vkVoidFunction)enumerate;
    return NULL;
}
#endif
"""


@unittest.skipUnless(sys.platform.startswith("linux") and HEADERS,
                     "requires Linux and VULKAN_HEADERS pointing to a Vulkan include root")
class VulkanVersionTest(unittest.TestCase):
    def test_direct_driver_contract(self):
        compiler = os.environ.get("CC", "cc")
        with tempfile.TemporaryDirectory(prefix="vulkan-version-test-") as temporary:
            root = Path(temporary)
            executable = root / "gpu-vulkan-version"
            common = [compiler, "-std=c11", "-idirafter", HEADERS]
            subprocess.run(common + ["-Wall", "-Wextra", "-Werror",
                str(ROOT / "examples/bringup/native/gpu-vulkan-version.c"),
                "-o", str(executable), "-ldl"], check=True, capture_output=True)
            mock = root / "driver.c"
            mock.write_text(MOCK)
            for mode, expected_status, expected_text in [
                (0, 0, "driver-instance-api=1.3.277 source=driver-query"),
                (1, 0, "driver-instance-api=1.0.0 source=absent-entrypoint-default"),
                (2, 1, "driver vkEnumerateInstanceVersion returned"),
                (3, 0, "driver-instance-api=1.3.277 source=driver-query"),
                (4, 0, "driver-instance-api=1.0.0 source=absent-entrypoint-default"),
                (5, 1, "interface negotiation result="),
                (6, 1, "interface negotiation result="),
                (7, 1, "unsupported instance API encoding"),
                (8, 1, "missing driver vk_icdGetInstanceProcAddr"),
                (9, 1, "unsupported instance API encoding"),
            ]:
                with self.subTest(mode=mode):
                    directory = root / str(mode)
                    directory.mkdir()
                    library = directory / "libVK_IMG.so.1"
                    subprocess.run(common + ["-shared", "-fPIC", f"-DMODE={mode}",
                        str(mock), "-o", str(library)], check=True, capture_output=True)
                    result = subprocess.run([str(executable), str(library)],
                        text=True, capture_output=True, timeout=12)
                    self.assertEqual(result.returncode, expected_status, result.stderr)
                    self.assertIn(expected_text, result.stdout + result.stderr)
            result = subprocess.run([str(executable), "/usr/lib/libvulkan.so.1"],
                                    text=True, capture_output=True, timeout=2)
            self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
