#define _POSIX_C_SOURCE 200809L
#include <vulkan/vulkan.h>

#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define WIDTH 32U
#define HEIGHT 32U
#define LAYERS 2U
#define BYTE_COUNT (WIDTH * HEIGHT * LAYERS * 4U)
#define MAX_DEVICES 16U
#define MAX_QUEUES 64U
#define CHECK(call) do { \
    VkResult result_ = (call); \
    if (result_ != VK_SUCCESS) { \
        fprintf(stderr, "FAIL: %s returned %d\n", #call, result_); \
        goto cleanup; \
    } \
} while (0)

static void timed_out(int signal_number)
{
    static const char message[] = "FAIL: Vulkan diagnostic timed out\n";
    (void)signal_number;
    (void)write(STDERR_FILENO, message, sizeof(message) - 1);
    _exit(124);
}

static uint32_t memory_type(const VkPhysicalDeviceMemoryProperties *properties,
                            uint32_t allowed, VkMemoryPropertyFlags required,
                            VkMemoryPropertyFlags preferred)
{
    uint32_t fallback = UINT32_MAX;
    for (uint32_t i = 0; i < properties->memoryTypeCount; i++) {
        VkMemoryPropertyFlags flags = properties->memoryTypes[i].propertyFlags;
        if ((allowed & (1U << i)) && (flags & required) == required) {
            if ((flags & preferred) == preferred)
                return i;
            fallback = i;
        }
    }
    return fallback;
}

