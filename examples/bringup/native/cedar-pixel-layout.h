#ifndef CEDAR_PIXEL_LAYOUT_H
#define CEDAR_PIXEL_LAYOUT_H

#include <stddef.h>
#include <stdio.h>

static int cedar_write_nv12_chroma(FILE *output, const unsigned char *uv,
                                   size_t stride, size_t width, size_t height)
{
    if (!output || !uv || !width || !height || (width & 1) || (height & 1) || stride < width)
        return -1;
    for (size_t plane = 0; plane < 2; ++plane)
        for (size_t row = 0; row < height / 2; ++row)
            for (size_t column = 0; column < width / 2; ++column)
                if (fputc(uv[row * stride + column * 2 + plane], output) == EOF)
                    return -1;
    return 0;
}

#endif
