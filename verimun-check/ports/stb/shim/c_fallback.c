/* verimun-check's stb hybrid shim, C half (DRAFT; texts b r1 and b3 r2, build/review/STB_zlib_png_texts_*).
 *
 * The pinned C, as the hybrid's fallback for the formats the port hasn't translated (rule r5 §0): driver/stb/stb_impl.c
 * (the zero build: calloc heap, sized realloc fill, -ftrivial-auto-var-init=zero) compiled once more, with every
 * public name renamed vmc_c_*. Built with the same flags as the C side: clang -std=gnu11 -O2 -fwrapv
 * -ftrivial-auto-var-init=zero -I<driver/stb> -I<the C's dir> -c c_fallback.c.
 *
 * What this file adds over the C (and nothing else):
 *  - the public stbi_* symbols the port does NOT provide in this family, each a one-line forward to the C
 *    ("stays your C": loadf*, is_hdr*, load_gif_from_memory, the setters, the gamma/scale calls, image_free,
 *    failure_reason, and the PNG-capable forms the zlib_png family doesn't claim);
 *  - the one reason slot (the C's own stbi__g_failure_reason) and the global flags (the C's own merge), read and set
 *    by the Rust half;
 *  - the info / is_16 chain's steps over the C's own static functions, in the C's order: stbi__info_main :7632-7670,
 *    stbi__is_16_main :7674-7687;
 *  - a recorder over every callback/FILE* read the chain's C context makes, for the core's replay (b3 r2).
 * The C's PNG step here runs for the context's state only: it returns nothing (its result goes to a counter only).
 */
