/* verimun-check's stb_image "C" (DRAFT, not frozen): the one fixed build that counts as the C, per the compare rule's
 * section 2 (build/review/STB_compare_rule_DRAFT_r2.md, written from the pinned stb_image.h alone).
 *
 * Build: clang -std=gnu11 -O2 -fwrapv -ftrivial-auto-var-init=zero -I<stb dir> -c stb_impl.c
 *        and, for the second "pattern" build (rule 2: the C reads uninitialised memory):
 *        clang ... -ftrivial-auto-var-init=pattern -DVMC_PATTERN -c stb_impl.c
 * Asserts stay on (no NDEBUG): an assertion failure is a C crash, so OUT_OF_DOMAIN.
 */
#include <stdlib.h>
#include <string.h>

#define STBI_NO_SIMD
#ifdef VMC_PATTERN
/* a fixed non-zero fill for new blocks, so a read of never-written heap shows as a changed answer */
static void *vmc_pattern_malloc(size_t n) { void *p = malloc(n); if (p) memset(p, 0xA5, n); return p; }
#define STBI_MALLOC(sz)       vmc_pattern_malloc(sz)
#else
#define STBI_MALLOC(sz)       calloc(1, (sz))
#endif
/* the grown part of a realloc'd block gets the same fill as a new block (the reviewer, rule r3): zeros in the zero
   build, the pattern in the pattern build, so both builds define realloc'd memory the same way */
#ifdef VMC_PATTERN
#define VMC_FILL 0xA5
#else
#define VMC_FILL 0x00
#endif
static void *vmc_realloc_sized(void *p, size_t oldsz, size_t newsz) {
    unsigned char *q = realloc(p, newsz);
    if (q && newsz > oldsz) memset(q + oldsz, VMC_FILL, newsz - oldsz);
    return q;
}
#define STBI_REALLOC(p, nsz)               realloc((p), (nsz))
#define STBI_REALLOC_SIZED(p, oldsz, nsz)  vmc_realloc_sized((p), (oldsz), (nsz))
#define STBI_FREE(p)                       free(p)

#define STB_IMAGE_IMPLEMENTATION
#include "stb_image.h"
