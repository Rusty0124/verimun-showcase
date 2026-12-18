/* verimun-check's cJSON driver and walker (BV1 slice 2): the engine's worker code.
 *
 * The same source is linked against the oracle (the buyer's C alone) and against the port (bundle mode: the buyer's C
 * with BV1's staticlib in place of the claimed functions). It reads a call script, runs each case in a forked child,
 * and writes observation records only through its own record writer (the parent, which adds the canary and the build
 * sha256 compiled into it). The rule it implements is spec/cjson_compare_rule_r2.md ("rule" below).
 *
 * Build: cc -std=gnu11 -O1 -g -I<the buyer's cJSON.h dir> -DVMC_CANARY='"<hex>"' -DVMC_BUILD='"<sha256>"'
 *        -DVMC_SIDE='"oracle"|"port"' [-DVMC_ASAN -fsanitize=address,undefined] driver.c <the side's objects> -lm
 * Run:   worker <script> <records out> [<timeouts file: one "<case> <seconds>" per line>]
 *
 * Script lines (from BV1's generator):   C <case>   |   S <function> <arg>...   |   D
 * Argument tokens:
 *   N             NULL                         I<int>        an int (also cJSON_bool)       Z<dec>  a size_t
 *   F<16 hex>     a double, by its bits        H<step>       the cJSON* step <step> of this case returned
 *   S<hex>        a NUL-terminated string, kept alive to the case's end, guard bytes after it
 *   B<len>:<hex>  exactly <len> bytes, not NUL-terminated, ending at an unreadable page (an over-read crashes)
 *   W<hex>        a writable NUL-terminated buffer with guard bytes (Minify)
 *   P<len>        a writable buffer of <len> bytes pre-filled with 0xA5, with guard bytes (PrintPreallocated)
 *   O             an out-slot for return_parse_end, pre-filled with a sentinel
 *   A<n>:<i>,...  an int array       Q<n>:<16 hex>,...  a double array     R<n>:<8 hex>,...  a float array (bits)
 *   T<n>:<hex or ->,...  a string array (- is NULL)
 *   V<step>:<off> (SetValuestring only, as its string) a pointer into the valuestring of the node step <step> returned,
 *                 at byte <off> (rule 4: a string overlapping o->valuestring)
 *   J<delta>      (PrintPreallocated only, as its buffer and length) a buffer of this side's printed length + delta
 *   K<m><f>       a cJSON_Hooks: m and f each c (BV1's counting function) or - (NULL);  KN: a NULL hooks pointer
 * The domain (rule section 4) is enforced here, not by the generator: a step outside it is recorded as skipped, with
 * its reason, identically on both sides as long as the two were SAME up to that step.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <locale.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "cJSON.h"

#ifdef VMC_COVERAGE
int __llvm_profile_write_file(void);
#endif
#if !defined(VMC_CANARY) || !defined(VMC_BUILD) || !defined(VMC_SIDE)
#error "VMC_CANARY, VMC_BUILD and VMC_SIDE are set by the engine at build time"
#endif

/* bundle mode's probe (amendment 1 (3)): present only when the port's glue is linked in (weak: the oracle has none) */
extern void vmc_glue_probe_begin(void) __attribute__((weak));
extern unsigned vmc_glue_probe_mask(void) __attribute__((weak));
static int probe_on;

/* caps (rule O6; the QB12 dev run may lower them, never raise them) */
#define CAP_NODES 1000000
#define CAP_STRING (16u << 20)
#define CAP_DEPTH 2000
#define MAX_STEPS 512
#define MAX_ARGS 6
#define GUARD 64
#define OBS_CAP (64u << 20)

static size_t hsh(uintptr_t p) { p ^= p >> 33; p *= 0xff51afd7ed558ccdULL; p ^= p >> 33; return (size_t)p; }

/* ===================================================================================================================
 * The heap registry (rule O7). Every block allocated through malloc while a case runs is recorded, so the walker never
 * dereferences a pointer that is not a live block start (nodes, owned strings) or inside one of the driver's arenas.
 * In an ASan build the interposition is off and ASan checks every access instead. */
extern void *__libc_malloc(size_t);
extern void __libc_free(void *);
extern void *__libc_calloc(size_t, size_t);
extern void *__libc_realloc(void *, size_t);
#define TOMB ((uintptr_t)1)
typedef struct { uintptr_t p; size_t n; } blk_t;
static blk_t *reg; static size_t reg_cap, reg_fill;
static int reg_on; static long live_blocks;

static void reg_put(uintptr_t p, size_t n);
static void reg_grow(void) {
    size_t oc = reg_cap; blk_t *o = reg;
    reg_cap = oc ? oc * 2 : (size_t)1 << 16; reg = __libc_calloc(reg_cap, sizeof *reg); reg_fill = 0;
    if (!reg) _exit(70);
    for (size_t i = 0; i < oc; i++) if (o[i].p > TOMB) reg_put(o[i].p, o[i].n);
    __libc_free(o);
}
static void reg_put(uintptr_t p, size_t n) {
    if ((reg_fill + 1) * 2 > reg_cap) reg_grow();
    size_t m = reg_cap - 1, i = hsh(p) & m;
    while (reg[i].p > TOMB && reg[i].p != p) i = (i + 1) & m;
    if (reg[i].p == 0) reg_fill++;
    reg[i].p = p; reg[i].n = n;
}
static blk_t *reg_find(uintptr_t p) {
    if (!reg_cap) return NULL;
    size_t m = reg_cap - 1, i = hsh(p) & m;
    while (reg[i].p) { if (reg[i].p == p) return &reg[i]; i = (i + 1) & m; }
    return NULL;
}
#ifndef VMC_ASAN
void *malloc(size_t n) { void *p = __libc_malloc(n); if (p && reg_on) { reg_put((uintptr_t)p, n); live_blocks++; } return p; }
void *calloc(size_t a, size_t b) {
    void *p = __libc_calloc(a, b); if (p && reg_on) { reg_put((uintptr_t)p, a * b); live_blocks++; } return p; }
void free(void *p) {
    if (p && reg_on) { blk_t *b = reg_find((uintptr_t)p); if (b) { b->p = TOMB; live_blocks--; } }
    __libc_free(p);
}
void *realloc(void *o, size_t n) {
    blk_t *b = (o && reg_on) ? reg_find((uintptr_t)o) : NULL;
    void *p = __libc_realloc(o, n);
    if (reg_on && (p || n == 0)) {
        if (b) { b->p = TOMB; live_blocks--; }
        if (p) { reg_put((uintptr_t)p, n); live_blocks++; }
    }
    return p;
}
#endif

/* the driver's own arenas: strings may point into these */
typedef struct { uintptr_t base; size_t len; int step, arg; } arena_t;
static arena_t arenas[MAX_STEPS * MAX_ARGS + 8]; static int n_arenas;
static int arena_of(uintptr_t p, int *step, int *arg, size_t *off, size_t *avail) {
    for (int i = 0; i < n_arenas; i++)
        if (p >= arenas[i].base && p < arenas[i].base + arenas[i].len) {
            *step = arenas[i].step; *arg = arenas[i].arg; *off = p - arenas[i].base;
            *avail = arenas[i].base + arenas[i].len - p; return 1;
        }
    return 0;
}
/* how many bytes may be read at p: inside an arena, or a live heap block that starts at p */
static int readable(const void *p, size_t need, size_t *avail) {
    int s, a; size_t off;
    if (!p) return 0;
    if (arena_of((uintptr_t)p, &s, &a, &off, avail)) return *avail >= need;
#ifdef VMC_ASAN
    *avail = CAP_STRING; return 1;
#else
    blk_t *b = reg_find((uintptr_t)p);
    if (!b) return 0;
    *avail = b->n; return b->n >= need;
#endif
}

/* counting hooks (rule 1.7 and 3, RD4-5): they only count, and never fail an allocation (A2) */
static long hook_allocs, hook_frees;
static int hooks_both_counting;      /* the balance means something only when both malloc_fn and free_fn are BV1's */
static void *count_malloc(size_t n) { void *p = malloc(n); if (p) hook_allocs++; return p; }
static void count_free(void *p) { if (p) { hook_frees++; free(p); } }

/* ===================================================================================================================
 * Output text: one JSON object per step, written by the child to the record pipe. */
