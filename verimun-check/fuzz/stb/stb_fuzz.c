/* verimun-check's stb fuzz targets (S-E, DRAFT; texts b r1 §S-E, condition 6). One libFuzzer binary per target,
 * chosen at build time: -DVMC_FUZZ_PNG or -DVMC_FUZZ_ZLIB. Linked with fuzz/stb/oracle.c (the C, oc_*) and the port
 * side (the shim's staticlib and c_fallback.o, stbi_*), all under ASan.
 *
 * The in-process comparison is a FILTER ONLY: it never decides anything. An input whose answers differ (ret, x, y,
 * comp, the bytes, the reason) is written to $VMC_FUZZ_FLAGGED/<target>-<fnv64>.bin and the run goes on; a crash is
 * libFuzzer's own crash-* file. Every flagged or crash input is judged afterwards by check_stb's own comparison
 * (forked workers, rule r5's OUT_OF_DOMAIN marks), and only that judgement counts for STB.7. The fuzz output never
 * enters the run's graded seeds or corpus.
 *
 * The global flags stay at their defaults on both sides (no setter is called), so nothing carries between inputs
 * except the reason slots, which are compared after each call.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "stb_image.h"

unsigned char *oc_stbi_load_from_memory(unsigned char const *b, int len, int *x, int *y, int *comp, int req);
int oc_stbi_info_from_memory(unsigned char const *b, int len, int *x, int *y, int *comp);
int oc_stbi_is_16_bit_from_memory(unsigned char const *b, int len);
const char *oc_stbi_failure_reason(void);
void oc_stbi_image_free(void *p);
char *oc_stbi_zlib_decode_malloc(char const *b, int len, int *outlen);
char *oc_stbi_zlib_decode_noheader_malloc(char const *b, int len, int *outlen);

static void flag(const uint8_t *d, size_t n, const char *why)
{
    const char *dir = getenv("VMC_FUZZ_FLAGGED");
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) { h ^= d[i]; h *= 1099511628211ULL; }
#ifdef VMC_FUZZ_PNG
    const char *t = "png";
#else
    const char *t = "zlib";
#endif
    char path[4096];
    snprintf(path, sizeof path, "%s/%s-%016llx.bin", dir ? dir : ".", t, (unsigned long long)h);
    FILE *f = fopen(path, "wb");
    if (f) { fwrite(d, 1, n, f); fclose(f); }
    fprintf(stderr, "vmc fuzz: flagged %s (%s)\n", path, why);
}

static int same_reason(void)
{
    const char *a = oc_stbi_failure_reason(), *b = stbi_failure_reason();
    if (!a || !b) return a == b;
    return !strcmp(a, b);
}

#define SENT (-0x5a5a5a5a)

int LLVMFuzzerTestOneInput(const uint8_t *d, size_t n)
{
    if (n > (size_t)0x7fffffff) return 0;
    int len = (int)n;
#ifdef VMC_FUZZ_PNG
    int x1 = SENT, y1 = SENT, c1 = SENT, x2 = SENT, y2 = SENT, c2 = SENT;
    unsigned char *a = oc_stbi_load_from_memory(d, len, &x1, &y1, &c1, 0);
    unsigned char *b = stbi_load_from_memory(d, len, &x2, &y2, &c2, 0);
    if (!a != !b || x1 != x2 || y1 != y2 || c1 != c2) flag(d, n, "load: ret, x, y or comp");
    else if (a && memcmp(a, b, (size_t)x1 * (size_t)y1 * (size_t)c1)) flag(d, n, "load: the bytes");
    else if (!a && !same_reason()) flag(d, n, "load: the reason");
    oc_stbi_image_free(a); stbi_image_free(b);
    x1 = y1 = c1 = x2 = y2 = c2 = SENT;
    int i1 = oc_stbi_info_from_memory(d, len, &x1, &y1, &c1), i2 = stbi_info_from_memory(d, len, &x2, &y2, &c2);
    if (i1 != i2 || x1 != x2 || y1 != y2 || c1 != c2) flag(d, n, "info: ret, x, y or comp");
    else if (!i1 && !same_reason()) flag(d, n, "info: the reason");
    if (oc_stbi_is_16_bit_from_memory(d, len) != stbi_is_16_bit_from_memory(d, len)) flag(d, n, "is_16_bit");
#else
    for (int hdr = 1; hdr >= 0; hdr--) {
        int l1 = SENT, l2 = SENT;
        char *a = hdr ? oc_stbi_zlib_decode_malloc((const char *)d, len, &l1) : oc_stbi_zlib_decode_noheader_malloc((const char *)d, len, &l1);
        char *b = hdr ? stbi_zlib_decode_malloc((const char *)d, len, &l2) : stbi_zlib_decode_noheader_malloc((const char *)d, len, &l2);
        if (!a != !b || l1 != l2) flag(d, n, hdr ? "zlib: ret or outlen" : "zlib noheader: ret or outlen");
        else if (a && memcmp(a, b, (size_t)l1)) flag(d, n, hdr ? "zlib: the bytes" : "zlib noheader: the bytes");
        else if (!a && !same_reason()) flag(d, n, hdr ? "zlib: the reason" : "zlib noheader: the reason");
        free(a); free(b);
    }
#endif
    return 0;
}
