// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Kiboto Authors
//
// Offline KBSA v1 checker (FORMAT.md) for the one geometry of the shipped assets.
//
//   kbsa_check --verify clip.kbsa
//   kbsa_check --dump clip.kbsa frames.bgrx     (frames.bgrx must not exist yet)
//
// It checks that the input path is a regular file before opening, then checks the
// opened file again before reading. For --dump it creates one new file, refusing
// existing output paths. It has no display or playback code. Memory is one frame.
//
//   cc -std=c11 -O2 -Wall -Wextra -Werror -o kbsa_check kbsa_check.c

#define _DARWIN_C_SOURCE
#define _DEFAULT_SOURCE
#define _POSIX_C_SOURCE 200809L

#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#define W 640
#define H 172
#define PIXELS (W * H)
#define MAX_BODY (32u * 1024u * 1024u)
#define MAX_FRAMES 18000u
#define MAX_FPS 120u

static uint8_t pixels[PIXELS * 4];
static const char *unfinished; // an output file we created and must remove on failure

static void fail(const char *why) {
    fprintf(stderr, "kbsa_check: %s\n", why);
    if (unfinished) remove(unfinished);
    exit(1);
}

static unsigned le16(const uint8_t *p) { return p[0] | (unsigned)p[1] << 8; }
static uint32_t le32(const uint8_t *p) { return le16(p) | (uint32_t)le16(p + 2) << 16; }

static uint32_t crc_step(uint32_t crc, const uint8_t *p, size_t n) {
    while (n--) {
        crc ^= *p++;
        for (int i = 0; i < 8; i++) crc = (crc >> 1) ^ ((0u - (crc & 1u)) & 0xedb88320u);
    }
    return crc;
}

typedef struct {
    FILE *f;
    uint32_t count, bytes, crc;
} Clip;

static void exact(FILE *f, void *p, size_t n) {
    if (fread(p, 1, n, f) != n) fail("truncated input");
}

static Clip open_clip(const char *path) {
    Clip c = {0};
    uint8_t h[32];
    struct stat st;
    if (stat(path, &st)) fail("cannot stat clip");
    if (!S_ISREG(st.st_mode)) fail("input path is not a regular file");
    // O_NONBLOCK and fstat also guard a path replaced after the preliminary check.
    int fd = open(path, O_RDONLY | O_NONBLOCK);
    if (fd < 0) fail("cannot open clip");
    if (fstat(fd, &st) || !S_ISREG(st.st_mode)) fail("clip is not a regular file");
    c.f = fdopen(fd, "rb");
    if (!c.f) fail("cannot open clip");
    exact(c.f, h, sizeof(h));
    if (memcmp(h, "KBSA", 4) || le16(h + 4) != 1 || le16(h + 6) != 32) fail("unsupported header");
    if (le16(h + 8) != W || le16(h + 10) != H) fail("unsupported geometry");
    uint32_t num = le16(h + 12), den = le16(h + 14), flags = le32(h + 20);
    c.count = le32(h + 16);
    c.bytes = le32(h + 24);
    c.crc = le32(h + 28);
    if (!num || !den || num > MAX_FPS * den) fail("unsupported frame rate");
    if (!c.count || c.count > MAX_FRAMES) fail("unsupported frame count");
    if (flags != 1 && flags != 2) fail("unsupported flags");
    if (c.bytes > MAX_BODY) fail("body is too large");
    return c;
}

static void decode_frame(Clip *c, uint32_t index, uint32_t *remaining, uint32_t *crc) {
    uint8_t b[4];
    if (*remaining < 4) fail("missing frame length");
    exact(c->f, b, 4);
    *crc = crc_step(*crc, b, 4);
    *remaining -= 4;
    uint32_t left = le32(b);
    if (left > *remaining || left > PIXELS * 6u) fail("invalid frame length");
    *remaining -= left;
    uint32_t at = 0;
    while (left) {
        if (left < 2) fail("truncated operation");
        exact(c->f, b, 2);
        *crc = crc_step(*crc, b, 2);
        left -= 2;
        uint32_t op = le16(b), kind = op >> 14, n = (op & 16383) + 1;
        if (kind == 3) fail("reserved operation");
        if (!index && !kind) fail("SKIP in the first frame");
        if (n > PIXELS - at) fail("operation runs past the screen");
        uint32_t need = kind == 1 ? 4 : kind == 2 ? n * 4 : 0;
        if (need > left) fail("truncated pixel data");
        if (kind == 1) {
            exact(c->f, b, 4);
            *crc = crc_step(*crc, b, 4);
            for (uint32_t i = 0; i < n; i++) memcpy(pixels + (at + i) * 4, b, 4);
        } else if (kind == 2) {
            exact(c->f, pixels + at * 4, need);
            *crc = crc_step(*crc, pixels + at * 4, need);
        }
        left -= need;
        at += n;
    }
    if (at != PIXELS) fail("frame does not cover the screen");
}

// Decodes the whole clip, writing each frame to `out` when there is one.
static uint32_t process(const char *path, FILE *out) {
    Clip c = open_clip(path);
    uint32_t remaining = c.bytes, crc = ~0u;
    for (uint32_t i = 0; i < c.count; i++) {
        decode_frame(&c, i, &remaining, &crc);
        if (out && fwrite(pixels, 1, sizeof(pixels), out) != sizeof(pixels)) fail("cannot write output");
    }
    if (remaining || fgetc(c.f) != EOF) fail("trailing data");
    if ((crc ^ ~0u) != c.crc) fail("CRC mismatch");
    fclose(c.f);
    return c.count;
}

int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "--verify")) {
        printf("verified %u frames\n", (unsigned)process(argv[2], NULL));
    } else if (argc == 4 && !strcmp(argv[1], "--dump")) {
        process(argv[2], NULL); // validate everything before creating any output
        // O_EXCL: never overwrite a file, follow a link or write to an existing device.
        int fd = open(argv[3], O_WRONLY | O_CREAT | O_EXCL, 0644);
        if (fd < 0) fail("cannot create output (it must not exist yet)");
        unfinished = argv[3];
        FILE *out = fdopen(fd, "wb");
        if (!out) fail("cannot create output");
        process(argv[2], out); // checked again, in case the clip changed meanwhile
        if (fclose(out)) fail("cannot write output");
        unfinished = NULL;
    } else {
        fprintf(stderr, "usage: kbsa_check --verify clip.kbsa | --dump clip.kbsa new-output.bgrx\n");
        return 2;
    }
    return 0;
}