#define stbi_load_from_memory                         vmc_c_stbi_load_from_memory
#define stbi_load_from_callbacks                      vmc_c_stbi_load_from_callbacks
#define stbi_load                                     vmc_c_stbi_load
#define stbi_load_from_file                           vmc_c_stbi_load_from_file
#define stbi_load_gif_from_memory                     vmc_c_stbi_load_gif_from_memory
#define stbi_load_16_from_memory                      vmc_c_stbi_load_16_from_memory
#define stbi_load_16_from_callbacks                   vmc_c_stbi_load_16_from_callbacks
#define stbi_load_16                                  vmc_c_stbi_load_16
#define stbi_load_from_file_16                        vmc_c_stbi_load_from_file_16
#define stbi_loadf_from_memory                        vmc_c_stbi_loadf_from_memory
#define stbi_loadf_from_callbacks                     vmc_c_stbi_loadf_from_callbacks
#define stbi_loadf                                    vmc_c_stbi_loadf
#define stbi_loadf_from_file                          vmc_c_stbi_loadf_from_file
#define stbi_hdr_to_ldr_gamma                         vmc_c_stbi_hdr_to_ldr_gamma
#define stbi_hdr_to_ldr_scale                         vmc_c_stbi_hdr_to_ldr_scale
#define stbi_ldr_to_hdr_gamma                         vmc_c_stbi_ldr_to_hdr_gamma
#define stbi_ldr_to_hdr_scale                         vmc_c_stbi_ldr_to_hdr_scale
#define stbi_is_hdr_from_callbacks                    vmc_c_stbi_is_hdr_from_callbacks
#define stbi_is_hdr_from_memory                       vmc_c_stbi_is_hdr_from_memory
#define stbi_is_hdr                                   vmc_c_stbi_is_hdr
#define stbi_is_hdr_from_file                         vmc_c_stbi_is_hdr_from_file
#define stbi_failure_reason                           vmc_c_stbi_failure_reason
#define stbi_image_free                               vmc_c_stbi_image_free
#define stbi_info_from_memory                         vmc_c_stbi_info_from_memory
#define stbi_info_from_callbacks                      vmc_c_stbi_info_from_callbacks
#define stbi_is_16_bit_from_memory                    vmc_c_stbi_is_16_bit_from_memory
#define stbi_is_16_bit_from_callbacks                 vmc_c_stbi_is_16_bit_from_callbacks
#define stbi_info                                     vmc_c_stbi_info
#define stbi_info_from_file                           vmc_c_stbi_info_from_file
#define stbi_is_16_bit                                vmc_c_stbi_is_16_bit
#define stbi_is_16_bit_from_file                      vmc_c_stbi_is_16_bit_from_file
#define stbi_set_unpremultiply_on_load                vmc_c_stbi_set_unpremultiply_on_load
#define stbi_convert_iphone_png_to_rgb                vmc_c_stbi_convert_iphone_png_to_rgb
#define stbi_set_flip_vertically_on_load              vmc_c_stbi_set_flip_vertically_on_load
#define stbi_set_unpremultiply_on_load_thread         vmc_c_stbi_set_unpremultiply_on_load_thread
#define stbi_convert_iphone_png_to_rgb_thread         vmc_c_stbi_convert_iphone_png_to_rgb_thread
#define stbi_set_flip_vertically_on_load_thread       vmc_c_stbi_set_flip_vertically_on_load_thread
#define stbi_zlib_decode_malloc_guesssize             vmc_c_stbi_zlib_decode_malloc_guesssize
#define stbi_zlib_decode_malloc_guesssize_headerflag  vmc_c_stbi_zlib_decode_malloc_guesssize_headerflag
#define stbi_zlib_decode_malloc                       vmc_c_stbi_zlib_decode_malloc
#define stbi_zlib_decode_buffer                       vmc_c_stbi_zlib_decode_buffer
#define stbi_zlib_decode_noheader_malloc              vmc_c_stbi_zlib_decode_noheader_malloc
#define stbi_zlib_decode_noheader_buffer              vmc_c_stbi_zlib_decode_noheader_buffer
#include "stb_impl.c"
#undef stbi_load_from_memory
#undef stbi_load_from_callbacks
#undef stbi_load
#undef stbi_load_from_file
#undef stbi_load_gif_from_memory
#undef stbi_load_16_from_memory
#undef stbi_load_16_from_callbacks
#undef stbi_load_16
#undef stbi_load_from_file_16
#undef stbi_loadf_from_memory
#undef stbi_loadf_from_callbacks
#undef stbi_loadf
#undef stbi_loadf_from_file
#undef stbi_hdr_to_ldr_gamma
#undef stbi_hdr_to_ldr_scale
#undef stbi_ldr_to_hdr_gamma
#undef stbi_ldr_to_hdr_scale
#undef stbi_is_hdr_from_callbacks
#undef stbi_is_hdr_from_memory
#undef stbi_is_hdr
#undef stbi_is_hdr_from_file
#undef stbi_failure_reason
#undef stbi_image_free
#undef stbi_info_from_memory
#undef stbi_info_from_callbacks
#undef stbi_is_16_bit_from_memory
#undef stbi_is_16_bit_from_callbacks
#undef stbi_info
#undef stbi_info_from_file
#undef stbi_is_16_bit
#undef stbi_is_16_bit_from_file
#undef stbi_set_unpremultiply_on_load
#undef stbi_convert_iphone_png_to_rgb
#undef stbi_set_flip_vertically_on_load
#undef stbi_set_unpremultiply_on_load_thread
#undef stbi_convert_iphone_png_to_rgb_thread
#undef stbi_set_flip_vertically_on_load_thread
#undef stbi_zlib_decode_malloc_guesssize
#undef stbi_zlib_decode_malloc_guesssize_headerflag
#undef stbi_zlib_decode_malloc
#undef stbi_zlib_decode_buffer
#undef stbi_zlib_decode_noheader_malloc
#undef stbi_zlib_decode_noheader_buffer

#include <stdio.h>
#include <unistd.h>

