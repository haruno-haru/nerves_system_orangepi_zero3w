#define _GNU_SOURCE
#include <errno.h>
#include <linux/if_alg.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

static void fail(const char *what)
{
    fprintf(stderr, "%s: %s\n", what, strerror(errno));
    exit(1);
}

static void require(int condition, const char *what)
{
    if (!condition) {
        fprintf(stderr, "%s\n", what);
        exit(1);
    }
}

static size_t unhex(const char *hex, uint8_t *output, size_t capacity)
{
    size_t length = strlen(hex);
    const char *digits = "0123456789abcdef";
    require(length % 2 == 0 && length / 2 <= capacity, "Invalid vector length");
    for (size_t i = 0; i < length / 2; ++i) {
        const char *a = strchr(digits, hex[2 * i]);
        const char *b = strchr(digits, hex[2 * i + 1]);
        require(a && b, "Invalid vector byte");
        output[i] = (uint8_t)(((a - digits) << 4) | (b - digits));
    }
    return length / 2;
}

static int transform(const char *type, const char *driver, const uint8_t *key, size_t size)
{
    struct sockaddr_alg address = {.salg_family = AF_ALG};
    int fd = socket(AF_ALG, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    if (fd < 0)
        fail("socket(AF_ALG)");
    require(strlen(type) < sizeof(address.salg_type) &&
            strlen(driver) < sizeof(address.salg_name), "Algorithm name too long");
    memcpy(address.salg_type, type, strlen(type) + 1);
    memcpy(address.salg_name, driver, strlen(driver) + 1);
    if (bind(fd, (struct sockaddr *)&address, sizeof(address)) < 0)
        fail("bind exact algorithm");
    if (size && setsockopt(fd, SOL_ALG, ALG_SET_KEY, key, (socklen_t)size) < 0)
        fail("ALG_SET_KEY");
    return fd;
}

static int operation(int transform_fd)
{
    struct timeval timeout = {.tv_sec = 12};
    int fd = accept4(transform_fd, NULL, NULL, SOCK_CLOEXEC);
    if (fd < 0)
        fail("accept AF_ALG operation");
    if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0 ||
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) < 0)
        fail("set operation deadline");
    return fd;
}

static void receive_exact(int fd, const uint8_t *expected, size_t size)
{
    uint8_t guarded[32 + 4096 + 32];
    require(size <= 4096, "Output exceeds diagnostic bound");
    memset(guarded, 0xa7, sizeof(guarded));
    ssize_t count = recv(fd, guarded + 32, size, MSG_WAITALL);
    if (count < 0)
        fail("receive AF_ALG result");
    require((size_t)count == size, "Short AF_ALG result");
    if (memcmp(guarded + 32, expected, size) != 0) {
        fprintf(stderr, "Known-answer mismatch\nExpected:");
        for (size_t i = 0; i < size && i < 64; ++i)
            fprintf(stderr, "%02x", expected[i]);
        fprintf(stderr, "\nActual:  ");
        for (size_t i = 0; i < size && i < 64; ++i)
            fprintf(stderr, "%02x", guarded[32 + i]);
        fprintf(stderr, "\n");
        exit(1);
    }
    for (size_t i = 0; i < sizeof(guarded); ++i)
        if (i < 32 || i >= 32 + size)
            require(guarded[i] == 0xa7, "Output guard changed");
}

static void cipher(int tfm, uint32_t direction, const uint8_t *iv,
                   const uint8_t *input, const uint8_t *expected, size_t size,
                   size_t first_read)
{
    union {
        struct cmsghdr alignment;
        uint8_t bytes[CMSG_SPACE(sizeof(uint32_t)) +
                      CMSG_SPACE(sizeof(struct af_alg_iv) + 16)];
    } control = {0};
    struct iovec vector = {.iov_base = (void *)input, .iov_len = size};
    struct msghdr message = {.msg_iov = &vector, .msg_iovlen = 1,
                            .msg_control = control.bytes, .msg_controllen = sizeof(control.bytes)};
    struct cmsghdr *header = CMSG_FIRSTHDR(&message);
    header->cmsg_level = SOL_ALG;
    header->cmsg_type = ALG_SET_OP;
    header->cmsg_len = CMSG_LEN(sizeof(direction));
    memcpy(CMSG_DATA(header), &direction, sizeof(direction));
    header = CMSG_NXTHDR(&message, header);
    require(header != NULL, "Missing IV control space");
    header->cmsg_level = SOL_ALG;
    header->cmsg_type = ALG_SET_IV;
    header->cmsg_len = CMSG_LEN(sizeof(struct af_alg_iv) + 16);
    struct af_alg_iv *value = (struct af_alg_iv *)CMSG_DATA(header);
    value->ivlen = 16;
    memcpy(value->iv, iv, 16);
    int fd = operation(tfm);
    ssize_t sent = sendmsg(fd, &message, 0);
    if (sent < 0)
        fail("send cipher input");
    require((size_t)sent == size, "Short cipher input");
    if (first_read) {
        require(first_read < size, "Invalid split read");
        receive_exact(fd, expected, first_read);
        receive_exact(fd, expected + first_read, size - first_read);
    } else {
        receive_exact(fd, expected, size);
    }
    close(fd);
}

struct vector {
    const char *name, *key, *iv, *ciphertext;
};