int main(int argc, char **argv)
{
    VkInstance instance = VK_NULL_HANDLE;
    VkDevice device = VK_NULL_HANDLE;
    VkImage image = VK_NULL_HANDLE;
    VkBuffer buffer = VK_NULL_HANDLE;
    VkDeviceMemory image_memory = VK_NULL_HANDLE, buffer_memory = VK_NULL_HANDLE;
    VkCommandPool pool = VK_NULL_HANDLE;
    VkFence fence = VK_NULL_HANDLE;
    void *mapped = NULL;
    int status = 1;
    if (argc != 1) {
        fprintf(stderr, "Usage: %s\n", argv[0]);
        return 2;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct sigaction action = {0};
    action.sa_handler = timed_out;
    if (sigemptyset(&action.sa_mask) || sigaction(SIGALRM, &action, NULL)) {
        perror("sigaction");
        return 1;
    }
    alarm(20);
    const VkApplicationInfo application = {
        .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
        .pApplicationName = "gpu-vulkan-smoke", .apiVersion = VK_API_VERSION_1_0
    };
    const VkInstanceCreateInfo instance_info = {
        .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &application
    };
    CHECK(vkCreateInstance(&instance_info, NULL, &instance));
    uint32_t count = 0;
    CHECK(vkEnumeratePhysicalDevices(instance, &count, NULL));
    if (!count || count > MAX_DEVICES) {
        fprintf(stderr, "FAIL: unexpected Vulkan device count %u\n", count);
        goto cleanup;
    }
    VkPhysicalDevice devices[MAX_DEVICES], physical = VK_NULL_HANDLE;
    CHECK(vkEnumeratePhysicalDevices(instance, &count, devices));
    VkPhysicalDeviceProperties properties;
    for (uint32_t i = 0; i < count; i++) {
        vkGetPhysicalDeviceProperties(devices[i], &properties);
        const char *name = properties.deviceName;
        int hardware = properties.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ||
                       properties.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU;
        if (hardware && strstr(name, "PowerVR") && !strstr(name, "llvmpipe") &&
            !strstr(name, "software") && !strstr(name, "SwiftShader")) {
            if (physical != VK_NULL_HANDLE) {
                fprintf(stderr, "FAIL: multiple PowerVR devices; selection is ambiguous\n");
                goto cleanup;
            }
            physical = devices[i];
        }
    }
    if (physical == VK_NULL_HANDLE) {
        fprintf(stderr, "FAIL: no hardware PowerVR Vulkan device\n");
        goto cleanup;
    }
    vkGetPhysicalDeviceProperties(physical, &properties);
    printf("Vulkan device=%s vendor=0x%04x device=0x%04x type=%u api=%u.%u.%u driver=0x%08x\n",
           properties.deviceName, properties.vendorID, properties.deviceID, properties.deviceType,
           VK_VERSION_MAJOR(properties.apiVersion), VK_VERSION_MINOR(properties.apiVersion),
           VK_VERSION_PATCH(properties.apiVersion), properties.driverVersion);
    uint32_t queue_count = 0, queue_index = UINT32_MAX;
    vkGetPhysicalDeviceQueueFamilyProperties(physical, &queue_count, NULL);
    if (!queue_count || queue_count > MAX_QUEUES) {
        fprintf(stderr, "FAIL: unexpected queue family count %u\n", queue_count);
        goto cleanup;
    }
    VkQueueFamilyProperties queues[MAX_QUEUES];
    vkGetPhysicalDeviceQueueFamilyProperties(physical, &queue_count, queues);
    for (uint32_t i = 0; i < queue_count; i++) {
        if (queues[i].queueCount && (queues[i].queueFlags & VK_QUEUE_GRAPHICS_BIT)) {
            queue_index = i;
            break;
        }
    }
    if (queue_index == UINT32_MAX) {
        fprintf(stderr, "FAIL: no graphics queue with image-transfer support\n");
        goto cleanup;
    }
    VkImageFormatProperties image_limits;
    CHECK(vkGetPhysicalDeviceImageFormatProperties(physical, VK_FORMAT_R8G8B8A8_UNORM,
          VK_IMAGE_TYPE_2D, VK_IMAGE_TILING_OPTIMAL,
          VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT, 0, &image_limits));
    if (image_limits.maxExtent.width < WIDTH || image_limits.maxExtent.height < HEIGHT ||
        image_limits.maxArrayLayers < LAYERS || !(image_limits.sampleCounts & VK_SAMPLE_COUNT_1_BIT)) {
        fprintf(stderr, "FAIL: unsupported image geometry\n");
        goto cleanup;
    }
    const float priority = 1.0f;
    const VkDeviceQueueCreateInfo queue_info = {
        .sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, .queueFamilyIndex = queue_index,
        .queueCount = 1, .pQueuePriorities = &priority
    };
    const VkDeviceCreateInfo device_info = {
        .sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, .queueCreateInfoCount = 1,
        .pQueueCreateInfos = &queue_info
    };
    CHECK(vkCreateDevice(physical, &device_info, NULL, &device));
    VkQueue queue;
    vkGetDeviceQueue(device, queue_index, 0, &queue);
    const VkImageCreateInfo image_info = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
        .format = VK_FORMAT_R8G8B8A8_UNORM, .extent = {WIDTH, HEIGHT, 1},
        .mipLevels = 1, .arrayLayers = LAYERS, .samples = VK_SAMPLE_COUNT_1_BIT,
        .tiling = VK_IMAGE_TILING_OPTIMAL,
        .usage = VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT,
        .sharingMode = VK_SHARING_MODE_EXCLUSIVE, .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED
    };
    CHECK(vkCreateImage(device, &image_info, NULL, &image));
    const VkBufferCreateInfo buffer_info = {
        .sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = BYTE_COUNT,
        .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT, .sharingMode = VK_SHARING_MODE_EXCLUSIVE
    };
    CHECK(vkCreateBuffer(device, &buffer_info, NULL, &buffer));
    VkPhysicalDeviceMemoryProperties memory_properties;
    vkGetPhysicalDeviceMemoryProperties(physical, &memory_properties);
    VkMemoryRequirements requirements;
    vkGetImageMemoryRequirements(device, image, &requirements);
    VkMemoryAllocateInfo allocation = {
        .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .allocationSize = requirements.size,
        .memoryTypeIndex = memory_type(&memory_properties, requirements.memoryTypeBits,
                                      0, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)
    };
    if (allocation.memoryTypeIndex == UINT32_MAX) {
        fprintf(stderr, "FAIL: no image memory type\n");
        goto cleanup;
    }
    CHECK(vkAllocateMemory(device, &allocation, NULL, &image_memory));
    CHECK(vkBindImageMemory(device, image, image_memory, 0));
    vkGetBufferMemoryRequirements(device, buffer, &requirements);
    allocation.allocationSize = requirements.size;
    allocation.memoryTypeIndex = memory_type(&memory_properties, requirements.memoryTypeBits,
                                VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
    if (allocation.memoryTypeIndex == UINT32_MAX) {
        fprintf(stderr, "FAIL: no host-visible buffer memory type\n");
        goto cleanup;
    }
    int coherent = (memory_properties.memoryTypes[allocation.memoryTypeIndex].propertyFlags &
                    VK_MEMORY_PROPERTY_HOST_COHERENT_BIT) != 0;
    CHECK(vkAllocateMemory(device, &allocation, NULL, &buffer_memory));
    CHECK(vkBindBufferMemory(device, buffer, buffer_memory, 0));
    CHECK(vkMapMemory(device, buffer_memory, 0, VK_WHOLE_SIZE, 0, &mapped));
    memset(mapped, 0xa5, BYTE_COUNT);
    const VkMappedMemoryRange mapped_range = {
        .sType = VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE, .memory = buffer_memory,
        .offset = 0, .size = VK_WHOLE_SIZE
    };
    if (!coherent)
        CHECK(vkFlushMappedMemoryRanges(device, 1, &mapped_range));
    const VkCommandPoolCreateInfo pool_info = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, .queueFamilyIndex = queue_index
    };
    CHECK(vkCreateCommandPool(device, &pool_info, NULL, &pool));
    const VkCommandBufferAllocateInfo command_allocation = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = pool,
        .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1
    };
    VkCommandBuffer command;
    CHECK(vkAllocateCommandBuffers(device, &command_allocation, &command));
    const VkCommandBufferBeginInfo begin = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT
    };
    CHECK(vkBeginCommandBuffer(command, &begin));
    VkImageMemoryBarrier image_barrier = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER, .dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
        .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
        .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
        .image = image, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, LAYERS}
    };
    vkCmdPipelineBarrier(command, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                         0, 0, NULL, 0, NULL, 1, &image_barrier);
    const VkClearColorValue colors[LAYERS] = {{{1.0f, 0.0f, 0.0f, 1.0f}}, {{0.0f, 1.0f, 1.0f, 0.0f}}};
    for (uint32_t layer = 0; layer < LAYERS; layer++) {
        const VkImageSubresourceRange range = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, layer, 1};
        vkCmdClearColorImage(command, image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &colors[layer], 1, &range);
    }
    image_barrier.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    image_barrier.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
    image_barrier.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
    image_barrier.newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
    VkBufferMemoryBarrier buffer_barrier = {
        .sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
        .srcAccessMask = VK_ACCESS_HOST_WRITE_BIT, .dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
        .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
        .buffer = buffer, .offset = 0, .size = VK_WHOLE_SIZE
    };
    vkCmdPipelineBarrier(command, VK_PIPELINE_STAGE_TRANSFER_BIT | VK_PIPELINE_STAGE_HOST_BIT,
                         VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 1, &buffer_barrier, 1, &image_barrier);
    const VkBufferImageCopy copy = {
        .imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, LAYERS},
        .imageExtent = {WIDTH, HEIGHT, 1}
    };
    vkCmdCopyImageToBuffer(command, image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, buffer, 1, &copy);
    buffer_barrier.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    buffer_barrier.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
    vkCmdPipelineBarrier(command, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                         0, 0, NULL, 1, &buffer_barrier, 0, NULL);
    CHECK(vkEndCommandBuffer(command));
    const VkFenceCreateInfo fence_info = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    CHECK(vkCreateFence(device, &fence_info, NULL, &fence));
    const VkSubmitInfo submit = {
        .sType = VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount = 1, .pCommandBuffers = &command
    };
    CHECK(vkQueueSubmit(queue, 1, &submit, fence));
    VkResult completion = vkWaitForFences(device, 1, &fence, VK_TRUE, UINT64_C(5000000000));
    if (completion != VK_SUCCESS) {
        fprintf(stderr, "FAIL: fence completion returned %d; exiting without destroying in-flight objects\n", completion);
        fflush(NULL);
        _exit(completion == VK_TIMEOUT ? 124 : 1);
    }
    if (!coherent)
        CHECK(vkInvalidateMappedMemoryRanges(device, 1, &mapped_range));
    const uint8_t expected[LAYERS][4] = {{255, 0, 0, 255}, {0, 255, 255, 0}};
    const uint8_t *bytes = mapped;
    unsigned mismatches = 0;
    for (uint32_t layer = 0; layer < LAYERS; layer++) {
        for (uint32_t pixel = 0; pixel < WIDTH * HEIGHT; pixel++) {
            for (uint32_t component = 0; component < 4; component++) {
                size_t index = (layer * WIDTH * HEIGHT + pixel) * 4 + component;
                if (bytes[index] != expected[layer][component]) {
                    if (mismatches < 4)
                        fprintf(stderr, "FAIL: layer=%u pixel=%u component=%u actual=%u expected=%u\n",
                                layer, pixel, component, bytes[index], expected[layer][component]);
                    mismatches++;
                }
            }
        }
        printf("Layer %u first RGBA=%u,%u,%u,%u\n", layer, bytes[layer * WIDTH * HEIGHT * 4],
               bytes[layer * WIDTH * HEIGHT * 4 + 1], bytes[layer * WIDTH * HEIGHT * 4 + 2],
               bytes[layer * WIDTH * HEIGHT * 4 + 3]);
    }
    if (mismatches) {
        fprintf(stderr, "FAIL: %u of %u readback bytes differ\n", mismatches, BYTE_COUNT);
        goto cleanup;
    }
    printf("PASS: Vulkan hardware clear/copy/readback verified all %u bytes across %u layers\n", BYTE_COUNT, LAYERS);
    status = 0;
cleanup:
    if (mapped) vkUnmapMemory(device, buffer_memory);
    if (fence) vkDestroyFence(device, fence, NULL);
    if (pool) vkDestroyCommandPool(device, pool, NULL);
    if (buffer) vkDestroyBuffer(device, buffer, NULL);
    if (image) vkDestroyImage(device, image, NULL);
    if (buffer_memory) vkFreeMemory(device, buffer_memory, NULL);
    if (image_memory) vkFreeMemory(device, image_memory, NULL);
    if (device) vkDestroyDevice(device, NULL);
    if (instance) vkDestroyInstance(instance, NULL);
    alarm(0);
    return status;
}
