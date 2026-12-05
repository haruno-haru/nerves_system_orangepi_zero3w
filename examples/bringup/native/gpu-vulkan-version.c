#define _POSIX_C_SOURCE 200809L
#include <vulkan/vk_icd.h>

#include <dlfcn.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define QUERY_INTERFACE_VERSION 7U

static void timed_out(int signal_number)
{
    static const char message[] = "FAIL: ICD version query timed out\n";
    (void)signal_number;
    (void)write(STDERR_FILENO, message, sizeof(message) - 1);
    _exit(124);
}

int main(int argc, char **argv)
{
    const char *basename = argc == 2 ? strrchr(argv[1], '/') : NULL;
    if (argc != 2 || argv[1][0] != '/' || !basename ||
        (strcmp(basename + 1, "libVK_IMG.so") &&
         strncmp(basename + 1, "libVK_IMG.so.", strlen("libVK_IMG.so.")))) {
        fprintf(stderr, "Usage: %s /absolute/path/to/libVK_IMG.so.1\n", argv[0]);
        return 2;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct sigaction action = {0};
    action.sa_handler = timed_out;
    if (sigemptyset(&action.sa_mask) || sigaction(SIGALRM, &action, NULL)) {
        perror("sigaction");
        return 1;
    }
    alarm(10);
    int status = 1;
    printf("PowerVR ICD library=%s\n", argv[1]);
    void *library = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!library) {
        fprintf(stderr, "FAIL: dlopen: %s\n", dlerror());
        return 1;
    }
    PFN_vk_icdGetInstanceProcAddr get_proc =
        (PFN_vk_icdGetInstanceProcAddr)dlsym(library, "vk_icdGetInstanceProcAddr");
    if (!get_proc) {
        fprintf(stderr, "FAIL: missing driver vk_icdGetInstanceProcAddr\n");
        goto cleanup;
    }
    PFN_vk_icdNegotiateLoaderICDInterfaceVersion negotiate =
        (PFN_vk_icdNegotiateLoaderICDInterfaceVersion)
        dlsym(library, "vk_icdNegotiateLoaderICDInterfaceVersion");
    if (!negotiate) {
        negotiate = (PFN_vk_icdNegotiateLoaderICDInterfaceVersion)
            get_proc(VK_NULL_HANDLE, "vk_icdNegotiateLoaderICDInterfaceVersion");
    }
    uint32_t interface_version = 1;
    if (negotiate) {
        interface_version = QUERY_INTERFACE_VERSION;
        VkResult result = negotiate(&interface_version);
        if (result != VK_SUCCESS || interface_version < 2 ||
            interface_version > QUERY_INTERFACE_VERSION) {
            fprintf(stderr, "FAIL: interface negotiation result=%d version=%u\n",
                    result, interface_version);
            goto cleanup;
        }
    }
    printf("ICD interface=%u negotiation=%s\n", interface_version,
           negotiate ? "completed" : "legacy-v1");
    PFN_vkEnumerateInstanceVersion enumerate_version =
        (PFN_vkEnumerateInstanceVersion)get_proc(VK_NULL_HANDLE, "vkEnumerateInstanceVersion");
    uint32_t api_version = VK_API_VERSION_1_0;
    if (enumerate_version) {
        VkResult result = enumerate_version(&api_version);
        if (result != VK_SUCCESS) {
            fprintf(stderr, "FAIL: driver vkEnumerateInstanceVersion returned %d\n", result);
            goto cleanup;
        }
    }
    if (VK_API_VERSION_VARIANT(api_version) != 0 ||
        VK_API_VERSION_MAJOR(api_version) != 1) {
        fprintf(stderr, "FAIL: unsupported instance API encoding 0x%08x\n", api_version);
        goto cleanup;
    }
    printf("PASS: driver-instance-api=%u.%u.%u source=%s\n",
           VK_API_VERSION_MAJOR(api_version), VK_API_VERSION_MINOR(api_version),
           VK_API_VERSION_PATCH(api_version),
           enumerate_version ? "driver-query" : "absent-entrypoint-default");
    status = 0;
cleanup:
    if (dlclose(library)) {
        fprintf(stderr, "FAIL: dlclose: %s\n", dlerror());
        status = 1;
    }
    alarm(0);
    return status;
}