/* ---- "stays your C": the public names the port doesn't provide in this family, forwarded unchanged ---- */
stbi_uc *stbi_load_gif_from_memory(stbi_uc const *b, int len, int **delays, int *x, int *y, int *z, int *comp, int req)
{ return vmc_c_stbi_load_gif_from_memory(b, len, delays, x, y, z, comp, req); }
stbi_us *stbi_load_16_from_callbacks(stbi_io_callbacks const *cb, void *u, int *x, int *y, int *comp, int req)
{ return vmc_c_stbi_load_16_from_callbacks(cb, u, x, y, comp, req); }
stbi_us *stbi_load_16(char const *fn, int *x, int *y, int *comp, int req) { return vmc_c_stbi_load_16(fn, x, y, comp, req); }
stbi_us *stbi_load_from_file_16(FILE *f, int *x, int *y, int *comp, int req) { return vmc_c_stbi_load_from_file_16(f, x, y, comp, req); }
float *stbi_loadf_from_memory(stbi_uc const *b, int len, int *x, int *y, int *comp, int req)
{ return vmc_c_stbi_loadf_from_memory(b, len, x, y, comp, req); }
float *stbi_loadf_from_callbacks(stbi_io_callbacks const *cb, void *u, int *x, int *y, int *comp, int req)
{ return vmc_c_stbi_loadf_from_callbacks(cb, u, x, y, comp, req); }
float *stbi_loadf(char const *fn, int *x, int *y, int *comp, int req) { return vmc_c_stbi_loadf(fn, x, y, comp, req); }
float *stbi_loadf_from_file(FILE *f, int *x, int *y, int *comp, int req) { return vmc_c_stbi_loadf_from_file(f, x, y, comp, req); }
void stbi_hdr_to_ldr_gamma(float g) { vmc_c_stbi_hdr_to_ldr_gamma(g); }
void stbi_hdr_to_ldr_scale(float s) { vmc_c_stbi_hdr_to_ldr_scale(s); }
void stbi_ldr_to_hdr_gamma(float g) { vmc_c_stbi_ldr_to_hdr_gamma(g); }
void stbi_ldr_to_hdr_scale(float s) { vmc_c_stbi_ldr_to_hdr_scale(s); }
int stbi_is_hdr_from_callbacks(stbi_io_callbacks const *cb, void *u) { return vmc_c_stbi_is_hdr_from_callbacks(cb, u); }
int stbi_is_hdr_from_memory(stbi_uc const *b, int len) { return vmc_c_stbi_is_hdr_from_memory(b, len); }
int stbi_is_hdr(char const *fn) { return vmc_c_stbi_is_hdr(fn); }
int stbi_is_hdr_from_file(FILE *f) { return vmc_c_stbi_is_hdr_from_file(f); }
const char *stbi_failure_reason(void) { return vmc_c_stbi_failure_reason(); }
void stbi_image_free(void *p) { vmc_c_stbi_image_free(p); }
int stbi_is_16_bit_from_callbacks(stbi_io_callbacks const *cb, void *u) { return vmc_c_stbi_is_16_bit_from_callbacks(cb, u); }
int stbi_info(char const *fn, int *x, int *y, int *comp) { return vmc_c_stbi_info(fn, x, y, comp); }
int stbi_is_16_bit(char const *fn) { return vmc_c_stbi_is_16_bit(fn); }
int stbi_is_16_bit_from_file(FILE *f) { return vmc_c_stbi_is_16_bit_from_file(f); }
void stbi_set_unpremultiply_on_load(int v) { vmc_c_stbi_set_unpremultiply_on_load(v); }
void stbi_convert_iphone_png_to_rgb(int v) { vmc_c_stbi_convert_iphone_png_to_rgb(v); }
void stbi_set_flip_vertically_on_load(int v) { vmc_c_stbi_set_flip_vertically_on_load(v); }
void stbi_set_unpremultiply_on_load_thread(int v) { vmc_c_stbi_set_unpremultiply_on_load_thread(v); }
void stbi_convert_iphone_png_to_rgb_thread(int v) { vmc_c_stbi_convert_iphone_png_to_rgb_thread(v); }
void stbi_set_flip_vertically_on_load_thread(int v) { vmc_c_stbi_set_flip_vertically_on_load_thread(v); }

/* ---- the global flags: the C's own merge of the plain and _thread setters (:1122-1135, :5007-5031) ---- */
void vmc_flags(int *flip, int *unpremul, int *iphone)
{
    *flip = stbi__vertically_flip_on_load ? 1 : 0;
    *unpremul = stbi__unpremultiply_on_load ? 1 : 0;
    *iphone = stbi__de_iphone_flag ? 1 : 0;
}

