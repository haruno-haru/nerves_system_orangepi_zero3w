#define _POSIX_C_SOURCE 200809L
#define CL_TARGET_OPENCL_VERSION 120
#include <CL/cl.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define ELEMENTS 1024

static void timed_out(int signal_number)
{
    static const char message[] = "FAIL: OpenCL smoke test exceeded 20 seconds\n";
    (void)signal_number;
    (void)write(STDERR_FILENO, message, sizeof(message) - 1);
    _exit(124);
}

static int device_string(cl_device_id device, cl_device_info key, char *buffer, size_t size)
{
    memset(buffer, 0, size);
    cl_int status = clGetDeviceInfo(device, key, size - 1, buffer, NULL);
    return status == CL_SUCCESS;
}

static cl_device_id select_gpu(cl_platform_id *selected_platform)
{
    cl_platform_id platforms[16];
    cl_uint platform_count = 0;
    cl_int status = clGetPlatformIDs(16, platforms, &platform_count);
    if (status != CL_SUCCESS || platform_count > 16) {
        fprintf(stderr, "FAIL: OpenCL platform enumeration status=%d count=%u\n",
                status, platform_count);
        return NULL;
    }
    for (cl_uint p = 0; p < platform_count; ++p) {
        cl_device_id devices[16];
        cl_uint device_count = 0;
        status = clGetDeviceIDs(platforms[p], CL_DEVICE_TYPE_GPU, 16, devices, &device_count);
        if (status == CL_DEVICE_NOT_FOUND)
            continue;
        if (status != CL_SUCCESS || device_count > 16) {
            fprintf(stderr, "FAIL: OpenCL GPU enumeration status=%d count=%u\n",
                    status, device_count);
            return NULL;
        }
        for (cl_uint d = 0; d < device_count; ++d) {
            char name[256], vendor[256];
            if (!device_string(devices[d], CL_DEVICE_NAME, name, sizeof(name)) ||
                !device_string(devices[d], CL_DEVICE_VENDOR, vendor, sizeof(vendor)))
                continue;
            if (strstr(name, "PowerVR") && strstr(vendor, "Imagination")) {
                *selected_platform = platforms[p];
                return devices[d];
            }
        }
    }
    fprintf(stderr, "FAIL: no Imagination PowerVR GPU OpenCL device; CPU devices are refused\n");
    return NULL;
}

#define CHECK(operation) do { \
    status = (operation); \
    if (status != CL_SUCCESS) { \
        fprintf(stderr, "FAIL: %s returned %d\n", #operation, status); \
        goto done; \
    } \
} while (0)

