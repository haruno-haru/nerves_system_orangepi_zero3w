# Native hardware diagnostics

These programs qualify native GPU execution on the Orange Pi Zero 3W before
any application library integration. They use standard EGL/GLES2 and OpenCL
APIs. A separate [Vulkan clear/copy test](VULKAN.md) uses the standard Vulkan
loader. They do not load kernel modules, change display modes or start services.

## Build

Use the existing Nerves SDK and separately extracted matching GPU userspace.
The script invokes only the cross-compiler and writes to the supplied output
directory. It does not invoke Buildroot or modify the SDK.

```sh
./examples/bringup/native/build-gpu-smoke.sh \
  /path/to/nerves-sdk \
  /path/to/vendor-gpu/root \
  /path/to/output
```

The SDK must already contain standard EGL, GLES2 and OpenCL headers. The
vendor prefix must contain its original `usr/local/lib` and `usr/lib` trees,
including symlinks. Link dependencies include libdrm, expat, X11/XCB,
xshmfence and the normal target C/C++ runtime. No proprietary headers are used.
The tests link the provided vendor EGL/GLES2 and OpenCL libraries explicitly.
The latter has SONAME `libPVROCL.so.1`; preserve that alias when staging it.

## Run on a prepared target

A matched, loaded PowerVR kernel driver, matching firmware, a render node and
all native dependencies are prerequisites. Stage diagnostics and libraries in
a separate directory and scope the library paths to the test process. For a
vendor tree extracted at `/root/gpu-vendor`, with binaries at `/root/gpu-tests`:

```sh
gpu_libs=/root/gpu-vendor/usr/local/lib:/root/gpu-vendor/usr/lib
gpu_dri=/root/gpu-vendor/usr/local/lib/dri
LD_LIBRARY_PATH="$gpu_libs" LIBGL_DRIVERS_PATH="$gpu_dri" \
  /root/gpu-tests/gpu-egl-smoke device /dev/dri/renderD128
LD_LIBRARY_PATH="$gpu_libs" /root/gpu-tests/gpu-opencl-smoke
```

Use the directory actually containing the vendor DRI driver for
`LIBGL_DRIVERS_PATH`; the example path must be checked against the extracted
package. Additional dependency directories may be appended to
`LD_LIBRARY_PATH` when they are staged outside the system root.

If the EGL device platform is unavailable, test the explicitly selected
surfaceless platform separately:

```sh
LD_LIBRARY_PATH="$gpu_libs" LIBGL_DRIVERS_PATH="$gpu_dri" \
  /root/gpu-tests/gpu-egl-smoke surfaceless
```

Device mode selects the exact render-node path through EGL device enumeration.
Surfaceless mode lets the driver choose the device; both modes require a
PowerVR renderer from Imagination and reject known software renderers. Neither
mode needs an X server or a connected monitor, although the supplied EGL
library still has X11/XCB dynamic dependencies.

The rendering test compiles and runs a fragment shader into a 64 by 64 RGBA
framebuffer. It verifies every pixel and prints four sample values:

| Pixel | Expected RGBA |
| --- | --- |
| 16,16 | 0,0,255,255 |
| 48,16 | 255,0,0,255 |
| 16,48 | 0,255,255,255 |
| 48,48 | 255,255,0,255 |

The compute test selects only an available Imagination PowerVR GPU with an
OpenCL compiler. It builds a small OpenCL 1.2 kernel, computes `3 * a + b` for
1,024 elements and checks every result against an exact quarter-integer
reference. It also prints the GPU event duration. CPU devices are refused.
These are functional checks, not performance benchmarks or API conformance tests.

A pass requires both the PASS message and exit status zero. Failures return
one, bad arguments return two and the 20-second process alarm exits 124. Output
and compiler logs are bounded. The alarm cannot force completion of an
uninterruptible kernel wait; keep the independent USB control path available
and inspect kernel logs if a driver stalls. Capture renderer/device, version,
result and exit status from every test. Hardware results are recorded separately
from compilation results.
