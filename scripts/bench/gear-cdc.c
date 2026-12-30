/* Measurement-only Gear CDC prototype. Not casync/desync format or production updater code. */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static uint64_t splitmix(uint64_t *s) {
    uint64_t z = (*s += UINT64_C(0x9e3779b97f4a7c15));
    z = (z ^ (z >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
    z = (z ^ (z >> 27)) * UINT64_C(0x94d049bb133111eb);
    return z ^ (z >> 31);
}

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    char *end;
    errno = 0;
    unsigned long avg = strtoul(argv[2], &end, 10);
    if (errno || *end || avg < 4096 || avg > 1048576 || (avg & (avg - 1))) return 2;
    FILE *f = fopen(argv[1], "rb");
    if (!f) return 2;
    uint64_t table[256], seed = UINT64_C(0x4c756d656e4f5331), h = 0, offset = 0;
    for (unsigned i = 0; i < 256; ++i) table[i] = splitmix(&seed);
    unsigned char buf[1 << 20];
    uint32_t length = 0;
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, f)) != 0) {
        for (size_t i = 0; i < n; ++i) {
            h = (h << 1) + table[buf[i]];
            ++length;
            if (length >= avg / 4 && (!(h & (avg - 1)) || length >= avg * 4)) {
                if (printf("%" PRIu64 " %" PRIu32 "\n", offset, length) < 0) return 1;
                offset += length;
                length = 0;
                h = 0;
            }
        }
    }
    if (ferror(f)) return 1;
    if (length && printf("%" PRIu64 " %" PRIu32 "\n", offset, length) < 0) return 1;
    if (fclose(f) || fflush(stdout)) return 1;
    return 0;
}
