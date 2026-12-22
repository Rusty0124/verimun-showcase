/* stb_image zlib + PNG, STB.6 interop (the reviewer's ruling on the run-of-record script text r1): an independent C
 * program that sees only stb_image.h's public declarations (no STB_IMAGE_IMPLEMENTATION here), built twice by the
 * check: against the C (driver/stb/stb_impl.c, the zero build) and against the port (the shim's staticlib and
 * c_fallback.o). For each corpus file it calls the claimed public API and writes every result (return, x, y, comp,
 * the failure reason, the output bytes) to <out dir>/<index>.out. The check compares the two builds' outputs byte for
 * byte; any difference is STB.6 FAIL.
 *
 * The calls, on each file: stbi_load_from_memory at req_comp 0 and 4, stbi_load_16_from_memory, stbi_load_from_callbacks
 * (reads of at most 64 bytes), stbi_load (the path), stbi_load_from_file, stbi_info_from_memory, _from_callbacks and
 * _from_file, stbi_is_16_bit_from_memory; and the six zlib forms on the file's IDAT stream (the concatenated IDAT
 * chunks, a zlib stream for a PNG; empty for a file with none). No setter is called: the defaults hold throughout.
 * argv: <out dir> <file>...
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "stb_image.h"

static FILE *out;

static void rec(const char *call, long ret, int x, int y, int comp, const void *bytes, size_t n, int failed)
{
    const char *r = failed ? stbi_failure_reason() : NULL;
    fprintf(out, "%s ret %ld x %d y %d comp %d reason %s bytes %zu\n", call, ret, x, y, comp, r ? r : "-", n);
    if (bytes && n) fwrite(bytes, 1, n, out);
    fputc('\n', out);
}

typedef struct { const unsigned char *b; size_t n, at; } cb_t;
static int cb_read(void *u, char *d, int size)
{
    cb_t *c = u;
    size_t k = (size_t)size < 64 ? (size_t)size : 64;
    if (k > c->n - c->at) k = c->n - c->at;
    memcpy(d, c->b + c->at, k);
    c->at += k;
    return (int)k;
}
static void cb_skip(void *u, int n)
{
    cb_t *c = u;
    if (n < 0 && (size_t)(-n) > c->at) c->at = 0;
    else if (n > 0 && (size_t)n > c->n - c->at) c->at = c->n;
    else c->at = (size_t)((long)c->at + n);
}
static int cb_eof(void *u) { cb_t *c = u; return c->at >= c->n; }
static const stbi_io_callbacks CBS = {cb_read, cb_skip, cb_eof};

/* the file's IDAT stream: the concatenated data of its IDAT chunks, walking the PNG chunk layout */
static unsigned char *idat(const unsigned char *b, size_t n, size_t *len)
{
    static const unsigned char sig[8] = {137, 80, 78, 71, 13, 10, 26, 10};
    unsigned char *o = NULL;
    size_t on = 0, at = 8;
    *len = 0;
    if (n < 8 || memcmp(b, sig, 8)) return NULL;
    while (at + 12 <= n) {
        size_t l = ((size_t)b[at] << 24) | ((size_t)b[at + 1] << 16) | ((size_t)b[at + 2] << 8) | b[at + 3];
        if (l > n - at - 12) break;
        if (!memcmp(b + at + 4, "IDAT", 4)) {
            unsigned char *q = realloc(o, on + l + 1);
            if (!q) break;
            o = q;
            memcpy(o + on, b + at + 8, l);
            on += l;
        }
        at += 12 + l;
    }
    *len = on;
    return o;
}

