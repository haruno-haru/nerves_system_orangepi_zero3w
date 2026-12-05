#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <linux/dma-buf.h>
#include <linux/dma-heap.h>
#include <linux/sunxi-g2d.h>

#define WIDTH 64U
#define HEIGHT 64U
#define PIXELS (WIDTH * HEIGHT)
#define GUARD_WORDS 1024U
#define ALLOC_BYTES ((PIXELS + GUARD_WORDS) * sizeof(uint32_t))
#define GUARD 0xdeadbeefU
#define BACKGROUND 0xff123456U

struct buffer {
    int fd;
    uint32_t *pixels;
};

static void fail(const char *what)
{
    perror(what);
    exit(EXIT_FAILURE);
}

static int open_device(const char *path)
{
    int fd = open(path, O_RDWR | O_CLOEXEC);
    struct stat st;
    if (fd < 0)
        fail(path);
    if (fstat(fd, &st) || !S_ISCHR(st.st_mode)) {
        fprintf(stderr, "%s is not a character device\n", path);
        exit(EXIT_FAILURE);
    }
    return fd;
}

static void sync_cpu(struct buffer b, uint64_t flags)
{
    struct dma_buf_sync sync = {.flags = flags};
    int result;
    do {
        result = ioctl(b.fd, DMA_BUF_IOCTL_SYNC, &sync);
    } while (result < 0 && errno == EINTR);
    if (result)
        fail("DMA_BUF_IOCTL_SYNC");
}

static struct buffer allocate(int heap)
{
    struct dma_heap_allocation_data data = {
        .len = ALLOC_BYTES, .fd_flags = O_RDWR | O_CLOEXEC
    };
    if (ioctl(heap, DMA_HEAP_IOCTL_ALLOC, &data))
        fail("DMA_HEAP_IOCTL_ALLOC");
    struct buffer b = {.fd = (int)data.fd};
    b.pixels = mmap(NULL, ALLOC_BYTES, PROT_READ | PROT_WRITE, MAP_SHARED, b.fd, 0);
    if (b.pixels == MAP_FAILED)
        fail("mmap DMA-BUF");
    return b;
}

static void initialize(struct buffer b)
{
    sync_cpu(b, DMA_BUF_SYNC_START | DMA_BUF_SYNC_WRITE);
    for (unsigned i = 0; i < PIXELS + GUARD_WORDS; ++i)
        b.pixels[i] = GUARD;
    sync_cpu(b, DMA_BUF_SYNC_END | DMA_BUF_SYNC_WRITE);
}

static g2d_image_enh image(struct buffer b, int x, int y, unsigned w, unsigned h)
{
    g2d_image_enh im = {
        .bbuff = 1, .format = G2D_FORMAT_ARGB8888, .width = WIDTH, .height = HEIGHT,
        .clip_rect = {.x = x, .y = y, .w = w, .h = h},
        .gamut = G2D_BT601, .alpha = 255, .mode = G2D_PIXEL_ALPHA,
        .fd = b.fd, .use_phy_addr = 0, .color_range = COLOR_RANGE_0_255
    };
    return im;
}

static uint32_t pattern(unsigned x, unsigned y, unsigned iteration)
{
    return 0xff000000U | ((x * 3U + iteration * 11U) & 255U) << 16 |
        ((y * 5U + iteration * 7U) & 255U) << 8 | ((x + y * 2U) & 255U);
}

static void mismatch(const char *stage, unsigned i, uint32_t expected, uint32_t got)
{
    fprintf(stderr, "%s: word %u expected %08x got %08x\n", stage, i, expected, got);
    exit(EXIT_FAILURE);
}

static void verify_fill(struct buffer b, const char *stage, int interior, uint32_t color)
{
    sync_cpu(b, DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ);
    for (unsigned i = 0; i < PIXELS + GUARD_WORDS; ++i) {
        unsigned x = i % WIDTH, y = i / WIDTH;
        int filled = i < PIXELS && (!interior || (x >= 8 && x < 56 && y >= 8 && y < 56));
        uint32_t expected = filled ? color : GUARD;
        if (b.pixels[i] != expected)
            mismatch(stage, i, expected, b.pixels[i]);
    }
    sync_cpu(b, DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ);
}

static void fill(int g2d, g2d_image_enh im, uint32_t color)
{
    g2d_fillrect_h request = {.dst_image_h = im};
    request.dst_image_h.color = color;
    if (ioctl(g2d, G2D_CMD_FILLRECT_H, &request))
        fail("G2D_CMD_FILLRECT_H");
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "Usage: %s /dev/g2d /dev/dma_heap/reserved\n", argv[0]);
        return EXIT_FAILURE;
    }
    int g2d = open_device(argv[1]), heap = open_device(argv[2]);
    struct buffer src = allocate(heap), dst = allocate(heap);
    for (unsigned iteration = 0; iteration < 8; ++iteration) {
        initialize(src);
        initialize(dst);
        uint32_t color = pattern(17, 29, iteration);
        fill(g2d, image(src, 8, 8, 48, 48), color);
        verify_fill(src, "source fill", 1, color);
        fill(g2d, image(dst, 0, 0, WIDTH, HEIGHT), BACKGROUND);
        verify_fill(dst, "destination fill", 0, BACKGROUND);

        sync_cpu(src, DMA_BUF_SYNC_START | DMA_BUF_SYNC_WRITE);
        for (unsigned y = 0; y < HEIGHT; ++y)
            for (unsigned x = 0; x < WIDTH; ++x)
                src.pixels[y * WIDTH + x] = pattern(x, y, iteration);
        sync_cpu(src, DMA_BUF_SYNC_END | DMA_BUF_SYNC_WRITE);
        g2d_blt_h request = {
            .flag_h = G2D_BLT_NONE_H,
            .src_image_h = image(src, 8, 8, 32, 24),
            .dst_image_h = image(dst, 16, 20, 32, 24)
        };
        if (ioctl(g2d, G2D_CMD_BITBLT_H, &request))
            fail("G2D_CMD_BITBLT_H");
        sync_cpu(dst, DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ);
        for (unsigned i = 0; i < PIXELS + GUARD_WORDS; ++i) {
            unsigned x = i % WIDTH, y = i / WIDTH;
            uint32_t expected = i < PIXELS ? BACKGROUND : GUARD;
            if (x >= 16 && x < 48 && y >= 20 && y < 44)
                expected = pattern(x - 8, y - 12, iteration);
            if (dst.pixels[i] != expected)
                mismatch("blit destination", i, expected, dst.pixels[i]);
        }
        sync_cpu(dst, DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ);
        sync_cpu(src, DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ);
        for (unsigned i = 0; i < PIXELS + GUARD_WORDS; ++i) {
            uint32_t expected = i < PIXELS ? pattern(i % WIDTH, i / WIDTH, iteration) : GUARD;
            if (src.pixels[i] != expected)
                mismatch("blit source preservation", i, expected, src.pixels[i]);
        }
        sync_cpu(src, DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ);
    }
    munmap(src.pixels, ALLOC_BYTES);
    munmap(dst.pixels, ALLOC_BYTES);
    close(src.fd);
    close(dst.fd);
    close(heap);
    close(g2d);
    puts("{\"status\":\"pass\",\"fill_calls\":16,\"blit_calls\":8,\"width\":64,\"height\":64,\"guard_bytes_per_buffer\":4096}");
    return EXIT_SUCCESS;
}