typedef struct { char *b; size_t n, cap; int over; } sb_t;
static void sb_add(sb_t *s, const char *x, size_t n) {
    if (s->over) return;
    if (s->n + n + 1 > OBS_CAP) { s->over = 1; return; }
    if (s->n + n + 1 > s->cap) {
        size_t c = s->cap ? s->cap : 4096; while (c < s->n + n + 1) c *= 2;
        char *nb = __libc_realloc(s->b, c); if (!nb) _exit(70); s->b = nb; s->cap = c;
    }
    memcpy(s->b + s->n, x, n); s->n += n; s->b[s->n] = 0;
}
static void sb_s(sb_t *s, const char *x) { sb_add(s, x, strlen(x)); }
static void sb_f(sb_t *s, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void sb_f(sb_t *s, const char *fmt, ...) {
    char t[512]; va_list ap; va_start(ap, fmt); int n = vsnprintf(t, sizeof t, fmt, ap); va_end(ap);
    if (n < 0) n = 0;
    sb_add(s, t, (size_t)n < sizeof t ? (size_t)n : sizeof t - 1);
}
static void sb_hex(sb_t *s, const unsigned char *p, size_t n) {
    static const char h[] = "0123456789abcdef";
    sb_s(s, "\"");
    for (size_t i = 0; i < n; i++) { char t[2] = {h[p[i] >> 4], h[p[i] & 15]}; sb_add(s, t, 2); }
    sb_s(s, "\"");
}
static void sb_dbl(sb_t *s, double d) { uint64_t u; memcpy(&u, &d, 8); sb_f(s, "\"d:0x%016" PRIx64 "\"", u); }
static void sb_str(sb_t *s, const char *x) {      /* a JSON string of plain ASCII from the driver itself */
    sb_s(s, "\""); for (const char *c = x; *c; c++) { if (*c == '"' || *c == '\\') sb_s(s, "\\"); sb_add(s, c, 1); } sb_s(s, "\"");
}

/* ===================================================================================================================
 * The node map, rebuilt from the live roots after every step: node pointer -> (root step, path). Owning links only
 * (child of a non-reference node, next). Strings of mapped nodes go into a second map, to classify shared pointers. */
typedef struct { uintptr_t p; int root; char *path; int via_ref; } node_t;      /* via_ref: reachable only through a reference */
static node_t *nodes; static size_t n_nodes, nodes_cap;
static size_t *nidx; static size_t nidx_cap;
typedef struct { uintptr_t p; size_t node; int which; } str_t;      /* which: 0 valuestring, 1 string */
static str_t *strs; static size_t n_strs, strs_cap;
static size_t *sidx; static size_t sidx_cap;

static void maps_clear(void) {
    for (size_t i = 0; i < n_nodes; i++) __libc_free(nodes[i].path);
    n_nodes = 0; n_strs = 0;
    if (nidx) memset(nidx, 0, nidx_cap * sizeof *nidx);
    if (sidx) memset(sidx, 0, sidx_cap * sizeof *sidx);
}
static long nmap_find(uintptr_t p) {
    if (!nidx_cap) return -1;
    size_t m = nidx_cap - 1, i = hsh(p) & m;
    while (nidx[i]) { if (nodes[nidx[i] - 1].p == p) return (long)nidx[i] - 1; i = (i + 1) & m; }
    return -1;
}
static void idx_rebuild(size_t **idx, size_t *cap, size_t count, uintptr_t (*key)(size_t)) {
    *cap = *cap ? *cap * 2 : 4096; __libc_free(*idx); *idx = __libc_calloc(*cap, sizeof **idx);
    if (!*idx) _exit(70);
    for (size_t j = 0; j < count; j++) { size_t m = *cap - 1, i = hsh(key(j)) & m; while ((*idx)[i]) i = (i + 1) & m; (*idx)[i] = j + 1; }
}
static uintptr_t nkey(size_t j) { return nodes[j].p; }
static uintptr_t skey(size_t j) { return strs[j].p; }
static int nmap_add(uintptr_t p, int root, const char *path) {
    if (nmap_find(p) >= 0) return 0;
    if (n_nodes >= CAP_NODES) return -1;
    if (n_nodes + 1 > nodes_cap) { nodes_cap = nodes_cap ? nodes_cap * 2 : 1024; nodes = __libc_realloc(nodes, nodes_cap * sizeof *nodes); if (!nodes) _exit(70); }
    if ((n_nodes + 1) * 2 > nidx_cap) idx_rebuild(&nidx, &nidx_cap, n_nodes, nkey);
    size_t pl = strlen(path); char *c = __libc_malloc(pl + 1); if (!c) _exit(70); memcpy(c, path, pl + 1);
    nodes[n_nodes] = (node_t){p, root, c, 0};
    size_t m = nidx_cap - 1, i = hsh(p) & m; while (nidx[i]) i = (i + 1) & m; nidx[i] = ++n_nodes;
    return 1;
}
static long smap_find(uintptr_t p) {
    if (!sidx_cap) return -1;
    size_t m = sidx_cap - 1, i = hsh(p) & m;
    while (sidx[i]) { if (strs[sidx[i] - 1].p == p) return (long)sidx[i] - 1; i = (i + 1) & m; }
    return -1;
}
static void smap_add(uintptr_t p, size_t node, int which) {
    if (!p || smap_find(p) >= 0) return;
    if (n_strs + 1 > strs_cap) { strs_cap = strs_cap ? strs_cap * 2 : 1024; strs = __libc_realloc(strs, strs_cap * sizeof *strs); if (!strs) _exit(70); }
    if ((n_strs + 1) * 2 > sidx_cap) idx_rebuild(&sidx, &sidx_cap, n_strs, skey);
    strs[n_strs] = (str_t){p, node, which};
    size_t m = sidx_cap - 1, i = hsh(p) & m; while (sidx[i]) i = (i + 1) & m; sidx[i] = ++n_strs;
}

/* ===================================================================================================================
 * Handles and roots. hd[k]: what step k returned (a cJSON*). alive[k]: the handle may still be used (it is dropped,
 * for good, the first time its node is no longer reachable from a live root). Roots: the trees the driver owns. */
static cJSON *hd[MAX_STEPS]; static int alive[MAX_STEPS];
static cJSON *roots[MAX_STEPS]; static int root_id[MAX_STEPS]; static int n_roots;
static int map_fault; static char map_fault_why[16], map_fault_at[300];

static int is_root(const cJSON *p) { for (int i = 0; i < n_roots; i++) if (roots[i] == p) return i; return -1; }
static void add_root(cJSON *p, int id) { if (p && is_root(p) < 0) { roots[n_roots] = p; root_id[n_roots++] = id; } }
static void drop_root(const cJSON *p) {
    int i = is_root(p); if (i < 0) return;
    for (; i + 1 < n_roots; i++) { roots[i] = roots[i + 1]; root_id[i] = root_id[i + 1]; }
    n_roots--;
}
static int node_ok(const cJSON *n) { size_t av; return readable(n, sizeof(cJSON), &av); }

/* the map of every live root; on a fault (a pointer that is not a node, a cycle, a bound) the map is partial and
 * map_fault says why and where */
static void map_via_refs_hook(void);
static void build_maps(void) {
    maps_clear(); map_fault = 0;
    typedef struct { const cJSON *n; int root, depth; size_t node; } fr_t;
    static fr_t *st; static size_t stc;
    if (!stc) { stc = 4096; st = __libc_malloc(stc * sizeof *st); if (!st) _exit(70); }
    for (int r = 0; r < n_roots && !map_fault; r++) {
        char rp[24]; snprintf(rp, sizeof rp, "%d", root_id[r]);
        if (!node_ok(roots[r])) { map_fault = 1; strcpy(map_fault_why, "UNMAPPED"); snprintf(map_fault_at, sizeof map_fault_at, "%s", rp); break; }
        int a = nmap_add((uintptr_t)roots[r], root_id[r], rp);
        if (a <= 0) { map_fault = 1; strcpy(map_fault_why, a < 0 ? "BOUND" : "CYCLE"); snprintf(map_fault_at, sizeof map_fault_at, "%s", rp); break; }
        size_t sp = 0; st[sp++] = (fr_t){roots[r], root_id[r], 0, n_nodes - 1};
        while (sp && !map_fault) {
            fr_t f = st[--sp];
            const cJSON *n = f.n;
            /* a reference node shares its valuestring with the node it references and does not own it (rule 2.5):
             * only an owning node registers it, so a referenced tree is always found by find_referenced (BV1 dev run
             * fix, 2026-12-09) */
            if (!(n->type & cJSON_IsReference)) smap_add((uintptr_t)n->valuestring, f.node, 0);
            smap_add((uintptr_t)n->string, f.node, 1);
            if (!n->child || (n->type & cJSON_IsReference)) continue;
            if (f.depth + 1 > CAP_DEPTH) { map_fault = 1; strcpy(map_fault_why, "BOUND"); snprintf(map_fault_at, sizeof map_fault_at, "%.280s", nodes[f.node].path); break; }
            /* children in order; pushed in reverse so the first is visited first (pre-order) */
            size_t first = sp; int idx = 0;
            for (const cJSON *c = n->child; c; c = c->next, idx++) {
                char path[300]; snprintf(path, sizeof path, "%.270s/%d", nodes[f.node].path, idx);
                if (!node_ok(c)) { map_fault = 1; strcpy(map_fault_why, "UNMAPPED"); snprintf(map_fault_at, sizeof map_fault_at, "%s", path); break; }
                int ad = nmap_add((uintptr_t)c, f.root, path);
                if (ad <= 0) { map_fault = 1; strcpy(map_fault_why, ad < 0 ? "BOUND" : "CYCLE"); snprintf(map_fault_at, sizeof map_fault_at, "%s", path); break; }
                if (sp + 1 >= stc) { stc *= 2; st = __libc_realloc(st, stc * sizeof *st); if (!st) _exit(70); }
                st[sp++] = (fr_t){c, f.root, f.depth + 1, n_nodes - 1};
            }
            for (size_t a2 = first, b2 = sp ? sp - 1 : 0; sp && a2 < b2; a2++, b2--) { fr_t t = st[a2]; st[a2] = st[b2]; st[b2] = t; }
        }
    }
    map_via_refs_hook();
}
/* second pass: nodes reachable only through a reference's child (a node added to a reference with an empty child, for
 * example). They are classified (their pointers are not UNMAPPED) but not snapshotted: the rule's 2.5 compares a
 * referenced tree where it is owned, and these are owned by no live root. Paths: <reference's path>/@<i>... */
static void map_via_refs(void) {
    for (size_t i = 0; i < n_nodes && !map_fault; i++) {
        const cJSON *n = (const cJSON *)nodes[i].p;
        if (!(n->type & cJSON_IsReference) || !n->child) continue;
        /* the reference's child chain: nodes not yet mapped are added (a chain may run through mapped nodes, e.g. a
         * reference to a root whose next was set by adding to the reference) */
        size_t first = n_nodes; int idx = 0;
        for (const cJSON *c = n->child; c && !map_fault; c = c->next, idx++) {
            char path[300]; snprintf(path, sizeof path, "%.270s/@%d", nodes[i].path, idx);
            if (idx > CAP_NODES) { map_fault = 1; strcpy(map_fault_why, "BOUND"); snprintf(map_fault_at, sizeof map_fault_at, "%s", path); break; }
            if (!node_ok(c)) { map_fault = 1; strcpy(map_fault_why, "UNMAPPED"); snprintf(map_fault_at, sizeof map_fault_at, "%s", path); break; }
            int ad = nmap_add((uintptr_t)c, nodes[i].root, path);
            if (ad < 0) { map_fault = 1; strcpy(map_fault_why, "BOUND"); snprintf(map_fault_at, sizeof map_fault_at, "%s", path); break; }
            if (ad > 0) nodes[n_nodes - 1].via_ref = 1;
        }
        for (size_t j = first; j < n_nodes && !map_fault; j++) {      /* their own owning children */
            const cJSON *m = (const cJSON *)nodes[j].p; int k2 = 0;
            if (!m->child || (m->type & cJSON_IsReference)) continue;
            for (const cJSON *c = m->child; c; c = c->next, k2++) {
                char path[300]; snprintf(path, sizeof path, "%.270s/%d", nodes[j].path, k2);
                if (!node_ok(c)) { map_fault = 1; strcpy(map_fault_why, "UNMAPPED"); snprintf(map_fault_at, sizeof map_fault_at, "%s", path); break; }
                int ad = nmap_add((uintptr_t)c, nodes[j].root, path);
                if (ad < 0) { map_fault = 1; strcpy(map_fault_why, "BOUND"); break; }
                if (ad == 0) break;
                nodes[n_nodes - 1].via_ref = 1;
            }
        }
    }
}
static void map_via_refs_hook(void) { if (!map_fault) map_via_refs(); }
static int live_handle(int k) { return k >= 0 && k < MAX_STEPS && alive[k] && hd[k] && nmap_find((uintptr_t)hd[k]) >= 0; }
static int root_of(const cJSON *p) { long i = nmap_find((uintptr_t)p); return i < 0 ? -1 : nodes[i].root; }

/* roots whose nodes or strings a reference node points into (rule 3: they must stay alive and unchanged) */
static int referenced[MAX_STEPS];
static void find_referenced(void) {
    memset(referenced, 0, sizeof referenced);
    for (size_t i = 0; i < n_nodes; i++) {
        const cJSON *n = (const cJSON *)nodes[i].p;
        if (!(n->type & cJSON_IsReference)) continue;
        int r = root_of(n->child); if (r >= 0) referenced[r] = 1;
        long s = smap_find((uintptr_t)n->valuestring);
        if (s >= 0 && nodes[strs[s].node].p != (uintptr_t)n) referenced[nodes[strs[s].node].root] = 1;
    }
}

/* ---- pointer classes (rule 2.4) ---- */
static void cls_node(sb_t *o, const void *p) {
    if (!p) { sb_s(o, "null"); return; }
    long i = nmap_find((uintptr_t)p);
    if (i >= 0) { sb_s(o, "[\"n\","); sb_str(o, nodes[i].path); sb_s(o, "]"); return; }
    int s, a; size_t off, av;
    if (arena_of((uintptr_t)p, &s, &a, &off, &av)) { sb_f(o, "[\"a\",%d,%d,%zu]", s, a, off); return; }
    /* one past an arena's end is a pointer into it too (rule 1.1: an offset from the base), not readable */
    for (int j = 0; j < n_arenas; j++) if ((uintptr_t)p == arenas[j].base + arenas[j].len) { sb_f(o, "[\"a\",%d,%d,%zu]", arenas[j].step, arenas[j].arg, arenas[j].len); return; }
    sb_s(o, "[\"U\"]");
}
/* a string pointer: NULL, in an arena, a field of a mapped node seen before (shared), or owned (and its bytes) */
static void str_bytes(sb_t *o, const char *p) {
    size_t av;
    if (!readable(p, 1, &av)) { sb_s(o, "[\"U\"]"); return; }
    size_t lim = av < CAP_STRING ? av : CAP_STRING, n = strnlen(p, lim);
    if (n == lim) { sb_s(o, "[\"BOUND\"]"); return; }
    sb_hex(o, (const unsigned char *)p, n);
}
static void cls_str(sb_t *o, const char *p, size_t self_node, int self_which) {
    if (!p) { sb_s(o, "null"); return; }
    int s, a; size_t off, av;
    if (arena_of((uintptr_t)p, &s, &a, &off, &av)) { sb_f(o, "[\"a\",%d,%d,%zu,", s, a, off); str_bytes(o, p); sb_s(o, "]"); return; }
    long k = smap_find((uintptr_t)p);
    if (k >= 0 && !(strs[k].node == self_node && strs[k].which == self_which)) {
        sb_s(o, "[\"f\","); sb_str(o, nodes[strs[k].node].path); sb_f(o, ",%d,", strs[k].which); str_bytes(o, p); sb_s(o, "]"); return; }
    sb_s(o, "[\"o\","); str_bytes(o, p); sb_s(o, "]");
}

/* the canonical snapshot of every live root (rule 2.2): pre-order, every field of every node. A root whose canonical
 * text has not changed since the last step is written as {"r":id,"same":1}: both sides do the same, so a change on one
 * side only, or two different changes, still shows as a difference. */
static uint64_t prev_digest[MAX_STEPS];
static uint64_t fnv(const char *p, size_t n) { uint64_t h = 1469598103934665603ULL; for (size_t i = 0; i < n; i++) { h ^= (unsigned char)p[i]; h *= 1099511628211ULL; } return h; }
static void node_text(sb_t *o, size_t i);
static void snapshot(sb_t *o) {
    if (map_fault) { sb_f(o, "{\"fault\":[\"%s\",", map_fault_why); sb_str(o, map_fault_at); sb_s(o, "]}"); return; }
    sb_s(o, "[");
    size_t i = 0;
    for (int r = 0; r < n_roots; r++) {
        sb_t t = {0};
        size_t j = i;
        int first_node = 1;
        for (; j < n_nodes && nodes[j].root == root_id[r] && !nodes[j].via_ref; j++) { if (!first_node) sb_s(&t, ","); first_node = 0; node_text(&t, j); }
        uint64_t d = fnv(t.b ? t.b : "", t.n);
        if (r) sb_s(o, ",");
        if (t.over) sb_f(o, "{\"r\":%d,\"BOUND\":\"snapshot over the cap\"}", root_id[r]);
        else if (prev_digest[root_id[r]] == d && d) sb_f(o, "{\"r\":%d,\"same\":1}", root_id[r]);
        else { sb_f(o, "{\"r\":%d,\"nodes\":[", root_id[r]); sb_add(o, t.b ? t.b : "", t.n); sb_s(o, "]}"); }
        prev_digest[root_id[r]] = d;
        __libc_free(t.b);
        i = j;
    }
    sb_s(o, "]");
}
static void node_text(sb_t *o, size_t i) {
    {
        const cJSON *n = (const cJSON *)nodes[i].p;
        sb_s(o, "{\"at\":"); sb_str(o, nodes[i].path);
        sb_f(o, ",\"type\":%d", n->type);
        sb_s(o, ",\"vs\":"); cls_str(o, n->valuestring, i, 0);
        sb_s(o, ",\"k\":"); cls_str(o, n->string, i, 1);
        if (isnan(n->valuedouble)) sb_f(o, ",\"cub:vi\":%d", n->valueint);      /* rule N1: (int)NaN is C UB */
        else sb_f(o, ",\"vi\":%d", n->valueint);
        sb_s(o, ",\"vd\":"); sb_dbl(o, n->valuedouble);
        sb_s(o, ",\"nx\":"); cls_node(o, n->next);
        sb_s(o, ",\"pv\":"); cls_node(o, n->prev);
        if (n->type & cJSON_IsReference) { sb_s(o, ",\"ch\":"); cls_node(o, n->child); }
        else sb_f(o, ",\"nch\":%d", n->child ? 1 : 0);
        sb_s(o, "}");
    }
}

/* ===================================================================================================================
 * Arguments. */
typedef struct {
    char kind; long long i; size_t z; double d; int h;
    unsigned char *buf; size_t len;
    const char *slot;
    void *arr; int n;
    cJSON_Hooks hooks; int hooks_null;
} arg_t;
static const char slot_sentinel[1];

static int hexval(int c) { return c >= '0' && c <= '9' ? c - '0' : (c | 32) >= 'a' && (c | 32) <= 'f' ? (c | 32) - 'a' + 10 : -1; }
static int unhex(const char *h, size_t n, unsigned char *out) {
    for (size_t i = 0; i < n; i++) { int a = hexval(h[2 * i]), b = hexval(h[2 * i + 1]); if (a < 0 || b < 0) return -1; out[i] = (unsigned char)(a * 16 + b); }
    return 0;
}
/* [guard page][data, then GUARD bytes of 0xEE (none with tail)][guard page]; tail: the data ends at the page end */
static unsigned char *arena(size_t len, int tail, int step, int argi) {
    size_t pg = (size_t)sysconf(_SC_PAGESIZE), body = len + (tail ? 0 : GUARD), span = (body + pg - 1) / pg * pg;
    if (!span) span = pg;
    unsigned char *m = mmap(NULL, span + 2 * pg, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (m == MAP_FAILED) _exit(70);
    memset(m + pg, 0xEE, span);
    mprotect(m, pg, PROT_NONE); mprotect(m + pg + span, pg, PROT_NONE);
    unsigned char *d = tail ? m + pg + span - len : m + pg;
    arenas[n_arenas++] = (arena_t){(uintptr_t)d, len ? len : 1, step, argi};
    return d;
}
static int guard_intact(const unsigned char *after) { for (int i = 0; i < GUARD; i++) if (after[i] != 0xEE) return 0; return 1; }

/* parses one token; returns 0, or -1 for a malformed token (the engine's own script: an INCONCLUSIVE case) */
static int parse_arg(char *t, arg_t *a, int step, int argi) {
    memset(a, 0, sizeof *a); a->kind = t[0]; char *v = t + 1;
    switch (t[0]) {
    case 'N': return 0;
    case 'I': a->i = strtoll(v, NULL, 10); return 0;
    case 'Z': a->z = (size_t)strtoull(v, NULL, 10); return 0;
    case 'F': { uint64_t u = strtoull(v, NULL, 16); memcpy(&a->d, &u, 8); return 0; }
    case 'H': a->h = atoi(v); return 0;
    case 'J': a->i = strtoll(v, NULL, 10); return 0;
    case 'V': { char *c = strchr(v, ':'); if (!c) return -1; a->h = atoi(v); a->z = (size_t)strtoull(c + 1, NULL, 10); return 0; }
    case 'S': case 'W': {
        size_t n = strlen(v) / 2; a->buf = arena(n + 1, 0, step, argi);
        if (unhex(v, n, a->buf) < 0) return -1;
        a->buf[n] = 0; a->len = n; return 0; }
    case 'B': {
        char *c = strchr(v, ':'); if (!c) return -1; size_t n = (size_t)strtoull(v, NULL, 10);
        if (strlen(c + 1) != 2 * n) return -1;
        a->buf = arena(n, 1, step, argi); if (unhex(c + 1, n, a->buf) < 0) return -1; a->len = n; return 0; }
    case 'P': { size_t n = (size_t)strtoull(v, NULL, 10); a->buf = arena(n, 0, step, argi); memset(a->buf, 0xA5, n); a->len = n; return 0; }
    case 'O': a->slot = slot_sentinel; return 0;
    case 'A': case 'Q': case 'R': case 'T': {
        char *c = strchr(v, ':'); if (!c) return -1; int n = atoi(v); if (n < 0 || n > 4096) return -1;
        size_t el = t[0] == 'A' ? sizeof(int) : t[0] == 'Q' ? sizeof(double) : t[0] == 'R' ? sizeof(float) : sizeof(char *);
        unsigned char *ar = arena(el * (size_t)(n ? n : 1), 0, step, argi);
        char *p = c + 1;
        for (int i = 0; i < n; i++) {
            char *e = strchr(p, ','); if (e) *e = 0;
            if (t[0] == 'A') ((int *)ar)[i] = (int)strtol(p, NULL, 10);
            else if (t[0] == 'Q') { uint64_t u = strtoull(p, NULL, 16); memcpy(&((double *)ar)[i], &u, 8); }
            else if (t[0] == 'R') { uint32_t u = (uint32_t)strtoul(p, NULL, 16); memcpy(&((float *)ar)[i], &u, 4); }
            else if (!strcmp(p, "-")) ((char **)ar)[i] = NULL;
            else { size_t sl = strlen(p) / 2; unsigned char *s = arena(sl + 1, 0, step, argi); if (unhex(p, sl, s) < 0) return -1; s[sl] = 0; ((char **)ar)[i] = (char *)s; }
            if (!e) { if (i + 1 < n) return -1; break; }
            p = e + 1;
        }
        a->arr = ar; a->n = n; return 0; }
    case 'K':
        if (v[0] == 'N') { a->hooks_null = 1; return 0; }
        a->hooks.malloc_fn = v[0] == 'c' ? count_malloc : NULL;
        a->hooks.free_fn = v[1] == 'c' ? count_free : NULL; return 0;
    }
    return -1;
}

/* ===================================================================================================================
 * One step. Writes {"step":k,"call":..,"obs":{..}} to o. */
static int cur_step;
static const char *const PARSE[] = {"cJSON_Parse", "cJSON_ParseWithLength", "cJSON_ParseWithOpts", "cJSON_ParseWithLengthOpts"};

static int is_parse(const char *f) { for (int i = 0; i < 4; i++) if (!strcmp(f, PARSE[i])) return 1; return 0; }

/* tree arguments: NULL, or a live handle; returns 0 and sets *p, or 1 with *why set */
static int tree(arg_t *a, cJSON **p, const char **why) {
    if (a->kind == 'N') { *p = NULL; return 0; }
    if (a->kind != 'H') { *why = "argument is not a handle"; return 1; }
    if (!live_handle(a->h)) { *why = "handle not live"; return 1; }
    *p = hd[a->h]; return 0;
}
static int in_tree_of(const cJSON *node, const cJSON *rootp) { int r = root_of(node), q = root_of(rootp); return r >= 0 && r == q; }
static int is_child(const cJSON *parent, const cJSON *item) {
    if (!parent || (parent->type & cJSON_IsReference)) return 0;
    for (const cJSON *c = parent->child; c; c = c->next) if (c == item) return 1;
    return 0;
}
static int ref_tree(const cJSON *n) { int r = root_of(n); return r >= 0 && referenced[r]; }
static const char *sarg(arg_t *a) { return a->kind == 'N' ? NULL : (const char *)a->buf; }

static void do_step(const char *fn, arg_t *A, int na, sb_t *o) {
    const char *why = NULL; cJSON *x = NULL, *y = NULL, *z = NULL; int k = cur_step;
    build_maps(); find_referenced();
    sb_f(o, "{\"step\":%d,\"call\":", k); sb_str(o, fn); sb_s(o, ",\"obs\":{");
    if (map_fault) { sb_s(o, "\"skip\":\"the trees are faulty\"}}"); return; }
#define NEED(n) do { if (na != (n)) { sb_s(o, "\"skip\":\"bad arity\"}}"); return; } } while (0)
#define SKIP(r) do { sb_s(o, "\"skip\":"); sb_str(o, r); sb_s(o, "}}"); return; } while (0)
#define TREE(i, v) do { if (tree(&A[i], &v, &why)) SKIP(why); } while (0)
#define STRARG(i) do { if (A[i].kind != 'N' && A[i].kind != 'S') SKIP("argument is not a string"); } while (0)
/* rule 3 keeps a referenced tree alive and unchanged; a reference node's child chain is that tree's (or a root whose
 * prev is NULL, which rule 5.11's silent no-ops make corrupt), so mutating through a reference is held out the same way */
#define MUTABLE(v) do { if ((v) && ref_tree(v)) SKIP("the tree is referenced"); \
                        if ((v) && ((v)->type & cJSON_IsReference)) SKIP("the container is a reference"); } while (0)
#define MUTABLE_NODE(v) do { if ((v) && ref_tree(v)) SKIP("the tree is referenced"); } while (0)      /* the node's own fields only */
#define FREEROOT(v) do { if ((v) && is_root(v) < 0) SKIP("the item is not a free root"); } while (0)
    cJSON *ret = NULL; int ret_kind = 0;      /* 1: a new root; 2: a borrowed node */
    int ri = 0; int has_ri = 0; double rd = 0; int has_rd = 0; char *rs = NULL; int rs_kind = 0;   /* rs_kind: 1 caller frees, 2 a node's field, 3 const */

    if (is_parse(fn)) {
        int wl = !strcmp(fn, "cJSON_ParseWithLength") || !strcmp(fn, "cJSON_ParseWithLengthOpts");
        int wo = !strcmp(fn, "cJSON_ParseWithOpts") || !strcmp(fn, "cJSON_ParseWithLengthOpts");
        NEED(1 + wl + 2 * wo);
        if (wl) { if (A[0].kind != 'N' && A[0].kind != 'B') SKIP("value is not a buffer"); if (A[1].kind != 'Z') SKIP("length is not a size"); }
        else STRARG(0);
        if (wl && A[0].kind == 'B' && A[1].z > A[0].len) SKIP("length past the buffer");
        const char **slot = NULL; const char *sv = (const char *)(A[0].kind == 'N' ? NULL : A[0].buf);
        if (wo) { arg_t *s = &A[1 + wl]; if (s->kind != 'N' && s->kind != 'O') SKIP("end is not an out-slot"); slot = s->kind == 'O' ? &s->slot : NULL; }
        int req = wo ? (int)A[2 + wl].i : 0;
        if (!strcmp(fn, "cJSON_Parse")) ret = cJSON_Parse(sv);
        else if (!strcmp(fn, "cJSON_ParseWithLength")) ret = cJSON_ParseWithLength(sv, A[1].z);
        else if (!strcmp(fn, "cJSON_ParseWithOpts")) ret = cJSON_ParseWithOpts(sv, slot, req);
        else ret = cJSON_ParseWithLengthOpts(sv, A[1].z, slot, req);
        ret_kind = 1;
        if (ret) { hd[k] = ret; alive[k] = 1; add_root(ret, k); }
        build_maps();
        sb_s(o, "\"ret\":"); cls_node(o, ret);
        if (slot) { sb_s(o, ",\"end\":"); if (*slot == slot_sentinel) sb_s(o, "\"not written\""); else cls_node(o, *slot); }
        sb_s(o, ",\"err\":"); cls_node(o, cJSON_GetErrorPtr());      /* rule O2: after Parse-family steps only */
        goto snap;
    }
    if (!strcmp(fn, "cJSON_Version")) {      /* rule 1.4: the bytes of the returned string, the pointer not compared (a static) */
        NEED(0); const char *v = cJSON_Version(); sb_s(o, "\"ret\":");
        if (v) { size_t n = strnlen(v, 256); if (n == 256) sb_s(o, "[\"BOUND\"]"); else sb_hex(o, (const unsigned char *)v, n); } else sb_s(o, "null");
        goto snap; }
    if (!strcmp(fn, "cJSON_GetErrorPtr")) { NEED(0); sb_s(o, "\"ret\":"); cls_node(o, cJSON_GetErrorPtr()); goto snap; }
    if (!strcmp(fn, "cJSON_InitHooks")) {
        NEED(1); if (A[0].kind != 'K') SKIP("argument is not hooks");
        if (n_roots) SKIP("cJSON allocations are live");
        cJSON_InitHooks(A[0].hooks_null ? NULL : &A[0].hooks);
        hooks_both_counting = !A[0].hooks_null && A[0].hooks.malloc_fn == count_malloc && A[0].hooks.free_fn == count_free;
        hook_allocs = hook_frees = 0;
        sb_s(o, "\"ret\":null"); goto snap;
    }
    if (!strcmp(fn, "cJSON_malloc")) {
        NEED(1); if (A[0].kind != 'Z') SKIP("size is not a size"); if (A[0].z > ((size_t)1 << 24)) SKIP("size over the cap");
        void *p = cJSON_malloc(A[0].z); sb_f(o, "\"ret\":%s", p ? "\"non-NULL\"" : "null"); cJSON_free(p); goto snap;      /* rule O4 */
    }
    if (!strcmp(fn, "cJSON_free")) { NEED(1); if (A[0].kind != 'N') SKIP("only NULL is in the domain here"); cJSON_free(NULL); sb_s(o, "\"ret\":null"); goto snap; }

    /* printing (rule 1.2) */
    if (!strcmp(fn, "vmc_PrintFreeLibc")) {      /* rule O8: h:152 lets the caller free Print results with plain free */
        NEED(2); TREE(0, x);
        rs = A[1].i ? cJSON_Print(x) : cJSON_PrintUnformatted(x);
        build_maps(); sb_s(o, "\"ret\":");
        if (rs) { sb_s(o, "{\"s\":"); str_bytes(o, rs); sb_s(o, "}"); free(rs); } else sb_s(o, "null");
        goto snap; }
    if (!strcmp(fn, "cJSON_Print") || !strcmp(fn, "cJSON_PrintUnformatted")) {
        NEED(1); TREE(0, x);
        rs = !strcmp(fn, "cJSON_Print") ? cJSON_Print(x) : cJSON_PrintUnformatted(x); rs_kind = 1; goto strret; }
    if (!strcmp(fn, "cJSON_PrintBuffered")) {
        NEED(3); TREE(0, x); if (A[1].i > (1 << 24)) SKIP("prebuffer over the cap");
        rs = cJSON_PrintBuffered(x, (int)A[1].i, (cJSON_bool)A[2].i); rs_kind = 1; goto strret; }
    if (!strcmp(fn, "cJSON_PrintPreallocated") && na == 3 && A[1].kind == 'J') {
        /* J<delta>: a buffer of (this side's printed length + delta) bytes, to sweep the boundary (rule 5.6). The length
         * is measured with Print/PrintUnformatted: cJSON 1.7.19's PrintBuffered with prebuffer 0 under custom hooks
         * reads one byte past a 0-byte block (ensure's memcpy of offset + 1, cJSON.c:561), which ASan reports */
        TREE(0, x);
        char *pr = A[2].i ? cJSON_Print(x) : cJSON_PrintUnformatted(x);      /* not PrintBuffered(.., 0, ..): see below */
        long want = (pr ? (long)strlen(pr) : 0) + A[1].i; cJSON_free(pr);
        if (want < 0) want = 0;
        if (want > (1 << 24)) SKIP("length over the cap");
        A[3] = A[2]; A[2].kind = 'I'; A[2].i = want;
        A[1].kind = 'P'; A[1].len = (size_t)want; A[1].buf = arena((size_t)want, 0, k, 1); memset(A[1].buf, 0xA5, (size_t)want);
        na = 4;
    }
    if (!strcmp(fn, "cJSON_PrintPreallocated")) {
        NEED(4); TREE(0, x); if (A[1].kind != 'N' && A[1].kind != 'P') SKIP("buffer is not a buffer");
        int len = (int)A[2].i; if (A[1].kind == 'P' && len > (int)A[1].len) SKIP("length past the buffer");
        if (A[1].kind == 'N' && len > 0) SKIP("NULL buffer with a length");
        ri = cJSON_PrintPreallocated(x, (char *)(A[1].kind == 'P' ? A[1].buf : NULL), len, (cJSON_bool)A[3].i); has_ri = 1;
        sb_f(o, "\"ret\":%d", ri);
        if (A[1].kind == 'P') { sb_s(o, ",\"buf\":"); sb_hex(o, A[1].buf, A[1].len); sb_f(o, ",\"guard\":%d", guard_intact(A[1].buf + A[1].len)); }
        goto snap; }

    if (!strcmp(fn, "cJSON_Delete")) {
        NEED(1); TREE(0, x); if (x && is_root(x) < 0) SKIP("not a root the driver owns"); MUTABLE(x);
        cJSON_Delete(x); if (x) drop_root(x); sb_s(o, "\"ret\":null"); goto snap; }

    /* read-only accessors (rule 1.4) */
    if (!strcmp(fn, "cJSON_GetArraySize")) { NEED(1); TREE(0, x); ri = cJSON_GetArraySize(x); has_ri = 1; goto intret; }
    if (!strcmp(fn, "cJSON_GetArrayItem")) { NEED(2); TREE(0, x); ret = cJSON_GetArrayItem(x, (int)A[1].i); ret_kind = 2; goto nodret; }
    if (!strcmp(fn, "cJSON_GetObjectItem") || !strcmp(fn, "cJSON_GetObjectItemCaseSensitive")) {
        NEED(2); TREE(0, x); STRARG(1);
        ret = fn[19] ? cJSON_GetObjectItemCaseSensitive(x, sarg(&A[1])) : cJSON_GetObjectItem(x, sarg(&A[1])); ret_kind = 2; goto nodret; }
    if (!strcmp(fn, "cJSON_HasObjectItem")) { NEED(2); TREE(0, x); STRARG(1); ri = cJSON_HasObjectItem(x, sarg(&A[1])); has_ri = 1; goto intret; }
    if (!strcmp(fn, "cJSON_GetStringValue")) { NEED(1); TREE(0, x); rs = cJSON_GetStringValue(x); rs_kind = 2; goto strret; }
    if (!strcmp(fn, "cJSON_GetNumberValue")) { NEED(1); TREE(0, x); rd = cJSON_GetNumberValue(x); has_rd = 1; goto dblret; }
    {
        static const struct { const char *n; cJSON_bool (*f)(const cJSON *const); } IS[] = {
            {"cJSON_IsInvalid", cJSON_IsInvalid}, {"cJSON_IsFalse", cJSON_IsFalse}, {"cJSON_IsTrue", cJSON_IsTrue},
            {"cJSON_IsBool", cJSON_IsBool}, {"cJSON_IsNull", cJSON_IsNull}, {"cJSON_IsNumber", cJSON_IsNumber},
            {"cJSON_IsString", cJSON_IsString}, {"cJSON_IsArray", cJSON_IsArray}, {"cJSON_IsObject", cJSON_IsObject},
            {"cJSON_IsRaw", cJSON_IsRaw}};
        for (size_t i = 0; i < sizeof IS / sizeof IS[0]; i++)
            if (!strcmp(fn, IS[i].n)) { NEED(1); TREE(0, x); ri = IS[i].f(x); has_ri = 1; goto intret; }
    }
    if (!strcmp(fn, "cJSON_Compare")) { NEED(3); TREE(0, x); TREE(1, y); ri = cJSON_Compare(x, y, (cJSON_bool)A[2].i); has_ri = 1; goto intret; }

    /* constructors (rule 1.5) */
    if (!strcmp(fn, "cJSON_CreateNull")) { NEED(0); ret = cJSON_CreateNull(); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateTrue")) { NEED(0); ret = cJSON_CreateTrue(); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateFalse")) { NEED(0); ret = cJSON_CreateFalse(); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateArray")) { NEED(0); ret = cJSON_CreateArray(); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateObject")) { NEED(0); ret = cJSON_CreateObject(); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateBool")) { NEED(1); ret = cJSON_CreateBool((cJSON_bool)A[0].i); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateNumber")) { NEED(1); if (A[0].kind != 'F') SKIP("not a double"); ret = cJSON_CreateNumber(A[0].d); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateString")) { NEED(1); STRARG(0); ret = cJSON_CreateString(sarg(&A[0])); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateRaw")) { NEED(1); STRARG(0); ret = cJSON_CreateRaw(sarg(&A[0])); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateStringReference")) { NEED(1); STRARG(0); ret = cJSON_CreateStringReference(sarg(&A[0])); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateObjectReference") || !strcmp(fn, "cJSON_CreateArrayReference")) {
        NEED(1); TREE(0, x); ret = fn[12] == 'O' ? cJSON_CreateObjectReference(x) : cJSON_CreateArrayReference(x); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_CreateIntArray") || !strcmp(fn, "cJSON_CreateFloatArray") || !strcmp(fn, "cJSON_CreateDoubleArray") || !strcmp(fn, "cJSON_CreateStringArray")) {
        NEED(2); char want = fn[12] == 'I' ? 'A' : fn[12] == 'F' ? 'R' : fn[12] == 'D' ? 'Q' : 'T';
        if (A[0].kind != 'N' && A[0].kind != want) SKIP("not the array type");
        int cnt = (int)A[1].i; if (A[0].kind != 'N' && cnt > A[0].n) SKIP("count past the array");      /* h:221 */
        if (A[0].kind == 'N' && cnt > 0) SKIP("NULL array with a count");
        void *arr = A[0].kind == 'N' ? NULL : A[0].arr;
        ret = want == 'A' ? cJSON_CreateIntArray(arr, cnt) : want == 'R' ? cJSON_CreateFloatArray(arr, cnt)
            : want == 'Q' ? cJSON_CreateDoubleArray(arr, cnt) : cJSON_CreateStringArray((const char *const *)arr, cnt);
        ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_Duplicate")) { NEED(2); TREE(0, x); ret = cJSON_Duplicate(x, (cJSON_bool)A[1].i); ret_kind = 1; goto nodret; }

    /* tree mutators (rule 1.6) */
    if (!strcmp(fn, "cJSON_AddItemToArray") || !strcmp(fn, "cJSON_AddItemReferenceToArray")) {
        int refm = !strcmp(fn, "cJSON_AddItemReferenceToArray"); NEED(2); TREE(0, x); TREE(1, y); MUTABLE(x);
        if (!refm) { FREEROOT(y); if (x && y && x != y && in_tree_of(x, y)) SKIP("adding a node to its own descendant"); MUTABLE(y); }
        ri = refm ? cJSON_AddItemReferenceToArray(x, y) : cJSON_AddItemToArray(x, y); has_ri = 1;
        if (!refm && ri && y) drop_root(y);
        goto intret; }
    if (!strcmp(fn, "cJSON_AddItemToObject") || !strcmp(fn, "cJSON_AddItemToObjectCS") || !strcmp(fn, "cJSON_AddItemReferenceToObject")) {
        int refm = !strcmp(fn, "cJSON_AddItemReferenceToObject"), cs = !strcmp(fn, "cJSON_AddItemToObjectCS"); NEED(3); TREE(0, x); STRARG(1); TREE(2, y); MUTABLE(x);
        if (!refm) { FREEROOT(y); if (x && y && x != y && in_tree_of(x, y)) SKIP("adding a node to its own descendant"); MUTABLE(y); }
        ri = refm ? cJSON_AddItemReferenceToObject(x, sarg(&A[1]), y) : cs ? cJSON_AddItemToObjectCS(x, sarg(&A[1]), y)
           : cJSON_AddItemToObject(x, sarg(&A[1]), y);
        has_ri = 1; if (!refm && ri && y) drop_root(y);
        goto intret; }
    if (!strcmp(fn, "cJSON_DetachItemViaPointer")) {
        NEED(2); TREE(0, x); TREE(1, y); if (y && !is_child(x, y)) SKIP("item is not a child of parent"); MUTABLE(x);
        ret = cJSON_DetachItemViaPointer(x, y); ret_kind = 1; goto nodret; }
    if (!strcmp(fn, "cJSON_DetachItemFromArray") || !strcmp(fn, "cJSON_DeleteItemFromArray")) {
        NEED(2); TREE(0, x); MUTABLE(x);
        if (fn[6] == 'D' && fn[7] == 'e' && fn[8] == 't') { ret = cJSON_DetachItemFromArray(x, (int)A[1].i); ret_kind = 1; goto nodret; }
        cJSON_DeleteItemFromArray(x, (int)A[1].i); sb_s(o, "\"ret\":null"); goto snap; }
    if (!strncmp(fn, "cJSON_DetachItemFromObject", 26) || !strncmp(fn, "cJSON_DeleteItemFromObject", 26)) {
        NEED(2); TREE(0, x); STRARG(1); MUTABLE(x);
        int cs = fn[26] == 'C', det = fn[8] == 't';
        if (det) { ret = cs ? cJSON_DetachItemFromObjectCaseSensitive(x, sarg(&A[1])) : cJSON_DetachItemFromObject(x, sarg(&A[1])); ret_kind = 1; goto nodret; }
        if (cs) cJSON_DeleteItemFromObjectCaseSensitive(x, sarg(&A[1])); else cJSON_DeleteItemFromObject(x, sarg(&A[1]));
        sb_s(o, "\"ret\":null"); goto snap; }
    if (!strcmp(fn, "cJSON_InsertItemInArray")) {
        NEED(3); TREE(0, x); TREE(2, y); FREEROOT(y); MUTABLE(x); MUTABLE(y);
        if (x && y && x != y && in_tree_of(x, y)) SKIP("adding a node to its own descendant");
        ri = cJSON_InsertItemInArray(x, (int)A[1].i, y); has_ri = 1; if (ri && y) drop_root(y); goto intret; }
    if (!strcmp(fn, "cJSON_ReplaceItemViaPointer")) {
        NEED(3); TREE(0, x); TREE(1, y); TREE(2, z);
        if (y && !is_child(x, y)) SKIP("item is not a child of parent");
        if (z && z != y) { FREEROOT(z); if (x && in_tree_of(x, z)) SKIP("adding a node to its own descendant"); }
        MUTABLE(x); MUTABLE(z);
        ri = cJSON_ReplaceItemViaPointer(x, y, z); has_ri = 1; if (ri && z && z != y) drop_root(z); goto intret; }
    if (!strcmp(fn, "cJSON_ReplaceItemInArray")) {
        NEED(3); TREE(0, x); TREE(2, z); FREEROOT(z); MUTABLE(x); MUTABLE(z);
        if (x && z && x != z && in_tree_of(x, z)) SKIP("adding a node to its own descendant");
        ri = cJSON_ReplaceItemInArray(x, (int)A[1].i, z); has_ri = 1; if (ri && z) drop_root(z); goto intret; }
    if (!strcmp(fn, "cJSON_ReplaceItemInObject") || !strcmp(fn, "cJSON_ReplaceItemInObjectCaseSensitive")) {
        NEED(3); TREE(0, x); STRARG(1); TREE(2, z); FREEROOT(z); MUTABLE(x); MUTABLE(z);
        if (x && z && x != z && in_tree_of(x, z)) SKIP("adding a node to its own descendant");
        ri = fn[25] ? cJSON_ReplaceItemInObjectCaseSensitive(x, sarg(&A[1]), z) : cJSON_ReplaceItemInObject(x, sarg(&A[1]), z);
        has_ri = 1; if (ri && z) drop_root(z); goto intret; }
    if (!strncmp(fn, "cJSON_Add", 9) && strstr(fn, "ToObject")) {
        /* cJSON_Add{Null,True,False,Bool,Number,String,Raw,Object,Array}ToObject */
        const char *t = fn + 9;
        NEED(!strncmp(t, "Bool", 4) || !strncmp(t, "Number", 6) || !strncmp(t, "String", 6) || !strncmp(t, "Raw", 3) ? 3 : 2);
        TREE(0, x); STRARG(1); MUTABLE(x);
        const char *nm = sarg(&A[1]);
        if (!strncmp(t, "Null", 4)) ret = cJSON_AddNullToObject(x, nm);
        else if (!strncmp(t, "True", 4)) ret = cJSON_AddTrueToObject(x, nm);
        else if (!strncmp(t, "False", 5)) ret = cJSON_AddFalseToObject(x, nm);
        else if (!strncmp(t, "Bool", 4)) ret = cJSON_AddBoolToObject(x, nm, (cJSON_bool)A[2].i);
        else if (!strncmp(t, "Number", 6)) { if (A[2].kind != 'F') SKIP("not a double"); ret = cJSON_AddNumberToObject(x, nm, A[2].d); }
        else if (!strncmp(t, "String", 6)) { STRARG(2); ret = cJSON_AddStringToObject(x, nm, sarg(&A[2])); }
        else if (!strncmp(t, "Raw", 3)) { STRARG(2); ret = cJSON_AddRawToObject(x, nm, sarg(&A[2])); }
        else if (!strncmp(t, "Object", 6)) ret = cJSON_AddObjectToObject(x, nm);
        else if (!strncmp(t, "Array", 5)) ret = cJSON_AddArrayToObject(x, nm);
        else SKIP("unknown function");
        ret_kind = 2; goto nodret; }
    if (!strcmp(fn, "cJSON_SetNumberHelper")) {
        NEED(2); TREE(0, x); if (!x) SKIP("NULL object (the C does not check it)"); if (A[1].kind != 'F') SKIP("not a double"); MUTABLE_NODE(x);
        rd = cJSON_SetNumberHelper(x, A[1].d); has_rd = 1; goto dblret; }
    if (!strcmp(fn, "cJSON_SetValuestring")) {      /* rule 4: o may be a reference (the C returns NULL and changes nothing) */
        NEED(2); TREE(0, x); MUTABLE_NODE(x);
        const char *sv;
        if (A[1].kind == 'V') {
            if (!live_handle(A[1].h)) SKIP("handle not live");
            const char *base = hd[A[1].h]->valuestring; size_t av;
            if (!base || !readable(base, 1, &av)) SKIP("no readable valuestring");
            size_t l = strnlen(base, av); if (l == av) SKIP("valuestring not terminated");
            if (A[1].z > l) SKIP("offset past the string");
            sv = base + A[1].z;
        } else { STRARG(1); sv = sarg(&A[1]); }
        rs = cJSON_SetValuestring(x, sv); rs_kind = 2; goto strret; }
    if (!strcmp(fn, "cJSON_Minify")) {
        NEED(1); if (A[0].kind != 'N' && A[0].kind != 'W') SKIP("not a writable buffer");
        cJSON_Minify(A[0].kind == 'W' ? (char *)A[0].buf : NULL);
        sb_s(o, "\"ret\":null");
        if (A[0].kind == 'W') { sb_s(o, ",\"buf\":"); sb_hex(o, A[0].buf, A[0].len + 1); sb_f(o, ",\"guard\":%d", guard_intact(A[0].buf + A[0].len + 1)); }
        goto snap; }
    SKIP("unknown function");

nodret:
    if (ret) { hd[k] = ret; alive[k] = 1; if (ret_kind == 1) add_root(ret, k); }
    build_maps();
    sb_s(o, "\"ret\":"); cls_node(o, ret); goto snap;
intret:
    (void)has_ri; sb_f(o, "\"ret\":%d", ri); goto snap;
dblret:
    (void)has_rd; sb_s(o, "\"ret\":"); sb_dbl(o, rd); goto snap;
strret:
    build_maps();
    sb_s(o, "\"ret\":");
    if (rs_kind == 1) { if (rs) { sb_s(o, "{\"s\":"); str_bytes(o, rs); sb_s(o, "}"); cJSON_free(rs); } else sb_s(o, "null"); }
    else cls_str(o, rs, (size_t)-1, -1);
    goto snap;
snap:
    build_maps();
    /* a handle is dropped for good once its node is no longer reachable from a live root */
    for (int j = 0; j <= k; j++) if (alive[j] && hd[j] && nmap_find((uintptr_t)hd[j]) < 0) alive[j] = 0;
    sb_s(o, ",\"snap\":"); snapshot(o); sb_s(o, "}}");
#undef NEED
#undef SKIP
#undef TREE
#undef STRARG
#undef MUTABLE
#undef FREEROOT
#undef MUTABLE_NODE
}

