/* verimun-check's stb_image driver (DRAFT, not frozen): the engine's worker code for stb_image 2.30.
 *
 * Written from the pinned stb_image.h's header part alone (2c980bb, sha256 594c2fe3...), and from verimun-check's own
 * drivers (the record protocol). The same source is linked against the oracle (driver/stb/stb_impl.c, "the C") and
 * against the port. It reads a call script, runs each case in a forked child, and writes observation records only
 * through its own record writer (the parent, which adds the canary and the build sha256 compiled into it). The rule
 * is build/review/STB_compare_rule_DRAFT_r2.md: the engine compares; this driver only observes.
 *
 * Build: cc -std=gnu11 -O1 -g -I<stb dir> -DVMC_CANARY='"<hex>"' -DVMC_BUILD='"<sha256>"' -DVMC_SIDE='"oracle"|"port"'
 *        [-fsanitize=address,undefined] driver.c <the side's objects> -lm
 * Run:   worker <script> <records out> [<timeouts file: one "<case> <seconds>" per line>]
 *
 * Script lines (gen_stb.py):   C <case>   |   S <function> <arg>...
 * Arguments per function (FNS below): the payload B first (for the zlib _buffer forms O, the output buffer, then B);
 * loaders then req_comp (I, 0..4); the callback forms then the read chunk (I: the callback returns at most that many
 * bytes per read, 0 = no limit); the FILE* forms then the start offset (I: fseek before the call).
 * Argument tokens:  I<int>   F<8 hex> (a float, by its bits)   B<len>:<hex or -> (exactly <len> bytes, ending at an
 * unreadable page)   O<len> (a writable buffer of <len> bytes pre-filled with 0xA5, followed by guard bytes)
 * The whole script is checked first (format, hex, function and its arity, case order, req_comp in 0..4): a bad line
 * stops the worker with exit 4 and no record (the libinjection driver's L3 rule, from the start).
 *
 * Observations (rule section 1), one JSON line per step:
 *   loaders:   ret (0 NULL, 1 not), x/y/comp ("-" if not written, else the int), the pixels as "n" (elements) and
 *              "h" (sha256 of the elements' bytes, little-endian for 16-bit and float bits), the failure reason "fr"
 *              (hex, up to the NUL) when ret is NULL; FILE* forms add "pos" (ftell after); callback forms add "cb"
 *              (reads, skips, eofs: recorded, not graded); the GIF loader adds "z" and "delays" (hex of z ints, LE)
 *   probes:    ret (the int), x/y/comp as above, "fr" when an stbi_info* call returns 0 (rule r5 section 1; the
 *              stbi_is_16_bit* and stbi_is_hdr* calls record none), "pos" for FILE* forms, "cb" for callback forms
 *   zlib:      ret (0/1 for the malloc forms, the int for _buffer), "outlen" ("-" or the int), "n"/"h" of the output,
 *              and for _buffer forms "guard" ("ok" or the hex of the guard bytes)
 *   setters:   {} (their effect shows in later steps)
 *   stbi_failure_reason: "fr"
 *   <end>:     "live_blocks" (malloc'd blocks still live after every returned pointer was freed by its own step) and
 *              "alloc_null" (rule r5 section 3 and its erratum E1: how many of the library's own malloc, calloc or
 *              realloc calls for at most PTRDIFF_MAX bytes returned NULL while the case ran; a larger request, or a
 *              calloc whose product overflows, is refused on every machine and is not counted; the driver's own
 *              bookkeeping uses the __libc_* calls and is never counted; a size-0 request is not a failure; a realloc
 *              NULL that leaves the old block counts once)
 *
 * Tests only (never in a graded build): with -DVMC_TEST_ALLOC_FAIL, VMC_TEST_FAIL_AT=k makes the k-th interposed
 * allocation inside a case return NULL, and VMC_TEST_FAIL_OUTSIDE=1 makes one interposed allocation the child makes
 * just after the case's bracket closes return NULL (it must not be counted). VMC_TEST_BIG=1 makes the child, inside
 * the bracket after the steps, request calloc(SIZE_MAX / 2, 4), malloc(PTRDIFF_MAX + 1) and realloc(NULL,
 * PTRDIFF_MAX + 1): each is refused on every machine and must not be counted (r5 erratum E1).
 *
 * The first differing pixel (the reviewer, 2026-12-16): the records hold only n and sha256, which is enough for
 * equality. On a DIFFERENT, the check re-runs that one case on both sides with VMC_DUMP=<dir> in the environment. Each
 * digested buffer is then also written whole to <dir>/c<case>_s<step>.bin, and the check reports the first differing
 * element and its (x, y, channel) from the two files. VMC_DUMP is never set for a graded run.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "stb_image.h"
#ifdef VMC_COVERAGE
int __llvm_profile_write_file(void);
#endif

#if !defined(VMC_CANARY) || !defined(VMC_BUILD) || !defined(VMC_SIDE)
#error "VMC_CANARY, VMC_BUILD and VMC_SIDE are set by the engine at build time"
#endif

#define MAX_STEPS 16
#define MAX_ARGS 4
#define GUARD 16
#define SENT 0x5A5A5A5A

/* ---- allocation balance (as the cJSON driver): every malloc'd block is counted while a case runs ---- */
extern void *__libc_malloc(size_t); extern void *__libc_calloc(size_t, size_t);
extern void *__libc_realloc(void *, size_t); extern void __libc_free(void *);
typedef struct { uintptr_t p; } blk_t;
static blk_t *reg; static size_t reg_cap, reg_fill; static int reg_on; static long live_blocks;
static long alloc_null;      /* rule r5 section 3: the library's allocations that returned NULL in this case */
#ifdef VMC_TEST_ALLOC_FAIL
static long t_fail_at, t_calls; static int t_fail_outside, t_armed, t_big;
static int t_fail(void) {      /* a forced NULL: the k-th interposed call inside a case, or the one armed probe outside */
    if (reg_on) return t_fail_at > 0 && ++t_calls == t_fail_at;
    if (t_armed) { t_armed = 0; return 1; }
    return 0;
}
#else
#define t_fail() 0
#endif
#define TOMB ((uintptr_t)1)
static size_t hsh(uintptr_t p) { p ^= p >> 33; p *= 0xff51afd7ed558ccdULL; p ^= p >> 33; return (size_t)p; }
static void reg_put(uintptr_t p);
static void reg_grow(void) {
    size_t oc = reg_cap; blk_t *o = reg;
    reg_cap = oc ? oc * 2 : 4096; reg = __libc_calloc(reg_cap, sizeof *reg); if (!reg) _exit(73);
    reg_fill = 0;
    for (size_t i = 0; i < oc; i++) if (o[i].p > TOMB) reg_put(o[i].p);
    __libc_free(o);
}
static void reg_put(uintptr_t p) {
    if ((reg_fill + 1) * 2 > reg_cap) reg_grow();
    size_t i = hsh(p) & (reg_cap - 1);
    while (reg[i].p > TOMB) i = (i + 1) & (reg_cap - 1);
    reg[i].p = p; reg_fill++;
}
static blk_t *reg_find(uintptr_t p) {
    if (!reg_cap) return NULL;
    for (size_t i = hsh(p) & (reg_cap - 1), k = 0; k < reg_cap; i = (i + 1) & (reg_cap - 1), k++) {
        if (reg[i].p == p) return &reg[i];
        if (reg[i].p == 0) return NULL;
    }
    return NULL;
}
#ifndef VMC_ASAN      /* S-B (#236): under ASan, ASan's own allocator is used; the counts are not kept (as the cJSON driver) */
void *malloc(size_t n) {
    void *p = t_fail() ? NULL : __libc_malloc(n);
    if (p && reg_on) { reg_put((uintptr_t)p); live_blocks++; }
    else if (!p && reg_on && n && n <= (size_t)PTRDIFF_MAX) alloc_null++;      /* r5 erratum E1: a grantable request */
    return p;
}
void *calloc(size_t a, size_t b) {
    void *p = t_fail() ? NULL : __libc_calloc(a, b);
    if (p && reg_on) { reg_put((uintptr_t)p); live_blocks++; }
    else if (!p && reg_on && a && b) {      /* r5 erratum E1: an overflowing product is refused everywhere: not counted */
        size_t prod;
        if (!__builtin_mul_overflow(a, b, &prod) && prod <= (size_t)PTRDIFF_MAX) alloc_null++;
    }
    return p;
}
void free(void *p) {
    if (p && reg_on) { blk_t *b = reg_find((uintptr_t)p); if (b) { b->p = TOMB; live_blocks--; } }
    __libc_free(p);
}
void *realloc(void *o, size_t n) {
    void *p = t_fail() ? NULL : __libc_realloc(o, n);      /* a forced NULL leaves o intact, as a real one does */
    if (reg_on && !p && n && n <= (size_t)PTRDIFF_MAX) alloc_null++;      /* once, if grantable (r5 erratum E1) */
    if (reg_on && p) {
        if (o) { blk_t *b = reg_find((uintptr_t)o); if (b) { b->p = TOMB; live_blocks--; } }
        reg_put((uintptr_t)p); live_blocks++;
    } else if (reg_on && !p && o && n == 0) { blk_t *b = reg_find((uintptr_t)o); if (b) { b->p = TOMB; live_blocks--; } }
    return p;
}
#endif

