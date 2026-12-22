# r5: when do stb_image (C) and a replacement give the SAME answer for one call? (Wopus, 2026-12-16; r5 2026-12-17)

stb_image plan step 3 (CEO files/06, "stb_image full translation - plan (2026-12-15)"; Lance's yes 2026-12-16T08:38Z,
relayed by the reviewer, for steps 3-4 after MS-V1 was graded).

**Written from the pinned C alone:** vendor-src/stb/stb_image.h, upstream 2c980bb, sha256
594c2fe35d49488b4382dbfaec8f98366defca819d916ac95becf3e75f4200b3, 7,988 lines. Its upstream tests/ folder is read as
data only.
- None of October's stb_image work was read: targets/stb_image/ (Rust, shim, harness, fuzz, corpus) and
  evidence/stb_image/.
- The project's standing equivalence target (CLAUDE.md) is named where §2 meets it, because it comes from October's
  findings. It is not taken from there: each point is argued from the C and is to be confirmed by this rule's own dev
  run.

It has the same shape as the cJSON and libinjection rules: one worker per side, the same driver, the same script, and
observation records compared under this rule. Anything not settled is **OPEN**, with a recommendation.

## 0. What is compared

- **43 public functions** (44 declared at :423-535; stbi_convert_wchar_to_utf8 exists only under STBI_WINDOWS_UTF8
  and is out of scope).
- **The families:**

  | family | functions |
  |---|---|
  | load, 8-bit | stbi_load_from_memory, _from_callbacks, stbi_load, stbi_load_from_file, stbi_load_gif_from_memory |
  | load, 16-bit | stbi_load_16_from_memory, _from_callbacks, stbi_load_16, stbi_load_from_file_16 |
  | load, float | stbi_loadf_from_memory, _from_callbacks, stbi_loadf, stbi_loadf_from_file |
  | probe | stbi_info*, stbi_is_16_bit*, stbi_is_hdr* (12 in all, by memory, callbacks, filename and FILE*) |
  | global state | stbi_set_flip_vertically_on_load, stbi_set_unpremultiply_on_load, stbi_convert_iphone_png_to_rgb, their _thread variants, stbi_hdr_to_ldr_gamma/_scale, stbi_ldr_to_hdr_gamma/_scale |
  | other | stbi_failure_reason, stbi_image_free |
  | zlib | stbi_zlib_decode_malloc_guesssize, _guesssize_headerflag, _malloc, _buffer, _noheader_malloc, _noheader_buffer |

