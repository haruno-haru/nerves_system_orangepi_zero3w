# Local PowerVR runtime

This native Buildroot package supplies the Orange Pi A733 PowerVR
24.2.6603887 userspace and firmware for BVNC 36.56.104.183. It requires the
matching source-built `pvrsrvkm` module. Device discovery, rendering, OpenCL
and Vulkan workloads must be validated separately.

Import the pinned archive without installing anything on the host:

```sh
python3 scripts/import-powervr-assets.py
# Or reuse the exact archive already downloaded:
python3 scripts/import-powervr-assets.py --deb /absolute/path/vendor.deb
python3 scripts/import-powervr-assets.py --check
```

The importer verifies the complete archive SHA256, each selected file/link,
AArch64 library headers and generated metadata. It writes atomically to the
ignored `.local-powervr-assets`; an existing directory must already verify.
It never executes package maintainer scripts or extracts arbitrary archive
paths. `manifest.json` pins the vendor revision, archive, payload and the MIT
GBM header from Mesa 24.0.1. `SHA256SUMS` and `PROVENANCE.json` accompany the
local assets. Add this asset directory to the Nerves system checksum.

Enable `BR2_PACKAGE_ORANGEPI_POWERVR=y`. This supplies the `libegl`, `libgles`,
`libgbm` and `libopencl` virtual implementations and selects:

- `mesa3d-headers` for EGL/GLES/KHR headers, plus the pinned `gbm.h`.
- `opencl-icd-loader` and `opencl-headers`. The standard loader owns
  `libOpenCL.so`; the vendor OpenCL aliases are intentionally excluded.
- `libdrm`, `libudev`, expat, zlib, libX11/libxcb and libxshmfence. If no libudev
  implementation is selected, the package selects daemonless `libudev-zero`.
- Xorg client-library availability (`XORG7`), without selecting an X server.

The target must be AArch64 with glibc, C++, threads, dynamic libraries and
32-bit atomic synchronization. Mesa runtime is incompatible with this provider;
Mesa's header-only package is used instead. GBM DMA-BUF and modifier-plane-count
feature flags reflect inspected exports of the actual vendor library.

## Runtime layout

`rootfs/` inside the imported assets is a staging tree ready for target install;
`staging/` adds development headers and pkg-config files for cross-compilation.

| Target path | Contents |
| --- | --- |
| `/usr/lib` | Vendor EGL/GLES/GBM/glapi, PowerVR DDK support, OpenCL and Vulkan ICD libraries |
| `/usr/lib/dri` | Only `pvr_dri.so` and `sunxi-drm_dri.so` |
| `/usr/local/lib/dri` | Relative symlink to `/usr/lib/dri`, preserving the compiled driver search path |
| `/lib/firmware` | `rgx.fw.36.56.104.183` and `rgx.sh.36.56.104.183` |
| `/etc/OpenCL/vendors/powervr.icd` | `libPVROCL.so.1`, resolved by the standard OpenCL loader |
| `/usr/share/vulkan/icd.d/powervr.json` | `libVK_IMG.so.1` registration |

No Xorg server/modules, swrast alias, or vendor `libOpenCL.so` are installed.
The vendor `vulkan.pc` names a loader absent from its archive and is excluded;
select `BR2_PACKAGE_VULKAN_LOADER=y` when applications need that loader and
its headers/pkg-config metadata. The generated ICD advertises Vulkan 1.3.277,
matching the direct driver instance-version query after ICD interface 7
negotiation on this board. The separate Vulkan 1.0 clear/copy diagnostic passed
all 8192 readback bytes on the PowerVR GPU. These results do not establish
Vulkan 1.3 feature coverage or conformance.

Temporary runtime bundles may use `LD_LIBRARY_PATH` pointing at their `usr/lib`.
The DRI directory is compiled as `/usr/local/lib/dri`; a relocated diagnostic
bundle must set `LIBGL_DRIVERS_PATH` to its `usr/lib/dri`. Likewise point OpenCL
and Vulkan loader discovery at the bundle's ICD files. The normal installed
root needs none of these relocation overrides. Verify ELF dependency/symbol
closure against the actual target before loading the libraries.

## Distribution

The vendor Debian archive contains no license file or redistribution grant.
Its `Section: free` field is not treated as permission. The package declares
unknown vendor licensing and `REDISTRIBUTE = NO`; the local import remains
separate from tracked source. The independently pinned GBM header retains its
MIT copyright/license notice. No vendor binary is tracked or published.
