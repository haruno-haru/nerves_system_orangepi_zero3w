# Vulkan hardware clear/copy diagnostic

`gpu-vulkan-smoke` uses Vulkan 1.0 with the standard loader and the matching
PowerVR ICD. It selects exactly one integrated/discrete PowerVR GPU and rejects
CPU/software devices. No window system, monitor, shader compiler or shader
binary is needed.

Build with an already prepared SDK containing Vulkan headers and libvulkan:

```sh
./examples/bringup/native/build-vulkan-smoke.sh /path/to/nerves-sdk /path/to/output
```

The script invokes the cross-compiler directly with warnings as errors. It does
not run Buildroot or modify the SDK. Runtime requires the matching loaded
PowerVR driver, firmware, ICD and all native library dependencies. For an
installed system, run the staged executable directly. For a separate runtime
bundle, scope loader discovery and library paths to that process, for example:

```sh
gpu_root=/root/gpu-vendor
LD_LIBRARY_PATH="$gpu_root/usr/lib:$gpu_root/usr/local/lib" \
VK_DRIVER_FILES="$gpu_root/usr/share/vulkan/icd.d/powervr.json" \
  /root/gpu-tests/gpu-vulkan-smoke
```

Use the actual bundle layout and retain its library symlinks. The SDK's loader
supports VK_DRIVER_FILES. The normal installed root needs no relocation
override. Restrict discovery to the reviewed PowerVR ICD when other ICDs are
also installed.

The test creates a 32x32 RGBA8 image with two array layers, clears layer 0 to
opaque red and layer 1 to transparent cyan, and copies both to a host-visible
buffer. The buffer starts with a sentinel value. Explicit image/buffer barriers,
queue submission, a fence and noncoherent-memory flush/invalidation establish
the GPU-to-host readback sequence. It checks every byte:

| Layer | Expected RGBA per pixel |
| --- | --- |
| 0 | 255,0,0,255 |
| 1 | 0,255,255,0 |

A pass requires hardware device metadata, the PASS line verifying all 8192
bytes, and exit status zero. The fence wait is limited to five seconds; the
process alarm is 20 seconds. A fence failure exits without destroying objects
that might still be in flight; normal completion releases all allocations and
objects. The usual kernel-wait limitation described in README.md still applies.

Capture stdout/stderr, exit status and concurrent kernel errors. This qualifies
Vulkan device creation, queue execution, image clear/copy and host readback.
Shader execution, display scanout, performance and Vulkan conformance remain
separate tests. The EGL/OpenCL diagnostics cover other GPU execution paths.

## Direct ICD instance-version query

Build the separate query with `build-vulkan-version.sh SDK_DIRECTORY
OUTPUT_DIRECTORY`, then run it against the actual PowerVR library:

```sh
/root/gpu-tests/gpu-vulkan-version /usr/lib/libVK_IMG.so.1
```

For a relocated bundle, pass its absolute library path and set the matching
`LD_LIBRARY_PATH`. The query does not link libvulkan. It negotiates the private
ICD interface, calls the driver's instance-version entrypoint, and exits without
creating a Vulkan instance or device. A ten-second alarm bounds ordinary hangs.
Require exit zero and the PASS result. `source=absent-entrypoint-default` means
the documented Vulkan 1.0 fallback; it is distinct from `source=driver-query`.

Use this driver result when reviewing the manifest's `api_version`. The Vulkan
loader's own version and the physical device's reported API version are separate
values. See the [Khronos driver API version contract](https://github.com/KhronosGroup/Vulkan-Loader/blob/main/docs/LoaderDriverInterface.md#driver-api-version).
Changing metadata still requires regenerating and checking the asset bundle and
rerunning loader-based execution. Neither this query nor the clear/copy test
establishes conformance.