- **The families are checked one at a time, as they are translated** (the plan's step 5): zlib + PNG, then JPEG, then
  GIF, BMP, TGA, PSD, HDR, PIC and PNM, then the shared API layer. A function whose format is not translated yet
  stays the C (the hybrid, as in BV1).

## 1. What each call's observation holds

One case is a script of steps; global state carries from step to step within a case (flip, unpremultiply, iphone,
the gamma and scale settings, the failure reason). Each case runs in a fresh forked child, as in BV1.

**The loaders** (8-bit, 16-bit and float; memory, callbacks, filename, FILE*):
- **ret:** NULL or not.
- **x, y, comp:** each output int is pre-filled with a sentinel. Recorded as written or not written, and the value if
  written. stb_image leaves them alone on some failures, and that is observable.
- **The pixels,** when ret is not NULL: exactly x × y × n elements, where n is req_comp, or comp when req_comp is 0.
  - 8-bit: the bytes.
  - 16-bit: the u16 values.
  - float: the bit patterns, compared exactly; see OPEN-P.
- **The failure reason,** when ret is NULL: the string stbi_failure_reason() returns right after the call, up to its
  NUL. The C keeps it in a thread-local static (:967-975). Under STBI_NO_FAILURE_STRINGS it is not compiled (:1090);
  "the C" here has the strings (§2).
- **GIF (stbi_load_gif_from_memory):** additionally z (the frame count) and the delays array, z ints, when ret is not
  NULL.
- **FILE* loaders:** additionally the file position after the call. The header documents it: "file pointer is left
  pointing immediately after image" (:429).
- **The callback loaders:** the decoded result is graded. The callback traffic (each read/skip/eof with its size, in
  order) is recorded, not graded. OPEN-I.

**The probes** (stbi_info*, stbi_is_16_bit*, stbi_is_hdr*): ret; x, y and comp as above; the FILE* position after
the call. **r5: after a failed stbi_info\* call (ret 0), also the failure reason,** as for a loader's NULL: the string
stbi_failure_reason() returns right after the call. The reason is graded after a failed loader **and** after a failed
info probe. stbi_is_16_bit* and stbi_is_hdr* record no reason of their own; what they leave in the thread-local reason
is observed, like any other state, by a later stbi_failure_reason step.
- **The C's probe order** (stated so a port's reason matches): stbi__info_main (:7632-7672) probes JPEG first
  (:7635), then PNG, GIF, BMP, PSD, PIC, PNM, HDR and TGA, and ends with "unknown image type" (:7671). It is not a
  one-way gate: each failed probe falls through to the next (unlike stbi__load_main's PNG test, :1147). So on a PNG,
  the JPEG probe sets "no SOI" first, even when the PNG probe then succeeds; a failed info on PNG-signature bytes
  always ends with "unknown image type", never the PNG parser's own reason. stbi__is_16_main (:7674-7688) probes PNG,
  PSD and PNM and returns 0 with no final error of its own.

**The zlib functions:**
- **ret:** NULL or not, or the int.
- **outlen:** written or not, and its value.
- **The output:** the bytes, ret's outlen bytes for the malloc forms, or the first `ret` bytes of the caller's buffer
  for the _buffer forms.
- For the _buffer forms, the caller's buffer is followed by guard bytes. Writing past olen is DIFFERENT.

**Allocation balance** (as the cJSON rule): the driver frees every returned pointer with stbi_image_free (loaders)
or free (zlib) at the end of the step that returned it. The live-block count at the case's end is graded: a block
still live on one side and not the other is DIFFERENT. Allocation counts and sizes are not compared (allocation
strategy).

**The global-state setters:** no observation of their own. Their effect shows in later steps.

**r3, pixels as a digest, and the first differing pixel.** The records carry the pixels as n plus a sha256, which is
enough for equality. On a DIFFERENT, the check re-runs that one case on both sides with the driver's dump mode, which
writes each digested buffer whole. It then reports the first differing element with its (x, y, channel). The dump
mode is never on in a graded run.

## 2. "The C": one fixed build (the plan's decision 3; OPEN-B)

The C build is fixed in the rule, argued from the C:
- **STBI_NO_SIMD.** :271-275 say the SSE2/NEON paths are taken by build flag, and the SIMD IDCT and colour conversion
  are separate code from the scalar paths. They must not both count as "the C". The scalar path is the one every
  platform has, and the one a safe Rust port follows.
- **-fwrapv.** The C does signed arithmetic that can overflow on hostile input (for example the IDCT's int sums). With
  -fwrapv the overflow wraps, so there is one defined answer to compare against. Without it, the C's answer is
  whatever the optimiser makes of it. A case where UBSan still reports in the C is OUT_OF_DOMAIN (§4).
- **A zero-initialised heap and stack** (STBI_MALLOC as calloc, -ftrivial-auto-var-init=zero). If a C path reads
  memory it never wrote, its answer depends on garbage. Zeroing makes the C deterministic.
  - A second "pattern" build of the C covers both halves: STBI_MALLOC fills each new block with a fixed non-zero
    pattern instead of calloc's zeros, and the stack uses -ftrivial-auto-var-init=pattern.
  - Each case whose answer changes between the two builds is OUT_OF_DOMAIN, with the reason "the C reads
    uninitialised memory", on the heap or on the stack. The dev run counts them.
  - **r4, the palette class is graded against the zero build** (Lance's answer to card stb-palette, 2026-12-16):
    - a flagged case whose payload is a PNG of colour type 3 whose PLTE holds fewer than 2^depth entries (so its
      pixels can index entries PLTE never wrote; the C's stack `palette[1024]`, :5080) is graded, not OUT_OF_DOMAIN;
    - the C's answer for it is the zero build's;
    - such cases are counted and reported on their own line;
    - every other flagged case stays OUT_OF_DOMAIN.
    - The reason: left out, this class is an ungraded hole where a port could do anything; a safe Rust port's natural
      answer (a zeroed palette) matches the zero build.
  - **r3, realloc'd memory:** both builds define STBI_REALLOC_SIZED, so the grown part of a block gets the same fill as
    a new one: zeros in the zero build, the pattern in the pattern build. Uninitialised reads of realloc'd memory are
    then caught too. The C reallocs in four places: :4286, :5191, :6994 and :7003.
- **STBI_ASSERT active** (no NDEBUG). An assertion failure is a C crash, so OUT_OF_DOMAIN. Asserts guard internal
  states and req_comp ∈ [1, 4] at :1761/:1818.
- **The defaults otherwise:** STBI_MAX_DIMENSIONS = 1 << 24 (:796), failure strings compiled in (no
  STBI_FAILURE_USERMSG), every format compiled in, stdio on.
- **Compiler and flags pinned in the record:** clang -O2 plus the above. **OPEN-B:** whether -O2 or -O0 is "the C".
  Recommendation: -O2, with one dev-run comparison between -O2 and -O0 on the corpus; any case that differs is
  reported.

The project's standing target in CLAUDE.md, from October's findings, is close to this build. This section takes
none of its reasons from there, and the dev run confirms each point on the C itself.

## 3. Input domain

- **Buffers:** any bytes, len ≥ 0. len < 0 is outside the domain.
- **req_comp ∈ {0, 1, 2, 3, 4}.** Anything else asserts in the C, so it is not generated.
- **Pointers:** the out-params are non-NULL. NULL out-params are in the domain only where every format's path for that
  function checks them (some info paths do, e.g. :4062, :5316); which those are is listed per function in the
  generator plan after reading each path (OPEN-U).
- **zlib initial_size ≥ 1 (r3).** stbi_zlib_decode_malloc_guesssize with initial_size 0 and a non-empty output
  never returns: stbi__zexpand doubles a limit of 0 forever (:4282-4284). That is a C hang, so outside the domain, as
  req_comp 5 is. The reason: the C never returns (an upstream infinite loop), not a port question. It is
  documented here, not dropped, and it is a possible upstream report (Lance's call; we don't contact stb). initial_size −1 is inside the domain: the malloc fails and the call returns NULL. Found by the first
  generated scripts.
- **Images up to an output cap** (OPEN-C: proposal 64 MiB decoded). Inputs whose header asks for more are generated,
  because the C's own size checks ("too large", and "outofmem" from its own arithmetic, e.g. stbi__zexpand's
  UINT_MAX checks :4281 and :4283, and stbi__mad3sizes_valid :1031) are behaviour and are graded; the port mirrors
  them, in the C's order, before it allocates. **r5: a case where the C's allocator returns NULL** (STBI_MALLOC,
  calloc or STBI_REALLOC_SIZED returning NULL, e.g. :4288: the box's memory limit or the host refused the request)
  **is OUT_OF_DOMAIN**, with the reason "the C's allocator returned NULL". The driver counts, per case, the NULL
  returns of the library's own allocations between the case's start and end, and records the count in `<end>`
  (`alloc_null`); a NULL in the driver's own bookkeeping never counts. A port allocation that fails where the C's did
  not, so that the port fails where the C returned, is DIFFERENT. Allocation sizes and order are not part of the
  contract (§1).
- **Files:** the filename and FILE* variants read a file the driver wrote from the case's bytes, in the case's own
  directory.

## 4. Verdicts (as the cJSON rule)

- **SAME:** every graded field equal.
- **DIFFERENT:** the first differing field.
- **OUT_OF_DOMAIN:** the C crashed, timed out, asserted, tripped ASan or UBSan, (§2) read uninitialised memory,
  except the palette class (§2, r4), which is graded against the zero build, or (§3, r5) the C's allocator returned
  NULL. Counted, not graded.
- **INCONCLUSIVE:** a fault of the checker. It is never a PASS.

The port crashing, timing out or panicking where the C returned is DIFFERENT. Timeouts are O1/A3's,
max(10 × the C's time, 1 s) per case, and every worker run gets them, ASan and corpus passes included (the RT7 7.37
lesson).

## 5. Inputs (the generator plan, outline; a separate file at r1 of the plan)

- **The corpus, pinned:**
  - upstream's tests/pngsuite (PNG, with the 16-bit, corrupt and iphone sets) and tests/pbm (PNM);
  - from vendor-src/stb at 2c980bb, by SHA256SUMS.
  - Upstream has no JPEG, GIF, BMP, TGA, PSD, HDR or PIC test images. **OPEN-K:** a corpus for those formats.
    Recommendation:
    - images written by stb_image_write.h from the same pinned commit (BMP, TGA, HDR, JPEG and PNG writers). Its JPEG
      writer is baseline only: stb_image_write.h:111 says "JPEG baseline (no JPEG progressive)". So progressive JPEG,
      and GIF, PSD and PIC, rely on the generator and the public set;
    - plus a public image set fetched once and pinned by sha256, on Lance's card, since it is network use. The
      candidates for the card are below. The licence facts are [memory] and must be read from each set's LICENSE file
      at fetch time, before anything is pinned;
    - and October's corpus is not used.
  - **The candidate public sets for the card (OPEN-K):**
    1. **libjpeg-turbo's testimages/ directory** (JPEG baseline and progressive, plus a few BMP and PPM files). It is
       small, a few MB [memory]. Its licence is libjpeg-turbo's own, IJG plus modified-BSD [memory]. Plan: fetch the
       directory at one tagged commit, record the commit and a SHA256SUMS of every file, and pin both. Note: October's
       corpus also drew on libjpeg-turbo images (DEVLOG D3 says so). A fresh fetch at a named commit is not October's
       copy, but Lance should know about the overlap.
    2. **Google's imagetestsuite** (JPEG, PNG and GIF, many of them broken on purpose), tens of MB [memory]. Its licence
       is Apache 2.0 for the suite [memory], with each image's own terms to be read. Plan: as for (1). It is the main
       candidate for GIF.
    - Neither covers PSD, PIC or HDR well [memory]. Those rely on the generator, and on stb_image_write for HDR.
- **Generated, structure-aware, per format, from the C's parsers:**
  - **PNG/zlib:** chunk sequences; every filter type; every colour type and bit depth; interlaced and not; stored,
    fixed and dynamic Huffman blocks; Adler and CRC right and wrong.
  - **JPEG:** baseline and progressive; every sampling factor the C supports; restart markers; truncation at each
    marker.
  - **GIF, BMP, TGA, PSD, HDR, PIC, PNM:** header fields at and around each limit the C checks; RLE paths; palette
    sizes; truncation.
  - **Across formats:** every req_comp; the flip and unpremultiply flags on and off; the gamma and scale setters;
    every loader variant on the same bytes.
  - **Bytes:** truncations and flips of corpus files.
- The freeze is as in BV1: frozen before any blind plant, with changes through the reviewer only.

## 6. Mutation testing, coverage, fuzzing (each family)

- **Coverage:** llvm-cov over the Rust core. Every region is reached or listed with a reason (BV1.16). gcov over the
  C is recorded.
- **Mutation:** cargo-mutants on the family's code, with the check at a fixed seed as the test command (as MS-V1 did).
- **Fuzzing:** per format, both sides, differential: a cargo-fuzz or libFuzzer target that feeds both and compares
  under this rule. Its findings become corpus entries.

## 7. OPEN items

| # | question | recommendation |
|---|---|---|
| B | which C build counts as "the C" (-O2 or -O0; the flags of §2) | §2's build at -O2; one -O2/-O0 comparison in the dev run |
| P | float outputs: bit-exact? HDR→LDR and LDR→HDR use the C's pow (libm) | bit-exact under std is a hypothesis, and the dev run tests it. Rust's powf normally reaches the system libm, but constant folding or another libm could change the last bit. The dev run compares the float paths of the C and a reference Rust call of the same libm on the corpus, and reports any bit that differs. Under no_std (plan decision 2), the float paths stay out of no_std until a rule for them is written; or a tolerance, which I advise against |
| I | the callback traffic: graded or recorded | recorded. Graded: the decoded result, and the FILE* position |
| C | the output cap | 64 MiB decoded, from the dev run |
| K | the corpus for non-PNG/PNM formats | stb_image_write output from the pinned commit, plus one pinned public set on Lance's card |
| U | NULL out-params | allowed only where every format's path null-checks them, listed per function |
| T | the _thread setters and real threads | single-threaded in v1 (the _thread variants compared as setters); threads later |
| N | no_std | the plan's decision 2, for Lance: the core no_std (core + alloc), except OPEN-P's float paths |

## r2 changes (Wopus, 2026-12-16, on the reviewer's review of r1)

1. §2: the pattern build covers both halves: the heap (STBI_MALLOC with a pattern fill) and the stack
   (-ftrivial-auto-var-init=pattern).
2. §5, OPEN-K: two candidate public sets for Lance's card, each with its size, its licence (marked [memory], to be read
   from the LICENSE file at fetch time) and a sha256 plan. stb_image_write's JPEG writer is baseline only, quoted from
   its header (:111), so progressive JPEG relies on the generator and the public set.
3. OPEN-P: bit-exactness under std is a hypothesis the dev run tests, not an assumption.

## r3 changes (Wopus, 2026-12-16, on the reviewer's review of the driver)

1. §2: STBI_REALLOC_SIZED fills the grown part of a realloc'd block in both builds (zeros or the pattern).
2. §1: pixels are graded through n plus a sha256. On a DIFFERENT, a re-run of that case with the dump mode shows the
   first differing pixel.
3. §3: zlib initial_size ≥ 1. 0 makes the C loop forever (:4282-4284), and the first generated scripts found it.

## r4 changes (Lance's answers on the stb_image pre-registration card, 2026-12-16T19:22:58Z)

1. §2 and §4: the palette uninitialised-read class (colour type 3, PLTE shorter than 2^depth) is graded against the zero
   build (card stb-palette). Other uninitialised-read cases stay OUT_OF_DOMAIN.
2. OPEN-B (card stb-o2): -O2 is "the C", with one -O0 comparison in the dev run.
3. OPEN-K (card stb-imageset): one public set, imagetestsuite first, fetched once, with its licence read from its
   LICENSE file and pinned by SHA256SUMS. The fetch, its URL and commit are logged.
4. OPEN-N (card stb-nostd): the core is no_std (core + alloc) from day one. The HDR and linear float paths stay
   outside it until OPEN-P is shown bit-exact.

## r5 changes (2026-12-17; DECISIONS #235; the reviewer's ruling on item 1, Lance's yes on card d-2026-12-17-stb-allocnull at 2026-12-17T08:05:06Z on item 2; draft build/review/STB_compare_rule_DRAFT_r5.md)

1. §1: the failure reason is graded after a failed stbi_info* probe as after a failed loader. The driver already
   records it (driver.c:393), so this is a text clarification; the C's probe order (:7632-7672) is stated. Found by
   Fopus's review (F5).
2. §3 and §4: the C's own size checks stay graded; a case where the C's allocator returns NULL is OUT_OF_DOMAIN,
   marked by a per-case count the driver records (alloc_null). A port allocation failing where the C's did not is
   DIFFERENT. Allocation sizes and order stay outside the contract. Found by Sopus's design review (OPEN-ALLOCBOX) and
   Fopus's (Q3).

## r5 erratum E1: only a request the box could grant counts (2026-12-17; the reviewer's ruling, an erratum note under DECISIONS #235, before r5's code)

- **Corrected:** §3's r5 sentence on the C's allocator. As first written it made **every** allocator NULL
  OUT_OF_DOMAIN, which contradicts §3's own bullet that `initial_size` −1 is inside the domain ("the malloc fails and
  the call returns NULL"). Found by the first run of r5's code: generated seed 11, case 128,
  `stbi_zlib_decode_malloc_guesssize B9 I-1`, where the C asks malloc for (size_t)−1.
- **The rule:** a NULL from the library's malloc, calloc or realloc counts as `alloc_null` (so OUT_OF_DOMAIN, "the C's
  allocator returned NULL") **only for a request of at most PTRDIFF_MAX bytes**. A larger request, or a calloc whose
  count × size overflows, is refused the same way on every machine. That is the C's own deterministic answer, a size
  check in effect, and it stays graded (§3's `initial_size` −1 bullet stands).
- **The basis:**
  - glibc refuses such a request outright. Measured inside the box with the worker limits, glibc 2.44 (read in the box
    with gnu_get_libc_version): malloc(PTRDIFF_MAX + 1) returns NULL with ENOMEM in 331 ns, too fast to be an OS
    request; malloc(SIZE_MAX) and calloc(SIZE_MAX / 2, 4) also return NULL with ENOMEM. That glibc checks the size
    against PTRDIFF_MAX before asking the OS is [memory]; the measurement is what the rule rests on.
  - Rust's allocation APIs refuse at the same wall: `TryReserveErrorKind::CapacityOverflow` is "the computed capacity
    exceeding the collection's maximum (usually isize::MAX bytes)" [fetched:
    https://doc.rust-lang.org/stable/std/collections/enum.TryReserveErrorKind.html]. So the port meets the same limit.
- **Why it isn't a new question for the operator** (the reviewer): card d-2026-12-17-stb-allocnull asked about the C's
  memory request being refused by the machine, and kept the C's own size checks graded. A request no machine grants
  is that second kind.

## r5 erratum E2: a C leak on an error path is recorded, not graded (2026-12-18; DECISIONS #260; Lance's yes on card d-2026-12-18-stb-c-leak-rule, 2026-12-18T09:01:01Z, on the reviewer's recommendation)

- **The case that raised it:** dev run a4 (generator r3), seed 6287743018624415385 case 6166.
  - stbi_load_16_from_memory on a 32768 x 32768 grey depth-1 PNG. Both sides return NULL with "outofmem" and the same
    x, y and comp.
  - At `<end>`, live_blocks is C 1 and port 0.
  - The C's stbi__convert_8_to_16 (:1209-1213) computes `img_len*2` in a signed int (2^31, which wraps under -fwrapv to
    a request over PTRDIFF_MAX). That request is refused and not counted as alloc_null (erratum E1). The C then returns
    without freeing its decoded image, so it leaks.
  - The port reports the same failure and frees.
- **The rule, mechanical and one-directional:**
  - It applies to a case whose only difference is `<end>`'s live_blocks (records.compare_case's first divergence is
    there, so every earlier step was SAME), and which holds a call that failed on both sides with the same ret and
    reason (a step recording a failure reason).
  - In such a case, the port's live_blocks below the C's (the port frees what the C leaks) is a recorded divergence,
    "C leak on an error path": the case is graded SAME, and listed with its counts on its own report line.
  - The port above the C stays DIFFERENT.
  - A live_blocks difference with no failed call stays DIFFERENT.
- **Where:** check_stb.leak_rule, applied in stb's comparison path (the check, and S-D's compare-only child), after
  records.compare_case. records.py, reduce.py and libinjection's path are unchanged.
- **Tests:** tests/test_stb_floors.LeakRule:
  - C 1 / port 0 after a failure: recorded and SAME;
  - C 0 / port 1: DIFFERENT;
  - a success with a leak difference: DIFFERENT;
  - another difference: untouched;
  - the shared compare_case: unchanged.