/* ===================================================================================================================
 * One case, in the child: run the steps, then delete every root and record the balances (rule 3). */
static void run_case(char **lines, int n, int out) {
    sb_t o = {0};
    reg_on = 1; live_blocks = 0; hook_allocs = hook_frees = 0; hooks_both_counting = 0;
    if (probe_on && vmc_glue_probe_begin) vmc_glue_probe_begin();
    n_roots = 0; memset(hd, 0, sizeof hd); memset(alive, 0, sizeof alive); n_arenas = 0; memset(prev_digest, 0, sizeof prev_digest);
    for (int k = 0; k < n && k < MAX_STEPS; k++) {
        cur_step = k;
        char *save = NULL, *fn = strtok_r(lines[k] + 2, " ", &save);
        arg_t A[MAX_ARGS]; int na = 0, bad = 0; char *t;
        while ((t = strtok_r(NULL, " ", &save))) { if (na == MAX_ARGS || parse_arg(t, &A[na], k, na) < 0) { bad = 1; break; } na++; }
        o.n = 0; o.over = 0;
        if (bad || !fn) { sb_f(&o, "{\"step\":%d,\"call\":\"<malformed>\",\"obs\":{\"skip\":\"malformed step\"}}", k); }
        else do_step(fn, A, na, &o);
        if (o.over) { o.n = 0; o.over = 0; sb_f(&o, "{\"step\":%d,\"call\":", k); sb_str(&o, fn ? fn : "?"); sb_s(&o, ",\"obs\":{\"BOUND\":\"record over the cap\"}}"); }
        sb_s(&o, "\n");
        for (size_t w = 0; w < o.n;) { ssize_t r = write(out, o.b + w, o.n - w); if (r <= 0) _exit(71); w += (size_t)r; }
    }
    /* the end: every root the driver still owns, deleted in creation order (no reads between) */
    for (int i = 0; i < n_roots; i++) cJSON_Delete(roots[i]);
    n_roots = 0;
    o.n = 0;
    /* rule 3: with both counting hooks on, blocks allocated through malloc_fn minus those released through free_fn;
     * with one or none, counts are an allocation strategy (rule 1.7: not compared), so no balance is recorded */
    if (hooks_both_counting) sb_f(&o, "{\"step\":%d,\"call\":\"<end>\",\"obs\":{\"hook_balance\":%ld", n < MAX_STEPS ? n : MAX_STEPS, hook_allocs - hook_frees);
    else sb_f(&o, "{\"step\":%d,\"call\":\"<end>\",\"obs\":{\"hook_balance\":null", n < MAX_STEPS ? n : MAX_STEPS);
#ifndef VMC_ASAN
    sb_f(&o, ",\"live_blocks\":%ld", live_blocks);
#endif
    if (probe_on && vmc_glue_probe_mask) sb_f(&o, ",\"probe_mask\":%u", vmc_glue_probe_mask());
    sb_s(&o, "}}\n");
    for (size_t w = 0; w < o.n;) { ssize_t r = write(out, o.b + w, o.n - w); if (r <= 0) _exit(71); w += (size_t)r; }
#ifdef VMC_COVERAGE
    __llvm_profile_write_file();      /* _exit skips the profile runtime's own exit hook */
#endif
    _exit(0);
}