/* ---- the record buffer ---- */
typedef struct { char *b; size_t n, cap; } sb_t;
static void sb_add(sb_t *s, const char *p, size_t n) {
    if (s->n + n + 1 > s->cap) { s->cap = (s->n + n + 1) * 2; s->b = __libc_realloc(s->b, s->cap); if (!s->b) _exit(70); }
    memcpy(s->b + s->n, p, n); s->n += n; s->b[s->n] = 0;
}
static void sb_f(sb_t *s, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void sb_f(sb_t *s, const char *fmt, ...) {
    char buf[512]; va_list a; va_start(a, fmt); int k = vsnprintf(buf, sizeof buf, fmt, a); va_end(a);
    if (k > 0) sb_add(s, buf, (size_t)k < sizeof buf ? (size_t)k : sizeof buf - 1);
}
static void sb_hex(sb_t *s, const unsigned char *p, size_t n) {
    static const char h[] = "0123456789abcdef";
    for (size_t i = 0; i < n; i++) { char c[2] = {h[p[i] >> 4], h[p[i] & 15]}; sb_add(s, c, 2); }
}

/* ---- SHA-256 (FIPS 180-4), for the pixel and output digests ---- */
typedef struct { uint32_t h[8]; uint64_t len; unsigned char buf[64]; size_t fill; } sha_t;
static const uint32_t K256[64] = {
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,
    0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,
    0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,
    0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,
    0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,
    0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
#define ROR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))
static void sha_block(sha_t *c, const unsigned char *p) {
    uint32_t w[64], a, b, d, e, f, g, h, cc, t1, t2;
    for (int i = 0; i < 16; i++) w[i] = (uint32_t)p[4*i] << 24 | (uint32_t)p[4*i+1] << 16 | (uint32_t)p[4*i+2] << 8 | p[4*i+3];
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = ROR(w[i-15], 7) ^ ROR(w[i-15], 18) ^ (w[i-15] >> 3), s1 = ROR(w[i-2], 17) ^ ROR(w[i-2], 19) ^ (w[i-2] >> 10);
        w[i] = w[i-16] + s0 + w[i-7] + s1;
    }
    a = c->h[0]; b = c->h[1]; cc = c->h[2]; d = c->h[3]; e = c->h[4]; f = c->h[5]; g = c->h[6]; h = c->h[7];
    for (int i = 0; i < 64; i++) {
        t1 = h + (ROR(e, 6) ^ ROR(e, 11) ^ ROR(e, 25)) + ((e & f) ^ (~e & g)) + K256[i] + w[i];
        t2 = (ROR(a, 2) ^ ROR(a, 13) ^ ROR(a, 22)) + ((a & b) ^ (a & cc) ^ (b & cc));
        h = g; g = f; f = e; e = d + t1; d = cc; cc = b; b = a; a = t1 + t2;
    }
    c->h[0] += a; c->h[1] += b; c->h[2] += cc; c->h[3] += d; c->h[4] += e; c->h[5] += f; c->h[6] += g; c->h[7] += h;
}
static void sha_init(sha_t *c) {
    static const uint32_t iv[8] = {0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
    memcpy(c->h, iv, sizeof iv); c->len = 0; c->fill = 0;
}
static void sha_add(sha_t *c, const unsigned char *p, size_t n) {
    c->len += n;
    while (n) {
        size_t k = 64 - c->fill < n ? 64 - c->fill : n;
        memcpy(c->buf + c->fill, p, k); c->fill += k; p += k; n -= k;
        if (c->fill == 64) { sha_block(c, c->buf); c->fill = 0; }
    }
}
static void sha_hex(sha_t *c, sb_t *o) {
    uint64_t bits = c->len * 8; unsigned char pad = 0x80, z = 0, out[32];
    sha_add(c, &pad, 1);
    while (c->fill != 56) sha_add(c, &z, 1);
    unsigned char l[8]; for (int i = 0; i < 8; i++) l[i] = (unsigned char)(bits >> (56 - 8 * i));
    sha_add(c, l, 8);
    for (int i = 0; i < 8; i++) { out[4*i] = c->h[i] >> 24; out[4*i+1] = c->h[i] >> 16; out[4*i+2] = c->h[i] >> 8; out[4*i+3] = c->h[i]; }
    sb_hex(o, out, 32);
}

/* ---- inputs ---- */
static int hexval(int c) { return c >= '0' && c <= '9' ? c - '0' : (c | 32) >= 'a' && (c | 32) <= 'f' ? (c | 32) - 'a' + 10 : -1; }

/* the payload at the end of a readable region, with a PROT_NONE page right after it (an over-read crashes) */
static unsigned char *fenced(const unsigned char *b, size_t n) {
    long pg = sysconf(_SC_PAGESIZE);
    size_t span = ((n + (size_t)pg - 1) / (size_t)pg) * (size_t)pg;
    if (span == 0) span = (size_t)pg;
    unsigned char *m = mmap(NULL, span + (size_t)pg, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (m == MAP_FAILED) _exit(72);
    if (mprotect(m + span, (size_t)pg, PROT_NONE)) _exit(72);
    unsigned char *s = m + span - n;
    if (n) memcpy(s, b, n);
    return s;
}

typedef struct { char kind; long long i; float f; unsigned char *bytes; size_t len; } arg_t;

/* parses one token; with keep == 0 it only checks it (the validation pass) */
static int parse_arg(const char *t, arg_t *a, int keep) {
    char *end;
    memset(a, 0, sizeof *a);
    a->kind = t[0];
    switch (t[0]) {
    case 'I': errno = 0; a->i = strtoll(t + 1, &end, 10); return !errno && *end == 0 && end != t + 1 && a->i >= INT32_MIN && a->i <= INT32_MAX;
    case 'F': {
        if (strlen(t + 1) != 8) return 0;
        uint32_t u = 0; for (int k = 0; k < 8; k++) { int v = hexval(t[1 + k]); if (v < 0) return 0; u = u << 4 | (uint32_t)v; }
        memcpy(&a->f, &u, 4); return 1;
    }
    case 'O': errno = 0; a->i = strtoll(t + 1, &end, 10); return !errno && *end == 0 && end != t + 1 && a->i >= 0 && a->i <= (64 << 20);
    case 'B': {
        errno = 0; long long n = strtoll(t + 1, &end, 10);
        if (errno || end == t + 1 || *end != ':' || n < 0 || n > (1 << 20)) return 0;
        const char *h = end + 1;
        if (n == 0) return !strcmp(h, "-");
        if ((long long)strlen(h) != 2 * n) return 0;
        unsigned char *buf = keep ? __libc_malloc((size_t)n) : NULL;
        for (long long k = 0; k < n; k++) {
            int x = hexval(h[2*k]), y = hexval(h[2*k+1]);
            if (x < 0 || y < 0) { __libc_free(buf); return 0; }
            if (buf) buf[k] = (unsigned char)(x << 4 | y);
        }
        a->len = (size_t)n;
        if (keep) { a->bytes = fenced(buf, (size_t)n); __libc_free(buf); }
        return 1;
    }
    default: return 0;
    }
}

/* each function, with its argument kinds, in order */
typedef struct { const char *name; const char *sig; } fn_t;
static const fn_t FNS[] = {
    {"stbi_load_from_memory", "BI"}, {"stbi_load_16_from_memory", "BI"}, {"stbi_loadf_from_memory", "BI"},
    {"stbi_load_from_callbacks", "BII"}, {"stbi_load_16_from_callbacks", "BII"}, {"stbi_loadf_from_callbacks", "BII"},
    {"stbi_load", "BI"}, {"stbi_load_16", "BI"}, {"stbi_loadf", "BI"},
    {"stbi_load_from_file", "BII"}, {"stbi_load_from_file_16", "BII"}, {"stbi_loadf_from_file", "BII"},
    {"stbi_load_gif_from_memory", "BI"},
    {"stbi_info_from_memory", "B"}, {"stbi_info_from_callbacks", "BI"}, {"stbi_info", "B"}, {"stbi_info_from_file", "BI"},
    {"stbi_is_16_bit_from_memory", "B"}, {"stbi_is_16_bit_from_callbacks", "BI"}, {"stbi_is_16_bit", "B"}, {"stbi_is_16_bit_from_file", "BI"},
    {"stbi_is_hdr_from_memory", "B"}, {"stbi_is_hdr_from_callbacks", "BI"}, {"stbi_is_hdr", "B"}, {"stbi_is_hdr_from_file", "BI"},
    {"stbi_set_flip_vertically_on_load", "I"}, {"stbi_set_unpremultiply_on_load", "I"}, {"stbi_convert_iphone_png_to_rgb", "I"},
    {"stbi_set_flip_vertically_on_load_thread", "I"}, {"stbi_set_unpremultiply_on_load_thread", "I"},
    {"stbi_convert_iphone_png_to_rgb_thread", "I"},
    {"stbi_hdr_to_ldr_gamma", "F"}, {"stbi_hdr_to_ldr_scale", "F"}, {"stbi_ldr_to_hdr_gamma", "F"}, {"stbi_ldr_to_hdr_scale", "F"},
    {"stbi_failure_reason", ""},
    {"stbi_zlib_decode_malloc_guesssize", "BI"}, {"stbi_zlib_decode_malloc_guesssize_headerflag", "BII"},
    {"stbi_zlib_decode_malloc", "B"}, {"stbi_zlib_decode_noheader_malloc", "B"},
    {"stbi_zlib_decode_buffer", "OB"}, {"stbi_zlib_decode_noheader_buffer", "OB"},
};
#define N_FNS (sizeof FNS / sizeof FNS[0])
static int fn_index(const char *n) { for (size_t i = 0; i < N_FNS; i++) if (!strcmp(FNS[i].name, n)) return (int)i; return -1; }
static int is_req_fn(const char *n) {      /* the second I is req_comp for these: rule 3, req_comp in 0..4 */
    return strstr(n, "stbi_load") == n;
}

/* ---- the callback reader (rule 1: the traffic is recorded, not graded) ---- */
typedef struct { const unsigned char *p; size_t n, pos; int chunk; long reads, skips, eofs; } cbs_t;
static int cb_read(void *u, char *data, int size) {
    cbs_t *c = u; c->reads++;
    if (size <= 0) return 0;
    size_t left = c->n - c->pos, k = (size_t)size;
    if (c->chunk > 0 && k > (size_t)c->chunk) k = (size_t)c->chunk;      /* short reads */
    if (k > left) k = left;
    memcpy(data, c->p + c->pos, k); c->pos += k; return (int)k;
}
static void cb_skip(void *u, int n) {
    cbs_t *c = u; c->skips++;
    if (n < 0) { size_t back = (size_t)(-(long long)n); c->pos = back > c->pos ? 0 : c->pos - back; }
    else { c->pos += (size_t)n; if (c->pos > c->n) c->pos = c->n; }
}
static int cb_eof(void *u) { cbs_t *c = u; c->eofs++; return c->pos >= c->n; }
static const stbi_io_callbacks CBS = {cb_read, cb_skip, cb_eof};

/* the payload as a file in the case's private temp dir (the filename and FILE* forms) */
static char *payload_file(const unsigned char *p, size_t n) {
    const char *td = getenv("TMPDIR"); if (!td || !*td) td = "/tmp";
    char *path = __libc_malloc(strlen(td) + 32); if (!path) _exit(74);
    sprintf(path, "%s/vmc-stb-XXXXXX", td);
    int fd = mkstemp(path); if (fd < 0) _exit(74);
    for (size_t w = 0; w < n;) { ssize_t r = write(fd, p + w, n - w); if (r <= 0) _exit(74); w += (size_t)r; }
    close(fd);
    return path;
}

static void out_int(sb_t *o, const char *k, int v) { if (v == SENT) sb_f(o, ",\"%s\":\"-\"", k); else sb_f(o, ",\"%s\":%d", k, v); }
static void out_fr(sb_t *o) {
    const char *r = stbi_failure_reason();
    sb_f(o, ",\"fr\":\"");
    if (r) sb_hex(o, (const unsigned char *)r, strnlen(r, 256));
    sb_f(o, "\"");
}
static int cur_case, cur_step;
static void dump(const void *p, size_t n) {
    const char *d = getenv("VMC_DUMP");
    if (!d || !*d) return;
    char path[4096]; snprintf(path, sizeof path, "%s/c%d_s%d.bin", d, cur_case, cur_step);
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644); if (fd < 0) _exit(77);
    for (size_t w = 0; w < n;) { ssize_t r = write(fd, (const char *)p + w, n - w); if (r <= 0) _exit(77); w += (size_t)r; }
    close(fd);
}
static void out_digest(sb_t *o, const void *p, size_t n_elems, size_t elem) {
    dump(p, n_elems * elem);
    sha_t c; sha_init(&c);
    sha_add(&c, p, n_elems * elem);      /* stbi_us and float are written by this host: little-endian */
    sb_f(o, ",\"n\":%zu,\"h\":\"", n_elems); sha_hex(&c, o); sb_f(o, "\"");
}

/* one step; returns its JSON line in o */
static void run_step(sb_t *o, int k, int fi, arg_t *a) {
    const char *f = FNS[fi].name;
    sb_f(o, "{\"step\":%d,\"call\":\"%s\",\"obs\":{", k, f);
    int x = SENT, y = SENT, comp = SENT;
    int fam = !strncmp(f, "stbi_load", 9) ? 'L' : (!strncmp(f, "stbi_info", 9) || !strncmp(f, "stbi_is_", 8)) ? 'P'
            : !strncmp(f, "stbi_zlib", 9) ? 'Z' : !strcmp(f, "stbi_failure_reason") ? 'R' : 'S';
    if (fam == 'S') {
        int iv = (int)a[0].i;
        if (!strcmp(f, "stbi_set_flip_vertically_on_load")) stbi_set_flip_vertically_on_load(iv);
        else if (!strcmp(f, "stbi_set_unpremultiply_on_load")) stbi_set_unpremultiply_on_load(iv);
        else if (!strcmp(f, "stbi_convert_iphone_png_to_rgb")) stbi_convert_iphone_png_to_rgb(iv);
        else if (!strcmp(f, "stbi_set_flip_vertically_on_load_thread")) stbi_set_flip_vertically_on_load_thread(iv);
        else if (!strcmp(f, "stbi_set_unpremultiply_on_load_thread")) stbi_set_unpremultiply_on_load_thread(iv);
        else if (!strcmp(f, "stbi_convert_iphone_png_to_rgb_thread")) stbi_convert_iphone_png_to_rgb_thread(iv);
        else if (!strcmp(f, "stbi_hdr_to_ldr_gamma")) stbi_hdr_to_ldr_gamma(a[0].f);
        else if (!strcmp(f, "stbi_hdr_to_ldr_scale")) stbi_hdr_to_ldr_scale(a[0].f);
        else if (!strcmp(f, "stbi_ldr_to_hdr_gamma")) stbi_ldr_to_hdr_gamma(a[0].f);
        else if (!strcmp(f, "stbi_ldr_to_hdr_scale")) stbi_ldr_to_hdr_scale(a[0].f);
        sb_f(o, "}}\n");
        return;
    }
    if (fam == 'R') {
        const char *r = stbi_failure_reason();
        sb_f(o, "\"fr\":\""); if (r) sb_hex(o, (const unsigned char *)r, strnlen(r, 256)); sb_f(o, "\"}}\n");
        return;
    }
    const unsigned char *buf = fam == 'Z' && FNS[fi].sig[0] == 'O' ? a[1].bytes : a[0].bytes;
    size_t len = fam == 'Z' && FNS[fi].sig[0] == 'O' ? a[1].len : a[0].len;
    int via_cb = strstr(f, "_callbacks") != NULL, via_file = strstr(f, "_from_file") != NULL;
    int via_name = (fam == 'L' && (!strcmp(f, "stbi_load") || !strcmp(f, "stbi_load_16") || !strcmp(f, "stbi_loadf")))
                   || (fam == 'P' && (!strcmp(f, "stbi_info") || !strcmp(f, "stbi_is_16_bit") || !strcmp(f, "stbi_is_hdr")));
    cbs_t cb = {buf, len, 0, 0, 0, 0, 0};
    int xi = fam == 'L' ? 2 : 1;      /* the callback chunk or the FILE* prefix: after req_comp for loaders */
    if (via_cb) cb.chunk = (int)a[xi].i;
    char *path = NULL; FILE *fp = NULL;
    if (via_file || via_name) path = payload_file(buf, len);
    if (via_file) {
        fp = fopen(path, "rb"); if (!fp) _exit(74);
        long prefix = (long)a[xi].i;
        if (prefix > 0 && fseek(fp, prefix < (long)len ? prefix : (long)len, SEEK_SET)) _exit(74);
    }
    int req = (fam == 'L') ? (int)a[1].i : 0;
    if (fam == 'L') {
        void *r = NULL; size_t elem = 1; int z = SENT; int *delays = NULL;
        int L = (int)len;
        if (!strcmp(f, "stbi_load_from_memory")) r = stbi_load_from_memory(buf, L, &x, &y, &comp, req);
        else if (!strcmp(f, "stbi_load_16_from_memory")) { r = stbi_load_16_from_memory(buf, L, &x, &y, &comp, req); elem = 2; }
        else if (!strcmp(f, "stbi_loadf_from_memory")) { r = stbi_loadf_from_memory(buf, L, &x, &y, &comp, req); elem = 4; }
        else if (!strcmp(f, "stbi_load_from_callbacks")) r = stbi_load_from_callbacks(&CBS, &cb, &x, &y, &comp, req);
        else if (!strcmp(f, "stbi_load_16_from_callbacks")) { r = stbi_load_16_from_callbacks(&CBS, &cb, &x, &y, &comp, req); elem = 2; }
        else if (!strcmp(f, "stbi_loadf_from_callbacks")) { r = stbi_loadf_from_callbacks(&CBS, &cb, &x, &y, &comp, req); elem = 4; }
        else if (!strcmp(f, "stbi_load")) r = stbi_load(path, &x, &y, &comp, req);
        else if (!strcmp(f, "stbi_load_16")) { r = stbi_load_16(path, &x, &y, &comp, req); elem = 2; }
        else if (!strcmp(f, "stbi_loadf")) { r = stbi_loadf(path, &x, &y, &comp, req); elem = 4; }
        else if (!strcmp(f, "stbi_load_from_file")) r = stbi_load_from_file(fp, &x, &y, &comp, req);
        else if (!strcmp(f, "stbi_load_from_file_16")) { r = stbi_load_from_file_16(fp, &x, &y, &comp, req); elem = 2; }
        else if (!strcmp(f, "stbi_loadf_from_file")) { r = stbi_loadf_from_file(fp, &x, &y, &comp, req); elem = 4; }
        else if (!strcmp(f, "stbi_load_gif_from_memory")) r = stbi_load_gif_from_memory(buf, L, &delays, &x, &y, &z, &comp, req);
        sb_f(o, "\"ret\":%d", r != NULL);
        out_int(o, "x", x); out_int(o, "y", y); out_int(o, "comp", comp);
        if (r) {
            int n = req ? req : comp;
            size_t frames = (z != SENT && z > 0) ? (size_t)z : 1;
            size_t elems = (x > 0 && y > 0 && n > 0) ? (size_t)x * (size_t)y * (size_t)n * frames : 0;
            out_digest(o, r, elems, elem);
            if (z != SENT) {
                out_int(o, "z", z);
                sb_f(o, ",\"delays\":\"");
                if (delays && z > 0) for (int i = 0; i < z; i++) { unsigned char d[4]; uint32_t v = (uint32_t)delays[i]; for (int q = 0; q < 4; q++) d[q] = (unsigned char)(v >> (8 * q)); sb_hex(o, d, 4); }
                sb_f(o, "\"");
            }
            stbi_image_free(r);
        } else out_fr(o);
        if (delays) free(delays);
    } else if (fam == 'P') {
        int r = 0; int L = (int)len;
        if (!strcmp(f, "stbi_info_from_memory")) r = stbi_info_from_memory(buf, L, &x, &y, &comp);
        else if (!strcmp(f, "stbi_info_from_callbacks")) r = stbi_info_from_callbacks(&CBS, &cb, &x, &y, &comp);
        else if (!strcmp(f, "stbi_info")) r = stbi_info(path, &x, &y, &comp);
        else if (!strcmp(f, "stbi_info_from_file")) r = stbi_info_from_file(fp, &x, &y, &comp);
        else if (!strcmp(f, "stbi_is_16_bit_from_memory")) r = stbi_is_16_bit_from_memory(buf, L);
        else if (!strcmp(f, "stbi_is_16_bit_from_callbacks")) r = stbi_is_16_bit_from_callbacks(&CBS, &cb);
        else if (!strcmp(f, "stbi_is_16_bit")) r = stbi_is_16_bit(path);
        else if (!strcmp(f, "stbi_is_16_bit_from_file")) r = stbi_is_16_bit_from_file(fp);
        else if (!strcmp(f, "stbi_is_hdr_from_memory")) r = stbi_is_hdr_from_memory(buf, L);
        else if (!strcmp(f, "stbi_is_hdr_from_callbacks")) r = stbi_is_hdr_from_callbacks(&CBS, &cb);
        else if (!strcmp(f, "stbi_is_hdr")) r = stbi_is_hdr(path);
        else if (!strcmp(f, "stbi_is_hdr_from_file")) r = stbi_is_hdr_from_file(fp);
        sb_f(o, "\"ret\":%d", r);
        if (strstr(f, "stbi_info")) { out_int(o, "x", x); out_int(o, "y", y); out_int(o, "comp", comp); if (!r) out_fr(o); }
    } else {      /* zlib */
        int outlen = SENT; char *r = NULL; int L = (int)len;
        if (!strcmp(f, "stbi_zlib_decode_malloc_guesssize")) r = stbi_zlib_decode_malloc_guesssize((const char *)buf, L, (int)a[1].i, &outlen);
        else if (!strcmp(f, "stbi_zlib_decode_malloc_guesssize_headerflag")) r = stbi_zlib_decode_malloc_guesssize_headerflag((const char *)buf, L, (int)a[1].i, &outlen, (int)a[2].i);
        else if (!strcmp(f, "stbi_zlib_decode_malloc")) r = stbi_zlib_decode_malloc((const char *)buf, L, &outlen);
        else if (!strcmp(f, "stbi_zlib_decode_noheader_malloc")) r = stbi_zlib_decode_noheader_malloc((const char *)buf, L, &outlen);
        if (FNS[fi].sig[0] == 'O') {
            size_t olen = (size_t)a[0].i;
            unsigned char *ob = __libc_malloc(olen + GUARD); if (!ob) _exit(74);
            memset(ob, 0xA5, olen); memset(ob + olen, 0xEE, GUARD);
            int ri = !strcmp(f, "stbi_zlib_decode_buffer") ? stbi_zlib_decode_buffer((char *)ob, (int)olen, (const char *)buf, L)
                                                          : stbi_zlib_decode_noheader_buffer((char *)ob, (int)olen, (const char *)buf, L);
            sb_f(o, "\"ret\":%d", ri);
            out_digest(o, ob, ri > 0 && (size_t)ri <= olen ? (size_t)ri : 0, 1);
            int ok = 1; for (int i = 0; i < GUARD; i++) if (ob[olen + i] != 0xEE) ok = 0;
            if (ok) sb_f(o, ",\"guard\":\"ok\""); else { sb_f(o, ",\"guard\":\""); sb_hex(o, ob + olen, GUARD); sb_f(o, "\""); }
            __libc_free(ob);
        } else {
            sb_f(o, "\"ret\":%d", r != NULL);
            out_int(o, "outlen", outlen);
            if (r) { out_digest(o, r, outlen > 0 ? (size_t)outlen : 0, 1); free(r); }
        }
    }
    if (via_cb) sb_f(o, ",\"cb\":[%ld,%ld,%ld]", cb.reads, cb.skips, cb.eofs);
    if (fp) { sb_f(o, ",\"pos\":%ld", ftell(fp)); fclose(fp); }
    if (path) { unlink(path); __libc_free(path); }
    sb_f(o, "}}\n");
}

/* ---- the script ---- */
typedef struct { int fi; int n; char *tok[MAX_ARGS]; } step_t;
typedef struct { int id; int n; step_t s[MAX_STEPS]; } case_t;

static char *xstrdup(const char *s) { size_t n = strlen(s) + 1; char *p = __libc_malloc(n); if (!p) _exit(75); memcpy(p, s, n); return p; }

/* reads the next case; 1 = a case, 0 = the end, -1 = a malformed line (with the line number) */
static int next_case(FILE *sf, case_t *c, long *lineno, int *pending, char **line, size_t *cap) {
    ssize_t len;
    memset(c, 0, sizeof *c); c->id = -1;
    while (1) {
        if (!*pending) {
            if ((len = getline(line, cap, sf)) <= 0) return c->id >= 0 ? 1 : 0;
            (*lineno)++;
            if ((*line)[len - 1] == '\n') (*line)[--len] = 0;
        }
        *pending = 0;
        char *l = *line;
        if (l[0] == 'C' && l[1] == ' ') {
            if (c->id >= 0) { *pending = 1; return 1; }
            char *end; errno = 0; long v = strtol(l + 2, &end, 10);
            if (errno || *end || end == l + 2 || v < 0 || v >= (1 << 20)) return -1;
            c->id = (int)v;
            continue;
        }
        if (l[0] != 'S' || l[1] != ' ' || c->id < 0 || c->n >= MAX_STEPS) return -1;
        char *save = NULL, *fn = strtok_r(l + 2, " ", &save);
        int fi = fn ? fn_index(fn) : -1;
        if (fi < 0) return -1;
        step_t *s = &c->s[c->n++]; s->fi = fi;
        const char *sig = FNS[fi].sig;
        for (char *t = strtok_r(NULL, " ", &save); t; t = strtok_r(NULL, " ", &save)) {
            if (s->n >= MAX_ARGS || s->n >= (int)strlen(sig) || t[0] != sig[s->n]) return -1;
            arg_t a; if (!parse_arg(t, &a, 0)) return -1;
            if (s->n == 1 && sig[1] == 'I' && is_req_fn(fn) && (a.i < 0 || a.i > 4)) return -1;      /* rule 3 */
            s->tok[s->n++] = xstrdup(t);
        }
        if (s->n != (int)strlen(sig)) return -1;
    }
}
static void free_case(case_t *c) { for (int i = 0; i < c->n; i++) for (int j = 0; j < c->s[i].n; j++) __libc_free(c->s[i].tok[j]); }

/* the whole script, checked before any record (exit 4 and no header on a bad line) */
static int check_script(FILE *sf) {
    case_t c; long ln = 0; int pending = 0, last = -1, r; char *line = NULL; size_t cap = 0;
    while ((r = next_case(sf, &c, &ln, &pending, &line, &cap)) == 1) {
        free_case(&c);
        if (c.id <= last) { r = -1; break; }
        last = c.id;
    }
    free(line);      /* getline's buffer comes from malloc (ASan's, under S-B): freed by free, in both builds */
    if (r < 0) { fprintf(stderr, "vmc driver: script line %ld is malformed (format, hex, function, arity, req_comp or case order)\n", ln); return 0; }
    rewind(sf);
    return 1;
}

/* one step's record (or <end>), written to fd `out` as soon as it is complete, so a crash in a later step keeps the
   earlier steps' records and the comparison names the step that crashed (the reviewer, on dev run (b)'s plant (c)) */
static void put_rec(sb_t *o, int out) {
    for (size_t w = 0; w < o->n;) { ssize_t r = write(out, o->b + w, o->n - w); if (r <= 0) _exit(71); w += (size_t)r; }
    o->n = 0;
}

/* the child: one case. Its step lines go to fd `out`, each as its step completes; it ends with _exit. */
static void run_case(case_t *c, int out) {
    sb_t o = {0};
    arg_t args[MAX_STEPS][MAX_ARGS];
    for (int i = 0; i < c->n; i++) for (int j = 0; j < c->s[i].n; j++) if (!parse_arg(c->s[i].tok[j], &args[i][j], 1)) _exit(76);
    reg_on = 1; live_blocks = 0; alloc_null = 0;
    cur_case = c->id;
    for (int i = 0; i < c->n; i++) { cur_step = i + 1; run_step(&o, i + 1, c->s[i].fi, args[i]); put_rec(&o, out); }
#ifdef VMC_TEST_ALLOC_FAIL
    if (t_big) {      /* tests only: requests no machine grants, inside the bracket (r5 erratum E1) */
        free(calloc(SIZE_MAX / 2, 4)); free(malloc((size_t)PTRDIFF_MAX + 1)); free(realloc(NULL, (size_t)PTRDIFF_MAX + 1));
    }
#endif
    reg_on = 0;
#ifdef VMC_TEST_ALLOC_FAIL
    t_armed = t_fail_outside;      /* tests only: one interposed allocation outside the bracket (VMC_TEST_FAIL_OUTSIDE) */
    free(malloc(16));
    t_armed = 0;
#endif
#ifdef VMC_ASAN      /* S-B: no counts under ASan (both sides of the pass are ASan builds) */
    sb_f(&o, "{\"step\":%d,\"call\":\"<end>\",\"obs\":{}}\n", c->n + 1);
#else
    sb_f(&o, "{\"step\":%d,\"call\":\"<end>\",\"obs\":{\"live_blocks\":%ld,\"alloc_null\":%ld}}\n", c->n + 1, live_blocks,
         alloc_null);
#endif
    put_rec(&o, out);
#ifdef VMC_COVERAGE
    __llvm_profile_write_file();      /* S-C (#238): _exit skips the profile runtime's own exit hook (as the cJSON driver) */
#endif
    _exit(0);
}

static const char *const SAN[] = {"ERROR: AddressSanitizer", "ERROR: LeakSanitizer", "runtime error:", "SUMMARY: UndefinedBehaviorSanitizer"};
/* S-B (#236): one line on the parent's own stderr per sanitizer case: the child's first report line (the earliest
   match of any SAN string, from its line start to its newline), at most 200 bytes. */
static void name_report(int c, const char *e) {
    const char *best = NULL;
    for (size_t i = 0; i < 4; i++) { const char *m = strstr(e, SAN[i]); if (m && (!best || m < best)) best = m; }
    if (!best) return;
    const char *s = best; while (s > e && s[-1] != '\n') s--;
    const char *nl = strchr(s, '\n'); size_t n = nl ? (size_t)(nl - s) : strlen(s); if (n > 200) n = 200;
    fprintf(stderr, "vmc case %d sanitizer: %.*s\n", c, (int)n, s);
}
/* The stb shim's events (texts b r1, b3 r2): each child stderr line starting "vmc shim: " goes to the parent's own
   stderr as "vmc case <n> shim: <rest>", at most 64 lines of at most 200 bytes per case. The C side never writes
   such a line, so on the C side this prints nothing. */
static void name_shim(int c, const char *e) {
    static const char K[] = "vmc shim: ";
    const char *s = e;
    for (int k = 0; s && *s && k < 64;) {
        const char *m = strstr(s, K);
        if (!m) break;
        if (m != e && m[-1] != '\n') { s = m + 1; continue; }
        const char *b = m + sizeof K - 1;
        const char *nl = strchr(b, '\n'); size_t n = nl ? (size_t)(nl - b) : strlen(b); if (n > 200) n = 200;
        fprintf(stderr, "vmc case %d shim: %.*s\n", c, (int)n, b);
        s = nl ? nl + 1 : NULL; k++;
    }
}
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (double)t.tv_sec + (double)t.tv_nsec / 1e9; }

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: worker <script> <records out> [<timeouts>]\n"); return 2; }
#ifdef VMC_TEST_ALLOC_FAIL
    { const char *e = getenv("VMC_TEST_FAIL_AT"); t_fail_at = e ? atol(e) : 0;
      e = getenv("VMC_TEST_FAIL_OUTSIDE"); t_fail_outside = e && *e == '1';
      e = getenv("VMC_TEST_BIG"); t_big = e && *e == '1'; }
#endif
    FILE *sf = fopen(argv[1], "rb"); if (!sf) { perror("script"); return 2; }
    if (!check_script(sf)) return 4;
    FILE *of = fopen(argv[2], "wb"); if (!of) { perror("records"); return 2; }
    static double tmo[1 << 20]; for (size_t i = 0; i < sizeof tmo / sizeof tmo[0]; i++) tmo[i] = 10.0;
    if (argc > 3) { FILE *tf = fopen(argv[3], "r"); int cc; double s; if (tf) { while (fscanf(tf, "%d %lf", &cc, &s) == 2) if (cc >= 0 && cc < (1 << 20)) tmo[cc] = s; fclose(tf); } }
    signal(SIGPIPE, SIG_IGN);
    fprintf(of, "{\"vmc\":1,\"side\":\"%s\",\"c\":\"%s\",\"b\":\"%s\"}\n", VMC_SIDE, VMC_CANARY, VMC_BUILD);
    case_t c; long ln = 0; int pending = 0, ncase = 0; char *line = NULL; size_t cap = 0;
    while (next_case(sf, &c, &ln, &pending, &line, &cap) == 1) {
        int cur = c.id;
        int rp[2], ep[2]; if (pipe(rp) || pipe(ep)) return 3;
        fflush(of);
        double t0 = now();
        pid_t pid = fork();
        if (pid == 0) {
            close(rp[0]); close(ep[0]);
            int dn = open("/dev/null", O_WRONLY); dup2(dn, 1); dup2(ep[1], 2); close(dn); close(ep[1]);
            close(fileno(of)); close(fileno(sf));
            run_case(&c, rp[1]);
        }
        free_case(&c);
        close(rp[1]); close(ep[1]);
        fcntl(rp[0], F_SETFL, O_NONBLOCK); fcntl(ep[0], F_SETFL, O_NONBLOCK);
        sb_t rec = {0}, err = {0}; int timed_out = 0, ropen = 1, eopen = 1;
        double limit = tmo[cur];
        while (ropen || eopen) {
            double left = limit - (now() - t0);
            if (left <= 0) { kill(pid, SIGKILL); timed_out = 1; break; }
            struct pollfd pf[2] = {{ropen ? rp[0] : -1, POLLIN, 0}, {eopen ? ep[0] : -1, POLLIN, 0}};
            int pr = poll(pf, 2, (int)(left * 1000) + 1); if (pr < 0 && errno != EINTR) break;
            char buf[65536]; ssize_t r;
            if (ropen && (pf[0].revents & (POLLIN | POLLHUP))) { while ((r = read(rp[0], buf, sizeof buf)) > 0) sb_add(&rec, buf, (size_t)r); if (r == 0) ropen = 0; }
            if (eopen && (pf[1].revents & (POLLIN | POLLHUP))) { while ((r = read(ep[0], buf, sizeof buf)) > 0) if (err.n < (1u << 20)) sb_add(&err, buf, (size_t)r); if (r == 0) eopen = 0; }
        }
        int st = 0; waitpid(pid, &st, 0);
        double wall = now() - t0;
        close(rp[0]); close(ep[0]);
        const char *outcome = "returned";
        if (timed_out) outcome = "timed out";
        else { for (size_t i = 0; i < 4; i++) if (err.b && strstr(err.b, SAN[i])) outcome = "sanitizer";
               if (!strcmp(outcome, "sanitizer")) name_report(cur, err.b);      /* S-B (#236): the report, named */
               if (!strcmp(outcome, "returned") && !(WIFEXITED(st) && WEXITSTATUS(st) == 0)) outcome = "crashed"; }
        if (err.b) name_shim(cur, err.b);      /* the stb shim's events, named */
        char *p = rec.b; size_t left = rec.n;
        while (p && left) {
            char *nl = memchr(p, '\n', left); if (!nl) break;
            fprintf(of, "{\"c\":\"%s\",\"b\":\"%s\",\"case\":%d,\"rec\":\"", VMC_CANARY, VMC_BUILD, cur);
            for (char *q = p; q < nl; q++) fprintf(of, "%02x", (unsigned char)*q);
            fputs("\"}\n", of);
            left -= (size_t)(nl - p) + 1; p = nl + 1;
        }
        fprintf(of, "{\"c\":\"%s\",\"b\":\"%s\",\"case\":%d,\"done\":true,\"outcome\":\"%s\",\"us\":%lld}\n", VMC_CANARY, VMC_BUILD, cur, outcome, (long long)(wall * 1e6));
        __libc_free(rec.b); __libc_free(err.b);
        ncase++;
    }
    free(line);      /* getline's buffer comes from malloc (ASan's, under S-B): freed by free, in both builds */
    fprintf(of, "{\"c\":\"%s\",\"b\":\"%s\",\"end\":true,\"cases\":%d}\n", VMC_CANARY, VMC_BUILD, ncase);
    return fclose(of) ? 4 : 0;
}