/* NIST SP800-38A, Appendix F.2.1/F.2.5/F.5.1/F.5.5. */
static const struct vector vectors[] = {
    {"cbc128", "2b7e151628aed2a6abf7158809cf4f3c", "000102030405060708090a0b0c0d0e0f",
     "7649abac8119b246cee98e9b12e9197d5086cb9b507219ee95db113a917678b2"
     "73bed6b8e3c1743b7116e69e222295163ff1caa1681fac09120eca307586e1a7"},
    {"cbc256", "603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4",
     "000102030405060708090a0b0c0d0e0f",
     "f58c4c04d6e5f1ba779eabfb5f7bfbd69cfc4e967edb808d679f777bc6702c7d"
     "39f23369a9d9bacfa530e26304231461b2eb05e2c39be9fcda6c19078c6a9d1b"},
    {"ctr128", "2b7e151628aed2a6abf7158809cf4f3c", "f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff",
     "874d6191b620e3261bef6864990db6ce9806f66b7970fdff8617187bb9fffdff"
     "5ae4df3edbd5d35e5b4f09020db03eab1e031dda2fbe03d1792170a0f3009cee"},
    {"ctr256", "603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4",
     "f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff",
     "601ec313775789a5b7a7f504bbf3d228f443e3ca4d62b59aca84e990cacaf5c5"
     "2b0930daa23de94ce87017ba2d84988ddfc9c58db67aada613c2dd08457941a6"}
};

static void hash_case(int tfm, const uint8_t *input, size_t size, const char *digest)
{
    uint8_t expected[32];
    require(unhex(digest, expected, sizeof(expected)) == sizeof(expected), "Invalid SHA256 vector");
    int fd = operation(tfm);
    ssize_t sent = send(fd, input, size, 0);
    if (sent < 0)
        fail("send hash input");
    require((size_t)sent == size, "Short hash input");
    receive_exact(fd, expected, sizeof(expected));
    close(fd);
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "Usage: %s EXACT_DRIVER {cbc128|cbc256|ctr128[-contract]|ctr256[-contract]|sha256[-abc|-blocks|-empty]}\n", argv[0]);
        return 2;
    }
    alarm(30);
    int all_hashes = strcmp(argv[2], "sha256") == 0;
    int hash_abc = strcmp(argv[2], "sha256-abc") == 0;
    int hash_blocks = strcmp(argv[2], "sha256-blocks") == 0;
    int hash_empty = strcmp(argv[2], "sha256-empty") == 0;
    if (all_hashes || hash_abc || hash_blocks || hash_empty) {
        uint8_t input[4096];
        for (size_t i = 0; i < sizeof(input); ++i)
            input[i] = (uint8_t)(i * 73 + 19);
        int tfm = transform("hash", argv[1], NULL, 0);
        if (all_hashes || hash_abc)
            hash_case(tfm, (const uint8_t *)"abc", 3,
                      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        if (all_hashes || hash_blocks)
            hash_case(tfm, input, sizeof(input),
                      "f965b526538d757ca2d6114af6517c57cbcb3650b71d8cfb92046a04ef2f566b");
        if (all_hashes || hash_empty)
            hash_case(tfm, (const uint8_t *)"", 0,
                      "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        close(tfm);
        printf("PASS %s: selected SHA256 known answers\n", argv[2]);
        return 0;
    }
    for (size_t i = 0; i < sizeof(vectors) / sizeof(vectors[0]); ++i) {
        const struct vector *v = &vectors[i];
        int contract = strncmp(v->name, "ctr", 3) == 0 &&
                       strlen(argv[2]) == strlen(v->name) + strlen("-contract") &&
                       strncmp(argv[2], v->name, strlen(v->name)) == 0 &&
                       strcmp(argv[2] + strlen(v->name), "-contract") == 0;
        if (strcmp(argv[2], v->name) != 0 && !contract)
            continue;
        uint8_t key[32], iv[16], plain[64], encrypted[64];
        size_t key_size = unhex(v->key, key, sizeof(key));
        require(unhex(v->iv, iv, sizeof(iv)) == sizeof(iv), "Invalid IV");
        require(unhex(v->ciphertext, encrypted, sizeof(encrypted)) == sizeof(encrypted), "Invalid ciphertext");
        require(unhex("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51"
                      "30c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710",
                      plain, sizeof(plain)) == sizeof(plain), "Invalid plaintext");
        int tfm = transform("skcipher", argv[1], key, key_size);
        cipher(tfm, ALG_OP_ENCRYPT, iv, plain, encrypted, sizeof(plain), 0);
        cipher(tfm, ALG_OP_DECRYPT, iv, encrypted, plain, sizeof(plain), 0);
        if (contract) {
            const size_t lengths[] = {0, 1, 15, 17, 31, 33, 63};
            for (size_t j = 0; j < sizeof(lengths) / sizeof(lengths[0]); ++j) {
                cipher(tfm, ALG_OP_ENCRYPT, iv, plain, encrypted, lengths[j], 0);
                cipher(tfm, ALG_OP_DECRYPT, iv, encrypted, plain, lengths[j], 0);
            }
            uint8_t next_iv[16];
            memcpy(next_iv, iv, sizeof(next_iv));
            for (size_t j = sizeof(next_iv); j > 0; --j)
                if (++next_iv[j - 1] != 0)
                    break;
            cipher(tfm, ALG_OP_ENCRYPT, next_iv, plain + 16, encrypted + 16, 48, 0);
            cipher(tfm, ALG_OP_DECRYPT, next_iv, encrypted + 16, plain + 16, 48, 0);
            cipher(tfm, ALG_OP_ENCRYPT, iv, plain, encrypted, sizeof(plain), 16);
            cipher(tfm, ALG_OP_DECRYPT, iv, encrypted, plain, sizeof(plain), 16);
        }
        close(tfm);
        printf("PASS %s: %s\n", argv[2], contract ?
               "reused transform, partial lengths, fresh IV and split-read answers" :
               "64-byte independent encryption and decryption answers");
        return 0;
    }
    fprintf(stderr, "Unknown suite\n");
    return 2;
}