/* ===================================================================================================================
 * The parent: the record writer. It forks one child per case, reads its step lines, and writes them with the canary
 * and the build's sha256; then the case's end line with its outcome. */
static const char *const SAN[] = {"ERROR: AddressSanitizer", "ERROR: LeakSanitizer", "runtime error:", "SUMMARY: UndefinedBehaviorSanitizer"};

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (double)t.tv_sec + (double)t.tv_nsec / 1e9; }

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: worker <script> <records out> [<timeouts>]\n"); return 2; }
    FILE *sf = fopen(argv[1], "rb"); if (!sf) { perror("script"); return 2; }
    FILE *of = fopen(argv[2], "wb"); if (!of) { perror("records"); return 2; }
    static double tmo[1 << 20];      /* HF-M3 (L2): every case number the generators use */ for (size_t i = 0; i < sizeof tmo / sizeof tmo[0]; i++) tmo[i] = 10.0;
    if (argc > 3) { FILE *tf = fopen(argv[3], "r"); int c; double s; if (tf) { while (fscanf(tf, "%d %lf", &c, &s) == 2) if (c >= 0 && c < (1 << 20)) tmo[c] = s; fclose(tf); } }
    signal(SIGPIPE, SIG_IGN);
    /* rule A1: a comma-decimal LC_NUMERIC run, recorded only; the driver otherwise never calls setlocale (the "C" locale) */
    /* RD4-9's second run: one allocation of a run-local random size before the first case shifts the heap's low address
     * bits between the two runs, so that address-dependent behaviour shows more often (never the seed: getrandom) */
    if (getenv("VMC_HEAP_SHIFT")) {
        unsigned r = 0; if (getrandom(&r, sizeof r, 0) != sizeof r) r = (unsigned)getpid();
        void *volatile shift = __libc_malloc(16 + (r % 65536) * 16); (void)shift;
    }
    probe_on = getenv("VMC_PROBE") != NULL;
    const char *sa = getenv("VMC_STOP_AFTER");      /* HF erratum E2.2 */
    int stop_after = sa ? atoi(sa) : 0, consec = 0, ntmo = 0;
    const char *loc = getenv("VMC_LOCALE");
    if (loc && *loc && !setlocale(LC_NUMERIC, loc)) { fprintf(stderr, "locale %s not available\n", loc); return 5; }
    fprintf(of, "{\"vmc\":1,\"side\":\"%s\",\"c\":\"%s\",\"b\":\"%s\"}\n", VMC_SIDE, VMC_CANARY, VMC_BUILD);
    char *line = NULL; size_t cap = 0; ssize_t len; int ncase = 0, cur = -1;
    char **steps = __libc_malloc(sizeof(char *) * MAX_STEPS); int ns = 0;
    while ((len = getline(&line, &cap, sf)) > 0) {
        if (line[len - 1] == '\n') line[--len] = 0;
        if (line[0] == 'C') { cur = atoi(line + 2); ns = 0; continue; }
        if (line[0] == 'S') { if (ns < MAX_STEPS) { steps[ns] = __libc_malloc((size_t)len + 1); memcpy(steps[ns++], line, (size_t)len + 1); } continue; }
        if (line[0] != 'D' || cur < 0) continue;
        int rp[2], ep[2]; if (pipe(rp) || pipe(ep)) return 3;
        fflush(of);      /* nothing buffered may be inherited by the child */
        double t0 = now();
        pid_t pid = fork();
        if (pid == 0) {
            close(rp[0]); close(ep[0]);
            int dn = open("/dev/null", O_WRONLY); dup2(dn, 1); dup2(ep[1], 2); close(dn); close(ep[1]);
            close(fileno(of)); close(fileno(sf));      /* the child (the side's code) keeps no handle on the record */
            run_case(steps, ns, rp[1]);      /* ends with _exit: the parent's stdio is never flushed here */
        }
        close(rp[1]); close(ep[1]);
        fcntl(rp[0], F_SETFL, O_NONBLOCK); fcntl(ep[0], F_SETFL, O_NONBLOCK);
        sb_t rec = {0}, err = {0}; int timed_out = 0, ropen = 1, eopen = 1;
        double limit = cur < (1 << 20) ? tmo[cur] : 10.0;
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
               if (!strcmp(outcome, "returned") && !(WIFEXITED(st) && WEXITSTATUS(st) == 0)) outcome = "crashed"; }
        /* the child's step lines: the child runs the port's code, so its text is never spliced into the record. Each
         * complete line goes in as hex under "rec"; the engine decodes it and accepts only {step, call, obs} */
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
        for (int i = 0; i < ns; i++) __libc_free(steps[i]);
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
