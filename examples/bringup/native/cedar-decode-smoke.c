#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <vdecoder.h>
#include <memoryAdapter.h>

#define WIDTH 320
#define HEIGHT 256
#define EXPECTED_FRAMES 24
#define MAX_INPUT (1024 * 1024)

static int64_t monotonic_ms(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t))
        return -1;
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

static size_t next_start(const unsigned char *data, size_t length, size_t begin)
{
    for (size_t i = begin; i + 3 < length; ++i) {
        if (!data[i] && !data[i + 1] &&
            (data[i + 2] == 1 || (!data[i + 2] && data[i + 3] == 1)))
            return i;
    }
    return length;
}

static int write_plane(FILE *output, const char *data, int stride, int width, int height)
{
    for (int row = 0; row < height; ++row)
        if (fwrite(data + row * stride, 1, (size_t)width, output) != (size_t)width)
            return -1;
    return 0;
}

static int drain(VideoDecoder *decoder, struct ScMemOpsS *memory, FILE *output, unsigned *count)
{
    VideoPicture *picture;
    while ((picture = RequestPicture(decoder, 0)) != NULL) {
        int valid = picture->ePixelFormat == PIXEL_FORMAT_YUV_PLANER_420 &&
            picture->nWidth == WIDTH && picture->nHeight == HEIGHT &&
            picture->nLineStride >= WIDTH && picture->nLineStride <= 4096 &&
            !(picture->nLineStride & 1) && !picture->nTopOffset && !picture->nLeftOffset &&
            picture->pData0 && picture->pData1 && picture->pData2 &&
            !picture->bFrameErrorFlag && *count < EXPECTED_FRAMES;
        if (*count == 0 || !valid) {
            fprintf(stderr, "picture format=%d size=%dx%d stride=%d crop=%d,%d,%d,%d "
                    "planes=%d,%d,%d error=%d pts=%" PRId64 "\n",
                    picture->ePixelFormat, picture->nWidth, picture->nHeight,
                    picture->nLineStride, picture->nLeftOffset, picture->nTopOffset,
                    picture->nRightOffset, picture->nBottomOffset,
                    picture->pData0 != NULL, picture->pData1 != NULL, picture->pData2 != NULL,
                    picture->bFrameErrorFlag, picture->nPts);
        }
        if (!valid) {
            ReturnPicture(decoder, picture);
            fprintf(stderr, "Unexpected picture contract\n");
            return -1;
        }
        int y_size = picture->nLineStride * HEIGHT;
        CdcMemFlushCache(memory, picture->pData0, y_size);
        CdcMemFlushCache(memory, picture->pData1, y_size / 4);
        CdcMemFlushCache(memory, picture->pData2, y_size / 4);
        int failed = write_plane(output, picture->pData0, picture->nLineStride, WIDTH, HEIGHT) ||
            write_plane(output, picture->pData1, picture->nLineStride / 2, WIDTH / 2, HEIGHT / 2) ||
            write_plane(output, picture->pData2, picture->nLineStride / 2, WIDTH / 2, HEIGHT / 2);
        int returned = ReturnPicture(decoder, picture);
        if (failed || returned < 0) {
            fprintf(stderr, "Picture write/return failed\n");
            return -1;
        }
        ++*count;
    }
    return 0;
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "Usage: %s H264_320x256_24_FRAME_INPUT NEW_YUV420P_OUTPUT\n", argv[0]);
        return EXIT_FAILURE;
    }
    int status = EXIT_FAILURE, opened = 0;
    unsigned submitted = 0, pictures = 0, calls = 0, idle = 0;
    int last = -1;
    FILE *input = fopen(argv[1], "rb"), *output = NULL;
    unsigned char *data = NULL;
    struct ScMemOpsS *memory = NULL;
    VideoDecoder *decoder = NULL;
    if (!input || fseek(input, 0, SEEK_END))
        goto cleanup;
    long length = ftell(input);
    if (length <= 0 || length > MAX_INPUT || fseek(input, 0, SEEK_SET))
        goto cleanup;
    data = malloc((size_t)length);
    if (!data || fread(data, 1, (size_t)length, input) != (size_t)length || next_start(data, (size_t)length, 0) != 0)
        goto cleanup;
    output = fopen(argv[2], "wbx");
    if (!output)
        goto cleanup;
    AddVDPlugin();
    memory = MemAdapterGetOpsS();
    if (!memory || CdcMemOpen(memory) < 0)
        goto cleanup;
    opened = 1;
    decoder = CreateVideoDecoder();
    if (!decoder)
        goto cleanup;
    VideoStreamInfo stream = {
        .eCodecFormat = VIDEO_CODEC_FORMAT_H264, .nWidth = WIDTH, .nHeight = HEIGHT,
        .nFrameRate = 30000, .bIsFramePackage = 0
    };
    VConfig config = {
        .eOutputPixelFormat = PIXEL_FORMAT_YUV_PLANER_420,
        .nVbvBufferSize = MAX_INPUT, .nAlignStride = 16,
        .nDecodeSmoothFrameBufferNum = 3, .memops = memory
    };
    if (InitializeVideoDecoder(decoder, &stream, &config) < 0)
        goto cleanup;

    for (size_t begin = 0; begin < (size_t)length;) {
        size_t prefix = data[begin + 2] == 1 ? 3 : 4;
        size_t end = next_start(data, (size_t)length, begin + prefix);
        int bytes = (int)(end - begin), first_size = 0, ring_size = 0;
        char *first = NULL, *ring = NULL;
        if (RequestVideoStreamBuffer(decoder, bytes, &first, &first_size, &ring, &ring_size, 0) ||
            first_size < 0 || ring_size < 0 || first_size + ring_size < bytes || !first) {
            fprintf(stderr, "Stream buffer allocation failed at NAL %u\n", submitted);
            goto cleanup;
        }
        int first_bytes = first_size < bytes ? first_size : bytes;
        memcpy(first, data + begin, (size_t)first_bytes);
        if (first_bytes < bytes) {
            if (!ring)
                goto cleanup;
            memcpy(ring, data + begin + first_bytes, (size_t)(bytes - first_bytes));
        }
        VideoStreamDataInfo packet = {
            .pData = first, .nLength = bytes, .nPts = -1, .nPcr = -1,
            .bIsFirstPart = 1, .bIsLastPart = 1, .nID = (int)submitted,
            .nStreamIndex = 0, .bValid = 1
        };
        if (SubmitVideoStreamData(decoder, &packet, 0) < 0)
            goto cleanup;
        ++submitted;
        begin = end;
    }
    int64_t deadline = monotonic_ms() + 10000;
    while (calls < 4096 && monotonic_ms() < deadline) {
        unsigned before = pictures;
        last = DecodeVideoStream(decoder, 1, 0, 0, 0);
        ++calls;
        if (last < 0 || drain(decoder, memory, output, &pictures))
            goto cleanup;
        int empty = VideoStreamDataSize(decoder, 0) == 0 && ValidPictureNum(decoder, 0) == 0;
        if (last == VDECODE_RESULT_NO_BITSTREAM && empty && pictures == before) {
            ++idle;
            if (pictures == EXPECTED_FRAMES && idle >= 20)
                break;
            const struct timespec pause = {.tv_sec = 0, .tv_nsec = 1000000};
            nanosleep(&pause, NULL);
        } else {
            idle = 0;
        }
    }
    if (drain(decoder, memory, output, &pictures) || pictures != EXPECTED_FRAMES || idle < 20 || fflush(output))
        goto cleanup;
    status = EXIT_SUCCESS;
cleanup:
    fprintf(stderr, "decoder result=%s nals=%u pictures=%u calls=%u last=%d idle=%u errno=%d\n",
            status ? "fail" : "pass", submitted, pictures, calls, last, idle, errno);
    if (decoder)
        DestroyVideoDecoder(decoder);
    if (opened)
        CdcMemClose(memory);
    if (output && fclose(output))
        status = EXIT_FAILURE;
    if (input)
        fclose(input);
    free(data);
    if (!status)
        puts("{\"status\":\"pass\",\"frames\":24,\"width\":320,\"height\":256,\"format\":\"yuv420p\",\"software_pixel_validation_required\":true}");
    return status;
}