int main(int argc, char **argv)
{
    if (argc != 1) {
        fprintf(stderr, "Usage: %s\n", argv[0]);
        return 2;
    }
    struct sigaction action = {.sa_handler = timed_out};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGALRM, &action, NULL))
        return 1;
    alarm(20);
    setvbuf(stdout, NULL, _IOLBF, 0);
    cl_context context = NULL;
    cl_command_queue queue = NULL;
    cl_program program = NULL;
    cl_kernel kernel = NULL;
    cl_mem input_a = NULL, input_b = NULL, output = NULL;
    cl_event event = NULL;
    cl_platform_id platform = NULL;
    cl_device_id device = select_gpu(&platform);
    cl_int status = CL_SUCCESS;
    int result = 1;
    if (!device)
        goto done;
    const cl_device_info info_keys[] = {CL_DEVICE_NAME, CL_DEVICE_VENDOR,
        CL_DEVICE_VERSION, CL_DRIVER_VERSION, CL_DEVICE_OPENCL_C_VERSION};
    const char *info_names[] = {"device", "vendor", "version", "driver", "OpenCL C"};
    for (size_t i = 0; i < sizeof(info_keys) / sizeof(info_keys[0]); ++i) {
        char text[256];
        if (!device_string(device, info_keys[i], text, sizeof(text))) {
            fprintf(stderr, "FAIL: could not read %s\n", info_names[i]);
            goto done;
        }
        printf("OpenCL %s: %.255s\n", info_names[i], text);
    }
    cl_device_type type;
    cl_bool available, compiler;
    CHECK(clGetDeviceInfo(device, CL_DEVICE_TYPE, sizeof(type), &type, NULL));
    CHECK(clGetDeviceInfo(device, CL_DEVICE_AVAILABLE, sizeof(available), &available, NULL));
    CHECK(clGetDeviceInfo(device, CL_DEVICE_COMPILER_AVAILABLE, sizeof(compiler), &compiler, NULL));
    if (!(type & CL_DEVICE_TYPE_GPU) || (type & CL_DEVICE_TYPE_CPU) || !available || !compiler) {
        fprintf(stderr, "FAIL: an available hardware GPU and OpenCL compiler are required\n");
        goto done;
    }
    const cl_context_properties properties[] = {
        CL_CONTEXT_PLATFORM, (cl_context_properties)platform, 0
    };
    context = clCreateContext(properties, 1, &device, NULL, NULL, &status);
    if (!context || status != CL_SUCCESS) {
        fprintf(stderr, "FAIL: clCreateContext returned %d\n", status);
        goto done;
    }
    queue = clCreateCommandQueue(context, device, CL_QUEUE_PROFILING_ENABLE, &status);
    if (!queue || status != CL_SUCCESS) {
        fprintf(stderr, "FAIL: clCreateCommandQueue returned %d\n", status);
        goto done;
    }
    float a[ELEMENTS], b[ELEMENTS], actual[ELEMENTS];
    for (unsigned i = 0; i < ELEMENTS; ++i) {
        a[i] = (float)((int)(i % 31) - 15);
        b[i] = (float)(i % 7) * 0.25f;
        actual[i] = NAN;
    }
    input_a = clCreateBuffer(context, CL_MEM_READ_ONLY | CL_MEM_COPY_HOST_PTR, sizeof(a), a, &status);
    if (!input_a || status != CL_SUCCESS) goto buffer_failure;
    input_b = clCreateBuffer(context, CL_MEM_READ_ONLY | CL_MEM_COPY_HOST_PTR, sizeof(b), b, &status);
    if (!input_b || status != CL_SUCCESS) goto buffer_failure;
    output = clCreateBuffer(context, CL_MEM_WRITE_ONLY | CL_MEM_COPY_HOST_PTR, sizeof(actual), actual, &status);
    if (!output || status != CL_SUCCESS) goto buffer_failure;
    const char *source =
        "__kernel void vector_reference(__global const float *a,\n"
        "                               __global const float *b,\n"
        "                               __global float *out) {\n"
        "  size_t i = get_global_id(0);\n"
        "  out[i] = a[i] * 3.0f + b[i];\n"
        "}\n";
    program = clCreateProgramWithSource(context, 1, &source, NULL, &status);
    if (!program || status != CL_SUCCESS) {
        fprintf(stderr, "FAIL: clCreateProgramWithSource returned %d\n", status);
        goto done;
    }
    status = clBuildProgram(program, 1, &device, "-cl-std=CL1.2", NULL, NULL);
    if (status != CL_SUCCESS) {
        size_t length = 0;
        char *log = NULL;
        if (clGetProgramBuildInfo(program, device, CL_PROGRAM_BUILD_LOG, 0, NULL, &length) == CL_SUCCESS &&
            length > 0 && length <= 65536) {
            log = calloc(length + 1, 1);
            if (log)
                clGetProgramBuildInfo(program, device, CL_PROGRAM_BUILD_LOG, length, log, NULL);
        }
        fprintf(stderr, "FAIL: clBuildProgram returned %d, log bytes=%zu: %.1023s\n",
                status, length, log ? log : "(unavailable or over limit)");
        free(log);
        goto done;
    }
    kernel = clCreateKernel(program, "vector_reference", &status);
    if (!kernel || status != CL_SUCCESS) {
        fprintf(stderr, "FAIL: clCreateKernel returned %d\n", status);
        goto done;
    }
    CHECK(clSetKernelArg(kernel, 0, sizeof(input_a), &input_a));
    CHECK(clSetKernelArg(kernel, 1, sizeof(input_b), &input_b));
    CHECK(clSetKernelArg(kernel, 2, sizeof(output), &output));
    const size_t count = ELEMENTS;
    CHECK(clEnqueueNDRangeKernel(queue, kernel, 1, NULL, &count, NULL, 0, NULL, &event));
    CHECK(clWaitForEvents(1, &event));
    CHECK(clEnqueueReadBuffer(queue, output, CL_TRUE, 0, sizeof(actual), actual, 0, NULL, NULL));
    unsigned mismatches = 0;
    float maximum_error = 0.0f;
    for (unsigned i = 0; i < ELEMENTS; ++i) {
        float expected = a[i] * 3.0f + b[i];
        float error = fabsf(actual[i] - expected);
        if (!isfinite(actual[i]) || error > 0.000001f) {
            if (mismatches < 4)
                fprintf(stderr, "mismatch[%u]: actual=%g expected=%g\n", i, actual[i], expected);
            ++mismatches;
        }
        if (error > maximum_error) maximum_error = error;
    }
    if (mismatches) {
        fprintf(stderr, "FAIL: %u of %u GPU vector results differ\n", mismatches, ELEMENTS);
        goto done;
    }
    cl_ulong start, end;
    CHECK(clGetEventProfilingInfo(event, CL_PROFILING_COMMAND_START, sizeof(start), &start, NULL));
    CHECK(clGetEventProfilingInfo(event, CL_PROFILING_COMMAND_END, sizeof(end), &end, NULL));
    if (end < start) {
        fprintf(stderr, "FAIL: invalid GPU event timestamps\n");
        goto done;
    }
    printf("PASS: hardware OpenCL verified %u vector results, max error=%g, GPU time=%llu ns\n",
           ELEMENTS, maximum_error, (unsigned long long)(end - start));
    result = 0;
    goto done;

buffer_failure:
    fprintf(stderr, "FAIL: clCreateBuffer returned %d\n", status);
done:
    if (event) clReleaseEvent(event);
    if (kernel) clReleaseKernel(kernel);
    if (program) clReleaseProgram(program);
    if (output) clReleaseMemObject(output);
    if (input_b) clReleaseMemObject(input_b);
    if (input_a) clReleaseMemObject(input_a);
    if (queue) clReleaseCommandQueue(queue);
    if (context) clReleaseContext(context);
    alarm(0);
    return result;
}