/* ---- the one reason slot (the C's stbi__g_failure_reason, :966-981) ---- */
/* The port's reasons are Rust strings without a NUL: each distinct one is interned once here, so the pointer the
   slot holds stays valid for the process's life, as the C's literals do. */
#define VMC_REASONS 128
static char vmc_reason_text[VMC_REASONS][64];
static int vmc_reason_n;
void vmc_set_reason(const unsigned char *s, size_t n)
{
    char b[64];
    if (n > sizeof b - 1) n = sizeof b - 1;
    memcpy(b, s, n); b[n] = 0;
    for (int i = 0; i < vmc_reason_n; i++)
        if (!strcmp(vmc_reason_text[i], b)) { stbi__g_failure_reason = vmc_reason_text[i]; return; }
    if (vmc_reason_n == VMC_REASONS) { fprintf(stderr, "vmc shim: FAIL more than %d distinct port reasons\n", VMC_REASONS); abort(); }
    memcpy(vmc_reason_text[vmc_reason_n], b, n + 1);
    stbi__g_failure_reason = vmc_reason_text[vmc_reason_n++];
}
/* the C builds the unknown-chunk reason at run time in a static buffer (:5247-5253); the port's
   Reason::UnknownChunk carries the 4 type bytes */
void vmc_set_reason_chunk(const unsigned char t[4])
{
    static char invalid_chunk[] = "XXXX PNG chunk not known";
    invalid_chunk[0] = (char)t[0]; invalid_chunk[1] = (char)t[1]; invalid_chunk[2] = (char)t[2]; invalid_chunk[3] = (char)t[3];
    stbi__g_failure_reason = invalid_chunk;
}

/* ---- the chain's C context, recorded (b3 r2 step 1) ---- */
typedef struct { char t; int n; int got; unsigned char *bytes; } vmc_entry;      /* t: 'r' read, 's' skip, 'e' eof */
typedef struct {
    stbi__context s;
    stbi_io_callbacks user; void *user_data;
    vmc_entry *log; int nlog, cap;
    int c_png;      /* the C's PNG step's result: a counter only, never an answer */
    const char *png_reason;      /* the reason the C's PNG step set (NULL if none): compared with the core's NotPng
                                    only, never output (the reviewer, on the dev run's case 3102) */
} vmc_ctx;

static void vmc_log(vmc_ctx *c, char t, int n, int got, const char *data)
{
    if (c->nlog == c->cap) {
        c->cap = c->cap ? 2 * c->cap : 16;
        c->log = realloc(c->log, (size_t)c->cap * sizeof *c->log);
        if (!c->log) { fprintf(stderr, "vmc shim: FAIL out of memory recording\n"); abort(); }
    }
    vmc_entry *e = &c->log[c->nlog++];
    e->t = t; e->n = n; e->got = got; e->bytes = NULL;
    if (t == 'r' && got > 0) {
        e->bytes = malloc((size_t)got);
        if (!e->bytes) { fprintf(stderr, "vmc shim: FAIL out of memory recording\n"); abort(); }
        memcpy(e->bytes, data, (size_t)got);
    }
}
static int vmc_rec_read(void *u, char *data, int size)
{ vmc_ctx *c = u; int got = c->user.read(c->user_data, data, size); vmc_log(c, 'r', size, got, data); return got; }
static void vmc_rec_skip(void *u, int n) { vmc_ctx *c = u; c->user.skip(c->user_data, n); vmc_log(c, 's', n, 0, NULL); }
static int vmc_rec_eof(void *u) { vmc_ctx *c = u; int e = c->user.eof(c->user_data); vmc_log(c, 'e', 0, e, NULL); return e; }
static const stbi_io_callbacks vmc_rec_cbs = { vmc_rec_read, vmc_rec_skip, vmc_rec_eof };

