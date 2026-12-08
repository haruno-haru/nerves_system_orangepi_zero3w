"""Verify G2D probe/remove/exit lifecycle avoids dangling dma_mask pointers and leaks."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
PATCH_1017 = ROOT / "linux/patches/1017-sunxi-g2d-fix-unload-dangling-dma-mask-and-cleanup.patch"
G2D = Path("bsp/drivers/g2d/g2d_rcq/g2d.c")


@unittest.skipUnless(os.environ.get("ORANGEPI_G2D_KERNEL_SOURCE"),
                     "Set ORANGEPI_G2D_KERNEL_SOURCE to G2D source before patch 1017")
class G2dLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="zero3w-g2d-lifecycle-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.work = Path(cls.tmp.name)
        src = Path(os.environ["ORANGEPI_G2D_KERNEL_SOURCE"]).resolve() / G2D
        (cls.work / G2D).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, cls.work / G2D)
        cls.orig = (cls.work / G2D).read_text()
        subprocess.run(["git", "apply", "--check", str(PATCH_1017)], cwd=cls.work, check=True, capture_output=True)
        subprocess.run(["git", "apply", str(PATCH_1017)], cwd=cls.work, check=True, capture_output=True)
        cls.patched = (cls.work / G2D).read_text()

    def test_removes_module_static_dma_mask_and_balances_cleanup(self):
        self.assertIn("sunxi_g2d_dma_mask", self.orig)
        self.assertNotIn("sunxi_g2d_dma_mask", self.patched)
        self.assertIn("dma_set_mask_and_coherent(dmabuf_dev, DMA_BIT_MASK(32))", self.patched)
        self.assertIn("values_of_power_domain_names[PM_ARRAY_SIZE] = { NULL };", self.patched)
        self.assertIn("irq_dispose_mapping(para.irq);", self.patched)
        self.assertIn("iounmap(para.io);", self.patched)
        self.assertIn("unregister_chrdev_region(devid, 1);", self.patched)


if __name__ == "__main__":
    unittest.main()
