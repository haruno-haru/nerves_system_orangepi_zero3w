#ifndef CEDAR_IVF_H
#define CEDAR_IVF_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

struct cedar_ivf_frame {
    size_t offset;
    size_t size;
    int64_t pts_us;
};

static uint32_t cedar_ivf_le32(const unsigned char *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 |
           (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static int cedar_parse_ivf(const unsigned char *data, size_t length,
                           const char fourcc[4], unsigned width, unsigned height,
                           unsigned count, struct cedar_ivf_frame *frames)
{
    if (!data || !frames || !fourcc || !count || count > 256 || length < 32 ||
        length > 1024 * 1024 || memcmp(data, "DKIF\0\0\x20\0", 8) ||
        memcmp(data + 8, fourcc, 4) ||
        ((unsigned)data[12] | (unsigned)data[13] << 8) != width ||
        ((unsigned)data[14] | (unsigned)data[15] << 8) != height ||
        cedar_ivf_le32(data + 16) != 30 || cedar_ivf_le32(data + 20) != 1 ||
        cedar_ivf_le32(data + 24) != count || cedar_ivf_le32(data + 28))
        return -1;
    int vp9 = !memcmp(fourcc, "VP90", 4);
    if (!vp9 && memcmp(fourcc, "VP80", 4))
        return -1;
    size_t position = 32;
    for (unsigned i = 0; i < count; ++i) {
        if (length - position < 12)
            return -1;
        size_t size = cedar_ivf_le32(data + position);
        uint64_t timestamp = cedar_ivf_le32(data + position + 4) |
                             (uint64_t)cedar_ivf_le32(data + position + 8) << 32;
        position += 12;
        if (!size || size > length - position || timestamp != i)
            return -1;
        const unsigned char *packet = data + position;
        if (vp9) {
            /* Only visible Profile 0 frames; no show-existing-frame packets. */
            if ((packet[0] & 0xfa) != 0x82 || (!i && (packet[0] & 4)))
                return -1;
        } else {
            if (size < 3 || !(packet[0] & 0x10) || (!i && (packet[0] & 1)))
                return -1;
            if (!(packet[0] & 1) && (size < 10 || memcmp(packet + 3, "\x9d\x01\x2a", 3) ||
                (((unsigned)packet[6] | (unsigned)packet[7] << 8) & 0x3fff) != width ||
                (((unsigned)packet[8] | (unsigned)packet[9] << 8) & 0x3fff) != height))
                return -1;
        }
        frames[i] = (struct cedar_ivf_frame){position, size, (int64_t)i * 1000000 / 30};
        position += size;
    }
    return position == length ? 0 : -1;
}

#endif
