/* verimun-check's stb shim unit program (the reviewer's seven unit tests; tests/test_stb_shim_unit.py). Linked like
 * S-E's fuzz binary: fuzz/stb/oracle.c (the plain C, renamed oc_*), the shim's c_fallback.o and its staticlib
 * (stbi_*). No test path is in the shim: the cases that an honest core can't reach run on a patched core copy
 * (tests/fixtures/stb_shim_patches/).
 *
 * argv: a sequence of ops, run in order in this one process (so the flags and the reason slots carry between ops as
 * they do in a caller), each `op[:arg]=file` or `op:value` for a setter. Every op runs on both sides, the C first, and
 * prints one line:  <i> <op> C <ret> <x> <y> <comp> <fnv64 of the bytes or -> <reason> | P <same for the port>
 * A setter prints `<i> <op> set`. The callback ops read at most <arg> bytes per call (the gen_stb CHUNKS idea).
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "stb_image.h"

#define OC(ret, name, args) ret oc_##name args;
OC(unsigned char *, stbi_load_from_memory, (unsigned char const *, int, int *, int *, int *, int))
OC(unsigned char *, stbi_load_from_callbacks, (stbi_io_callbacks const *, void *, int *, int *, int *, int))
OC(stbi_us *, stbi_load_16_from_memory, (unsigned char const *, int, int *, int *, int *, int))
OC(int, stbi_info_from_memory, (unsigned char const *, int, int *, int *, int *))
OC(int, stbi_info_from_callbacks, (stbi_io_callbacks const *, void *, int *, int *, int *))
OC(int, stbi_is_16_bit_from_memory, (unsigned char const *, int))
OC(const char *, stbi_failure_reason, (void))
OC(void, stbi_image_free, (void *))
OC(void, stbi_set_flip_vertically_on_load, (int))
OC(void, stbi_set_flip_vertically_on_load_thread, (int))
OC(void, stbi_set_unpremultiply_on_load, (int))
OC(void, stbi_set_unpremultiply_on_load_thread, (int))
OC(void, stbi_convert_iphone_png_to_rgb, (int))
OC(void, stbi_convert_iphone_png_to_rgb_thread, (int))

typedef struct { const unsigned char *b; size_t n, at, chunk; } cbs;
static int cb_read(void *u, char *d, int size)
{
    cbs *c = u;
    size_t k = (size_t)size;
    if (c->chunk && k > c->chunk) k = c->chunk;
    if (k > c->n - c->at) k = c->n - c->at;
    memcpy(d, c->b + c->at, k);
    c->at += k;
    return (int)k;
}
static void cb_skip(void *u, int n)
{
    cbs *c = u;
    if (n < 0 && (size_t)(-n) > c->at) c->at = 0;
    else if (n > 0 && (size_t)n > c->n - c->at) c->at = c->n;
    else c->at = (size_t)((long)c->at + n);
}
static int cb_eof(void *u) { cbs *c = u; return c->at >= c->n; }
static const stbi_io_callbacks CBS = {cb_read, cb_skip, cb_eof};

static unsigned char *slurp(const char *p, size_t *n)
{
    FILE *f = fopen(p, "rb");
    if (!f) { fprintf(stderr, "unit: can't open %s\n", p); exit(2); }
    fseek(f, 0, SEEK_END);
    long k = ftell(f);
    fseek(f, 0, SEEK_SET);
    unsigned char *b = malloc((size_t)k + 1);
    if (fread(b, 1, (size_t)k, f) != (size_t)k) { fprintf(stderr, "unit: short read %s\n", p); exit(2); }
    fclose(f);
    *n = (size_t)k;
    return b;
}

static uint64_t fnv(const void *p, size_t n)
{
    const unsigned char *d = p;
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) { h ^= d[i]; h *= 1099511628211ULL; }
    return h;
}

static void side(char tag, long ret, int x, int y, int c, const void *px, size_t n, const char *why)
{
    if (px) printf(" %c %ld %d %d %d %016llx %s", tag, ret, x, y, c, (unsigned long long)fnv(px, n), why ? why : "(null)");
    else printf(" %c %ld %d %d %d - %s", tag, ret, x, y, c, why ? why : "(null)");
}

#define SENT (-7)

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    for (int i = 1; i < argc; i++) {
        char op[64] = {0}, arg[64] = {0};
        const char *eq = strchr(argv[i], '='), *colon = strchr(argv[i], ':');
        size_t ol = (size_t)((colon && (!eq || colon < eq)) ? colon - argv[i] : eq ? eq - argv[i] : (long)strlen(argv[i]));
        memcpy(op, argv[i], ol < 63 ? ol : 63);
        if (colon && (!eq || colon < eq)) {
            size_t al = (size_t)(eq ? eq - colon - 1 : (long)strlen(colon + 1));
            memcpy(arg, colon + 1, al < 63 ? al : 63);
        }
        int v = atoi(arg);
        printf("%d %s", i, op);
#define SET(name) if (!strcmp(op, #name)) { oc_stbi_##name(v); stbi_##name(v); printf(" set\n"); continue; }
        SET(set_flip_vertically_on_load) SET(set_flip_vertically_on_load_thread)
        SET(set_unpremultiply_on_load) SET(set_unpremultiply_on_load_thread)
        SET(convert_iphone_png_to_rgb) SET(convert_iphone_png_to_rgb_thread)
        if (!eq) { printf(" ?\n"); return 2; }
        size_t n;
        unsigned char *b = slurp(eq + 1, &n);
        int len = (int)n;
        int x1 = SENT, y1 = SENT, c1 = SENT, x2 = SENT, y2 = SENT, c2 = SENT;
        if (!strcmp(op, "load") || !strcmp(op, "loadcb")) {
            int cb = !strcmp(op, "loadcb");
            cbs s1 = {b, n, 0, (size_t)v}, s2 = {b, n, 0, (size_t)v};
            unsigned char *a = cb ? oc_stbi_load_from_callbacks(&CBS, &s1, &x1, &y1, &c1, 0) : oc_stbi_load_from_memory(b, len, &x1, &y1, &c1, 0);
            side('C', a != NULL, x1, y1, c1, a, a ? (size_t)x1 * y1 * c1 : 0, a ? NULL : oc_stbi_failure_reason());
            printf(" |");
            unsigned char *p = cb ? stbi_load_from_callbacks(&CBS, &s2, &x2, &y2, &c2, 0) : stbi_load_from_memory(b, len, &x2, &y2, &c2, 0);
            side('P', p != NULL, x2, y2, c2, p, p ? (size_t)x2 * y2 * c2 : 0, p ? NULL : stbi_failure_reason());
            oc_stbi_image_free(a);
            stbi_image_free(p);
        } else if (!strcmp(op, "info") || !strcmp(op, "infocb")) {
            int cb = !strcmp(op, "infocb");
            cbs s1 = {b, n, 0, (size_t)v}, s2 = {b, n, 0, (size_t)v};
            int r1 = cb ? oc_stbi_info_from_callbacks(&CBS, &s1, &x1, &y1, &c1) : oc_stbi_info_from_memory(b, len, &x1, &y1, &c1);
            side('C', r1, x1, y1, c1, NULL, 0, r1 ? NULL : oc_stbi_failure_reason());
            printf(" |");
            int r2 = cb ? stbi_info_from_callbacks(&CBS, &s2, &x2, &y2, &c2) : stbi_info_from_memory(b, len, &x2, &y2, &c2);
            side('P', r2, x2, y2, c2, NULL, 0, r2 ? NULL : stbi_failure_reason());
        } else if (!strcmp(op, "is16")) {
            int r1 = oc_stbi_is_16_bit_from_memory(b, len);
            side('C', r1, 0, 0, 0, NULL, 0, oc_stbi_failure_reason());
            printf(" |");
            int r2 = stbi_is_16_bit_from_memory(b, len);
            side('P', r2, 0, 0, 0, NULL, 0, stbi_failure_reason());
        } else {
            printf(" ?\n");
            return 2;
        }
        printf("\n");
        free(b);
    }
    return 0;
}