static void one(const char *path, const char *outpath)
{
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "interop: can't open %s\n", path); exit(2); }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    unsigned char *b = malloc((size_t)n + 1);
    if (!b || fread(b, 1, (size_t)n, f) != (size_t)n) { fprintf(stderr, "interop: can't read %s\n", path); exit(2); }
    fclose(f);
    out = fopen(outpath, "wb");
    if (!out) { fprintf(stderr, "interop: can't write %s\n", outpath); exit(2); }
    int len = (int)n, x, y, c;

    for (int req = 0; req <= 4; req += 4) {
        x = y = c = -1;
        unsigned char *p = stbi_load_from_memory(b, len, &x, &y, &c, req);
        rec(req ? "load_from_memory_req4" : "load_from_memory_req0", p != NULL, x, y, c, p,
            p ? (size_t)x * y * (req ? req : c) : 0, p == NULL);
        stbi_image_free(p);
    }
    x = y = c = -1;
    stbi_us *p16 = stbi_load_16_from_memory(b, len, &x, &y, &c, 0);
    rec("load_16_from_memory", p16 != NULL, x, y, c, p16, p16 ? (size_t)x * y * c * 2 : 0, p16 == NULL);
    stbi_image_free(p16);
    {
        cb_t cb = {b, (size_t)n, 0};
        x = y = c = -1;
        unsigned char *p = stbi_load_from_callbacks(&CBS, &cb, &x, &y, &c, 0);
        rec("load_from_callbacks", p != NULL, x, y, c, p, p ? (size_t)x * y * c : 0, p == NULL);
        stbi_image_free(p);
    }
    x = y = c = -1;
    unsigned char *pp = stbi_load(path, &x, &y, &c, 0);
    rec("load", pp != NULL, x, y, c, pp, pp ? (size_t)x * y * c : 0, pp == NULL);
    stbi_image_free(pp);
    {
        FILE *g = fopen(path, "rb");
        x = y = c = -1;
        unsigned char *p = g ? stbi_load_from_file(g, &x, &y, &c, 0) : NULL;
        long pos = g ? ftell(g) : -1;
        rec("load_from_file", p != NULL, x, y, c, p, p ? (size_t)x * y * c : 0, p == NULL);
        fprintf(out, "load_from_file position %ld\n", pos);
        stbi_image_free(p);
        if (g) fclose(g);
    }
    x = y = c = -1;
    int r = stbi_info_from_memory(b, len, &x, &y, &c);
    rec("info_from_memory", r, x, y, c, NULL, 0, !r);
    {
        cb_t cb = {b, (size_t)n, 0};
        x = y = c = -1;
        r = stbi_info_from_callbacks(&CBS, &cb, &x, &y, &c);
        rec("info_from_callbacks", r, x, y, c, NULL, 0, !r);
    }
    {
        FILE *g = fopen(path, "rb");
        x = y = c = -1;
        r = g ? stbi_info_from_file(g, &x, &y, &c) : 0;
        long pos = g ? ftell(g) : -1;
        rec("info_from_file", r, x, y, c, NULL, 0, !r);
        fprintf(out, "info_from_file position %ld\n", pos);
        if (g) fclose(g);
    }
    r = stbi_is_16_bit_from_memory(b, len);
    rec("is_16_bit_from_memory", r, 0, 0, 0, NULL, 0, 0);

    size_t zn;
    unsigned char *z = idat(b, (size_t)n, &zn);
    const char *zb = z ? (const char *)z : "";
    int zl = (int)zn, ol;
    char *o;
    ol = -1; o = stbi_zlib_decode_malloc(zb, zl, &ol);
    rec("zlib_decode_malloc", o != NULL, ol, 0, 0, o, o ? (size_t)ol : 0, o == NULL); free(o);
    ol = -1; o = stbi_zlib_decode_malloc_guesssize(zb, zl, 16, &ol);
    rec("zlib_decode_malloc_guesssize", o != NULL, ol, 0, 0, o, o ? (size_t)ol : 0, o == NULL); free(o);
    ol = -1; o = stbi_zlib_decode_malloc_guesssize_headerflag(zb, zl, 16, &ol, 1);
    rec("zlib_decode_malloc_guesssize_headerflag", o != NULL, ol, 0, 0, o, o ? (size_t)ol : 0, o == NULL); free(o);
    ol = -1; o = stbi_zlib_decode_noheader_malloc(zl > 2 ? zb + 2 : zb, zl > 2 ? zl - 2 : zl, &ol);
    rec("zlib_decode_noheader_malloc", o != NULL, ol, 0, 0, o, o ? (size_t)ol : 0, o == NULL); free(o);
    {
        static char buf[1 << 22];
        int k = stbi_zlib_decode_buffer(buf, (int)sizeof buf, zb, zl);
        rec("zlib_decode_buffer", k, 0, 0, 0, buf, k > 0 ? (size_t)k : 0, k < 0);
        k = stbi_zlib_decode_noheader_buffer(buf, (int)sizeof buf, zl > 2 ? zb + 2 : zb, zl > 2 ? zl - 2 : zl);
        rec("zlib_decode_noheader_buffer", k, 0, 0, 0, buf, k > 0 ? (size_t)k : 0, k < 0);
    }
    free(z);
    free(b);
    fclose(out);
}

int main(int argc, char **argv)
{
    if (argc < 3) { fprintf(stderr, "usage: interop <out dir> <file>...\n"); return 2; }
    char outpath[4096];
    for (int i = 2; i < argc; i++) {
        snprintf(outpath, sizeof outpath, "%s/%06d.out", argv[1], i - 2);
        one(argv[i], outpath);
    }
    return 0;
}
