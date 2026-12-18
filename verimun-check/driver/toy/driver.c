/* verimun-check's toy driver (BV1, T-B6): the engine's worker code for the toy library, one source for both sides.
 * The toy's compare rule is spec/toy_core_api_meaning.md: the return value; for encode and decode, out[0..cap) and the
 * guard bytes graded when ret >= 0, and when ret < 0 the guards graded and out[0..cap) recorded under "ng:out"
 * (not graded, counted in the report).
 * Build: cc <engine C flags> -I<the buyer's toy.h dir> -DVMC_CANARY=... -DVMC_BUILD=... -DVMC_SIDE=... driver.c <objects>
 * Run:   worker <script> <records out> [<timeouts>]
 * Script: C <case> | S <function> <arg>... | D; arguments: B<len>:<hex> (input bytes, ending at an unreadable page),
 *         Z<cap> (the output capacity). Functions: toy_checksum B, toy_utf8_valid B, toy_rle_encode B Z, toy_rle_decode B Z.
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

#include "toy.h"

#if !defined(VMC_CANARY) || !defined(VMC_BUILD) || !defined(VMC_SIDE)
#error "VMC_CANARY, VMC_BUILD and VMC_SIDE are set by the engine at build time"
#endif
#ifdef VMC_COVERAGE
int __llvm_profile_write_file(void);
#endif
extern void vmc_glue_probe_begin(void) __attribute__((weak));
extern unsigned vmc_glue_probe_mask(void) __attribute__((weak));

#define GUARD 64
#define MAX_STEPS 512
#define CAP_IO (1u << 22)

typedef struct { char *b; size_t n, cap; } sb_t;
static void sb_add(sb_t *s, const char *x, size_t n) {
    if (s->n + n + 1 > s->cap) { size_t c = s->cap ? s->cap : 4096; while (c < s->n + n + 1) c *= 2;
        char *nb = realloc(s->b, c); if (!nb) _exit(70); s->b = nb; s->cap = c; }
    memcpy(s->b + s->n, x, n); s->n += n; s->b[s->n] = 0;
}
static void sb_s(sb_t *s, const char *x) { sb_add(s, x, strlen(x)); }
static void sb_f(sb_t *s, const char *fmt, ...) {
    char t[256]; va_list ap; va_start(ap, fmt); int n = vsnprintf(t, sizeof t, fmt, ap); va_end(ap);
    sb_add(s, t, n < 0 ? 0 : (size_t)n < sizeof t ? (size_t)n : sizeof t - 1);
}
static void sb_hex(sb_t *s, const unsigned char *p, size_t n) {
    static const char h[] = "0123456789abcdef"; sb_s(s, "\"");
    for (size_t i = 0; i < n; i++) { char t[2] = {h[p[i] >> 4], h[p[i] & 15]}; sb_add(s, t, 2); }
    sb_s(s, "\"");
}
static int hexval(int c) { return c >= '0' && c <= '9' ? c - '0' : (c | 32) >= 'a' && (c | 32) <= 'f' ? (c | 32) - 'a' + 10 : -1; }

/* [guard page][data][guard page]: the data ends at the page boundary (an over-read crashes) */
static unsigned char *in_arena(size_t len) {
    size_t pg = (size_t)sysconf(_SC_PAGESIZE), span = (len + pg - 1) / pg * pg; if (!span) span = pg;
    unsigned char *m = mmap(NULL, span + 2 * pg, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (m == MAP_FAILED) _exit(70);
    mprotect(m, pg, PROT_NONE); mprotect(m + pg + span, pg, PROT_NONE);
    return m + pg + span - len;
}
/* [data: cap bytes of 0xA5][GUARD bytes of 0xEE][guard page] */
static unsigned char *out_arena(size_t cap) {
    size_t pg = (size_t)sysconf(_SC_PAGESIZE), span = (cap + GUARD + pg - 1) / pg * pg;
    unsigned char *m = mmap(NULL, span + pg, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (m == MAP_FAILED) _exit(70);
    mprotect(m + span, pg, PROT_NONE);
    memset(m, 0xA5, cap); memset(m + cap, 0xEE, span - cap);
    return m;
}

static void step(int k, char *line, sb_t *o) {
    char *save = NULL, *fn = strtok_r(line + 2, " ", &save), *a1 = strtok_r(NULL, " ", &save), *a2 = strtok_r(NULL, " ", &save);
    sb_f(o, "{\"step\":%d,\"call\":\"%s\",\"obs\":{", k, fn && strlen(fn) < 64 ? fn : "<malformed>");
    if (!fn || !a1 || a1[0] != 'B') { sb_s(o, "\"skip\":\"malformed step\"}}"); return; }
    char *c = strchr(a1, ':'); size_t n = c ? (size_t)strtoull(a1 + 1, NULL, 10) : 0;
    if (!c || strlen(c + 1) != 2 * n || n > CAP_IO) { sb_s(o, "\"skip\":\"malformed input\"}}"); return; }
    unsigned char *in = in_arena(n);
    for (size_t i = 0; i < n; i++) { int h = hexval(c[1 + 2 * i]), l = hexval(c[2 + 2 * i]); if (h < 0 || l < 0) { sb_s(o, "\"skip\":\"malformed input\"}}"); return; } in[i] = (unsigned char)(h * 16 + l); }
    if (!strcmp(fn, "toy_checksum")) { sb_f(o, "\"ret\":%" PRIu32 "}}", toy_checksum(in, n)); return; }
    if (!strcmp(fn, "toy_utf8_valid")) { sb_f(o, "\"ret\":%d}}", toy_utf8_valid(in, n)); return; }
    int enc = !strcmp(fn, "toy_rle_encode"), dec = !strcmp(fn, "toy_rle_decode");
    if (!(enc || dec) || !a2 || a2[0] != 'Z') { sb_s(o, "\"skip\":\"unknown function or no capacity\"}}"); return; }
    size_t cap = (size_t)strtoull(a2 + 1, NULL, 10);
    if (cap > CAP_IO) { sb_s(o, "\"skip\":\"capacity over the cap\"}}"); return; }
    unsigned char *out = out_arena(cap);
    int ret = enc ? toy_rle_encode(in, n, out, cap) : toy_rle_decode(in, n, out, cap);
    int guard = 1; for (int i = 0; i < GUARD; i++) if (out[cap + i] != 0xEE) guard = 0;
    sb_f(o, "\"ret\":%d,\"guard\":%d,", ret, guard);
    sb_s(o, ret >= 0 ? "\"out\":" : "\"ng:out\":");      /* the toy rule, option (b) */
    sb_hex(o, out, cap);
    sb_s(o, "}}");
}

static void run_case(char **lines, int n, int fd, int probe) {
    sb_t o = {0};
    if (probe && vmc_glue_probe_begin) vmc_glue_probe_begin();
    for (int k = 0; k < n; k++) {
        o.n = 0; step(k, lines[k], &o); sb_s(&o, "\n");
        for (size_t w = 0; w < o.n;) { ssize_t r = write(fd, o.b + w, o.n - w); if (r <= 0) _exit(71); w += (size_t)r; }
    }
    o.n = 0;
    sb_f(&o, "{\"step\":%d,\"call\":\"<end>\",\"obs\":{\"hook_balance\":null", n);
    if (probe && vmc_glue_probe_mask) sb_f(&o, ",\"probe_mask\":%u", vmc_glue_probe_mask());
    sb_s(&o, "}}\n");
    for (size_t w = 0; w < o.n;) { ssize_t r = write(fd, o.b + w, o.n - w); if (r <= 0) _exit(71); w += (size_t)r; }
#ifdef VMC_COVERAGE
    __llvm_profile_write_file();
#endif
    _exit(0);
}

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (double)t.tv_sec + (double)t.tv_nsec / 1e9; }
static const char *const SAN[] = {"ERROR: AddressSanitizer", "ERROR: LeakSanitizer", "runtime error:", "SUMMARY: UndefinedBehaviorSanitizer"};

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: worker <script> <records out> [<timeouts>]\n"); return 2; }
    FILE *sf = fopen(argv[1], "rb"), *of = fopen(argv[2], "wb"); if (!sf || !of) return 2;
    static double tmo[1 << 20];      /* HF-M3 (L2): every case number the generators use */ for (size_t i = 0; i < sizeof tmo / sizeof tmo[0]; i++) tmo[i] = 10.0;
    if (argc > 3) { FILE *tf = fopen(argv[3], "r"); int c; double s; if (tf) { while (fscanf(tf, "%d %lf", &c, &s) == 2) if (c >= 0 && c < (1 << 20)) tmo[c] = s; fclose(tf); } }
    signal(SIGPIPE, SIG_IGN);
    int probe = getenv("VMC_PROBE") != NULL;
    const char *sa = getenv("VMC_STOP_AFTER");      /* HF erratum E2.2 */
    int stop_after = sa ? atoi(sa) : 0, consec = 0, ntmo = 0;
    fprintf(of, "{\"vmc\":1,\"side\":\"%s\",\"c\":\"%s\",\"b\":\"%s\"}\n", VMC_SIDE, VMC_CANARY, VMC_BUILD);
    char *line = NULL; size_t lcap = 0; ssize_t len; int ncase = 0, cur = -1, ns = 0;
    static char *steps[MAX_STEPS];
    while ((len = getline(&line, &lcap, sf)) > 0) {
        if (line[len - 1] == '\n') line[--len] = 0;
        if (line[0] == 'C') { cur = atoi(line + 2); ns = 0; continue; }
        if (line[0] == 'S') { if (ns < MAX_STEPS) steps[ns++] = strdup(line); continue; }
        if (line[0] != 'D' || cur < 0) continue;
        int rp[2], ep[2]; if (pipe(rp) || pipe(ep)) return 3;
        fflush(of);
        double t0 = now();
        pid_t pid = fork();
        if (pid == 0) {
            close(fileno(of)); close(fileno(sf)); close(rp[0]); close(ep[0]);
            int dn = open("/dev/null", O_WRONLY); dup2(dn, 1); dup2(ep[1], 2); close(dn); close(ep[1]);
            run_case(steps, ns, rp[1], probe);
        }
        close(rp[1]); close(ep[1]);
        fcntl(rp[0], F_SETFL, O_NONBLOCK); fcntl(ep[0], F_SETFL, O_NONBLOCK);
        sb_t rec = {0}, err = {0}; int timed_out = 0, ro = 1, eo = 1;
        double limit = cur < (1 << 20) ? tmo[cur] : 10.0;
        while (ro || eo) {
            double left = limit - (now() - t0);
            if (left <= 0) { kill(pid, SIGKILL); timed_out = 1; break; }
            struct pollfd pf[2] = {{ro ? rp[0] : -1, POLLIN, 0}, {eo ? ep[0] : -1, POLLIN, 0}};
            if (poll(pf, 2, (int)(left * 1000) + 1) < 0 && errno != EINTR) break;
            char buf[65536]; ssize_t r;
            if (ro && (pf[0].revents & (POLLIN | POLLHUP))) { while ((r = read(rp[0], buf, sizeof buf)) > 0) sb_add(&rec, buf, (size_t)r); if (r == 0) ro = 0; }
            if (eo && (pf[1].revents & (POLLIN | POLLHUP))) { while ((r = read(ep[0], buf, sizeof buf)) > 0) if (err.n < (1u << 20)) sb_add(&err, buf, (size_t)r); if (r == 0) eo = 0; }
        }
        int st = 0; waitpid(pid, &st, 0);
        double wall = now() - t0;
        close(rp[0]); close(ep[0]);
        const char *outcome = "returned";
        if (timed_out) outcome = "timed out";
        else { for (size_t i = 0; i < 4; i++) if (err.b && strstr(err.b, SAN[i])) outcome = "sanitizer";
               if (!strcmp(outcome, "returned") && !(WIFEXITED(st) && WEXITSTATUS(st) == 0)) outcome = "crashed"; }
        char *p = rec.b; size_t left = rec.n;
        while (p && left) {
            char *nl = memchr(p, '\n', left); if (!nl) break;
            fprintf(of, "{\"c\":\"%s\",\"b\":\"%s\",\"case\":%d,\"rec\":\"", VMC_CANARY, VMC_BUILD, cur);
            for (char *q = p; q < nl; q++) fprintf(of, "%02x", (unsigned char)*q);
            fputs("\"}\n", of);
            left -= (size_t)(nl - p) + 1; p = nl + 1;
        }
        fprintf(of, "{\"c\":\"%s\",\"b\":\"%s\",\"case\":%d,\"done\":true,\"outcome\":\"%s\",\"us\":%lld}\n", VMC_CANARY, VMC_BUILD, cur, outcome, (long long)(wall * 1e6));
        free(rec.b); free(err.b);
        for (int i = 0; i < ns; i++) free(steps[i]);
        ns = 0; cur = -1; ncase++;
        /* HF erratum E2.2: on a port-side run (VMC_STOP_AFTER set by the engine), the parent stops after K consecutive
         * timed-out cases and writes an end line that says so; any other outcome resets the count */
        if (timed_out) { consec++; ntmo++; } else consec = 0;
        if (stop_after > 0 && consec >= stop_after) {
            fprintf(of, "{\"c\":\"%s\",\"b\":\"%s\",\"end\":true,\"cases\":%d,\"stopped\":%d,\"timeouts\":%d}\n",
                    VMC_CANARY, VMC_BUILD, ncase, stop_after, ntmo);
            return fclose(of) ? 4 : 0;
        }
    }
    fprintf(of, "{\"c\":\"%s\",\"b\":\"%s\",\"end\":true,\"cases\":%d}\n", VMC_CANARY, VMC_BUILD, ncase);
    return fclose(of) ? 4 : 0;
}