static vmc_ctx *vmc_new(void)
{
    vmc_ctx *c = calloc(1, sizeof *c);
    if (!c) { fprintf(stderr, "vmc shim: FAIL out of memory\n"); abort(); }
    return c;
}
vmc_ctx *vmc_ctx_mem(const stbi_uc *b, int len) { vmc_ctx *c = vmc_new(); stbi__start_mem(&c->s, b, len); return c; }
vmc_ctx *vmc_ctx_cb(const stbi_io_callbacks *cb, void *u)
{ vmc_ctx *c = vmc_new(); c->user = *cb; c->user_data = u; stbi__start_callbacks(&c->s, (stbi_io_callbacks *)&vmc_rec_cbs, c); return c; }
/* FILE*: the C's own stdio callbacks (:850-875), which is all stbi__start_file is (:877-880), recorded */
vmc_ctx *vmc_ctx_file(FILE *f) { return vmc_ctx_cb(&stbi__stdio_callbacks, f); }
void vmc_ctx_free(vmc_ctx *c)
{
    if (!c) return;
    for (int i = 0; i < c->nlog; i++) free(c->log[i].bytes);
    free(c->log); free(c);
}
int vmc_ctx_reads(const vmc_ctx *c) { int n = 0; for (int i = 0; i < c->nlog; i++) n += c->log[i].t == 'r'; return n; }
int vmc_ctx_nlog(const vmc_ctx *c) { return c->nlog; }
/* entry i: its kind ('r', 's', 'e'), the requested size or skip count, the count returned (or the eof answer), and
   the bytes read; the Rust half's replay serves these in order */
void vmc_ctx_entry(const vmc_ctx *c, int i, char *t, int *n, int *got, const unsigned char **bytes)
{ const vmc_entry *e = &c->log[i]; *t = e->t; *n = e->n; *got = e->got; *bytes = e->bytes; }
int vmc_ctx_c_png(const vmc_ctx *c) { return c->c_png; }
const char *vmc_ctx_png_reason(const vmc_ctx *c) { return c->png_reason; }

/* ---- the chain's steps, in the C's order ---- */
/* info, step 1 (:7634-7636) */
int vmc_step_jpeg_info(vmc_ctx *c, int *x, int *y, int *comp) { return stbi__jpeg_info(&c->s, x, y, comp); }
/* info, step 2 (:7638-7640) and is_16, step 1 (:7676-7678): the C's PNG step for the context's state only. The
   result goes to c->c_png and nowhere else; the reason it may set is put back. */
void vmc_step_png_info_state(vmc_ctx *c)
{
    const char *saved = stbi__g_failure_reason;
    stbi__g_failure_reason = NULL;
    c->c_png = stbi__png_info(&c->s, NULL, NULL, NULL);
    c->png_reason = stbi__g_failure_reason;
    stbi__g_failure_reason = saved;
}
void vmc_step_png_is16_state(vmc_ctx *c)
{
    const char *saved = stbi__g_failure_reason;
    stbi__g_failure_reason = NULL;
    c->c_png = stbi__png_is16(&c->s);
    c->png_reason = stbi__g_failure_reason;
    stbi__g_failure_reason = saved;
}
/* info, the rest after PNG (:7642-7671) */
int vmc_step_info_rest(vmc_ctx *c, int *x, int *y, int *comp)
{
    stbi__context *s = &c->s;
    if (stbi__gif_info(s, x, y, comp))  return 1;
    if (stbi__bmp_info(s, x, y, comp))  return 1;
    if (stbi__psd_info(s, x, y, comp))  return 1;
    if (stbi__pic_info(s, x, y, comp))  return 1;
    if (stbi__pnm_info(s, x, y, comp))  return 1;
    if (stbi__hdr_info(s, x, y, comp))  return 1;
    if (stbi__tga_info(s, x, y, comp))  return 1;
    return stbi__err("unknown image type", "Image not of any known type, or corrupt");
}
/* is_16, the rest after PNG (:7680-7687) */
int vmc_step_is16_rest(vmc_ctx *c)
{
    stbi__context *s = &c->s;
    if (stbi__psd_is16(s))  return 1;
    if (stbi__pnm_is16(s))  return 1;
    return 0;
}

/* ---- the shim's events, on the child's stderr (the driver names them per case) ---- */
void vmc_event(const char *line, size_t n) { (void)!write(2, line, n); }
