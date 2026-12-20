stb_image zlib + PNG: the port's check, the bundle

What this is: a Rust translation (the port crate, rust/port/core) of the zlib and PNG decoders of stb_image.h,
upstream commit 2c980bb (the C in c/), behind the C ABI shim in rust/shim, and the record of one run of the
check that compares the two. It is not upstream's work, not endorsed by upstream, and is not to be sent to
upstream. The C's LICENSE (c/LICENSE) offers it under the MIT licence or the Unlicense, at your choice;
c/stb-2c980bb.tar.gz also carries upstream's .NO_AI notes, which are about contributions to upstream.

The verdict, copied from result/criteria.txt:
  VERDICT: PASSED — every control as specified, every graded criterion (STB.1-7, STB.11) passed; STB.8 recorded; STB.9 and STB.10 are the reviewer's

Each criterion (its line in result/criteria.txt up to its status; the full lines are in result/VERDICT.txt):
  STB.1 the check, run of record: PASSED
  STB.2 coverage (S-C, the list): PASSED
  STB.3 ASan/UBSan pass (S-B): PASSED
  STB.4 the blind plant: PASSED
  STB.5 safe Rust: PASSED
  STB.6 interop: PASSED
  STB.7 fuzzing: PASSED
  STB.8 mutation sample: recorded, not graded
  STB.9 (the reviewer's text): copied
  STB.10 (the reviewer's text): copied
  STB.11 the RESULT line's elements: PASSED
STB.9 and STB.10 are the reviewer's records of the check's cost and of its isolation, in STB9_STB10.md. It is
  withheld from this bundle in both places it would be (record/STB9_STB10.md and
  run/stb9_stb10/STB9_STB10.md): it is our internal record of cost and isolation, and it names people, the
  spend and a working directory. Its sha256, 612ea678e401b12d09592a610e596ae606de8e52a3818c667ad76e189552276f,
  is listed in run/SHA256SUMS, record/STB9_STB10.sha256 and PROVENANCE.txt; verify_bundle.sh accepts that one
  file as absent, and no other. It is not graded.

What the check does not cover, in its own words (the RESULT line in run/honest/out.txt):
- inputs other than the check's generated inputs (the zlib and PNG family) and the pinned upstream test images
- the formats outside zlib and PNG
- threads (the _thread setters are compared as setters)
- the SIMD paths (the C is built without them)
- platforms other than x86-64 Linux
- builds of the C other than the check's fixed zero and pattern builds
- behaviour inside the OUT_OF_DOMAIN classes (the C reads uninitialised memory, the C's allocator returned
    NULL, the C did not return)
- the port's behaviour when its allocator refuses (not exercised; such cases are OUT_OF_DOMAIN, as the C's
    allocator would return NULL too)
- the port side's own allocation failure (the shim returns NULL with no reason set; only when malloc fails)
- a read callback that returns a negative count (the C uses it, which is undefined behaviour; the generator
    never produces one)
- stbi_zlib_decode_buffer and stbi_zlib_decode_noheader_buffer with a NULL output and a positive length (the C
    writes through NULL)
- stbi_zlib_decode_malloc_guesssize and stbi_zlib_decode_malloc_guesssize_headerflag with initial_size 0 on a
    stream with output (the C loops forever)
- a req_comp outside 0 to 4 (excluded by the pre-registered compare rule r5, rule 3)
- memory errors inside the port's Rust core (the sanitizer pass and the fuzzing instrument the C halves; the
    Rust is linked without sanitizers)
- regions inside the core's given region (excluded by its markers) and regions on the port's unreachable list
    (each listed with its reason)
- secrecy of the corpus (the upstream test images are public; the seeds drawn at each run are the blind part)
- address-dependent behaviour (seen only by chance)
- compiler soundness
- performance

- The one FAIL line that is not a control's expected result: run/fuzz/out.txt holds a 'RESULT: FAIL' line. It
  is the fuzzing judge's own check over its few flagged inputs, a case set too small for the check's floors,
  so a floor fails there. STB.7 is graded on the 'S-E JUDGEMENT' and 'STB.7 FUZZ' lines of that file, not on
  that RESULT line.
- Every file under run/, and result/criteria.txt, is the run's file byte for byte. 28 files carry the build
  machine's paths (27 of the run's and result/VERDICT.txt, whose lines are criteria.txt's); PROVENANCE.txt
  marks each.

Before you rely on it:

- The fingerprint is what this bundle rests on. You cannot re-run the check: it needs our toolchain and the
  check itself, which are not shipped. verify_bundle.sh shows only that the bundle's files agree with one
  another and with the fingerprint we sent you separately.
- The given region, rust/port/core/src/lib.rs lines 48-1248 (its 'BEGIN GIVEN' line to its 'END GIVEN' line),
  is ours: our scaffold (an allocator and the harness's wire module), given to the translator and fixed by its
  sha256. It is not the translation, and it is excluded from the coverage criterion, whose regions are those
  outside it.
- These were set while we developed the check on this same port, before the check was frozen for this run: the
  coverage targets, the input generator, the 164-entry list of regions the check treats as unreachable
  (record/stb_zlib_png_core_unreachable.tsv, each entry with its reason in its last column),
  COV_TIMEOUT_FACTOR = 10 (the coverage pass's per-case time budget, our decision #263) and the given region's
  allocation fix (our decision #262). A check tuned on the port it then grades is weaker evidence than one
  fixed in advance.
- Mopus and Fopus, in comments and logs, are the names of our internal reviewers and builders. They are in
  files the run pinned, so they are left as they are: rust/port/core/src/lib.rs has them on 25 lines, 19
  inside the given region and 6 outside it, at lines 39, 3055, 3065, 3092, 3145 and 3174; core.tar holds the
  same lib.rs; run/sd/mutants_kept.json has 82 occurrences on 56 lines.
- The shim (rust/shim) is the check's code, not the port's: a hybrid of Rust and C. Its Rust half (src/lib.rs)
  puts the port's core behind stb_image's C ABI for the functions the port provides. Its C half (c_fallback.c,
  which includes stb_impl.c, the check's fixed build of the C) is the pinned C, with its public names renamed,
  for every other function and for the formats the port does not translate. Where it cannot reproduce the C
  exactly it fails closed: it prints 'vmc shim: FAIL' and aborts, at c_fallback.c lines 165, 194, 200 and 213
  and src/lib.rs line 100.
- The headers of record/stb_zlib_png_core_unreachable.tsv, rust/shim/Cargo.toml, rust/shim/c_fallback.c,
  rust/shim/src/lib.rs and rust/shim/stb_impl.c say DRAFT, and record/stb_zlib_png_core_unreachable.tsv,
  rust/shim/c_fallback.c, rust/shim/src/lib.rs and rust/shim/stb_impl.c cite our internal review notes under
  build/review/, which are not shipped. They are shipped as the run checked them.
- Our files cite internal notes by file name; none of them is shipped:
  record/stb_zlib_png_core_unreachable.tsv cites STB_unreachable_triage_DRAFT.md (line 3);
  rust/port/core/src/lib.rs cites BENCHMARK.md (line 3), DESIGN.md (on 52 lines) and
  REVIEW_stb_sg_family_fixes2_2026-12-17_fopus.md (lines 422 and 3055); rust/shim/src/lib.rs cites
  STB_zlib_png_texts_b3_r2_DRAFT.md (line 2) and STB_zlib_png_texts_b_SD_SE_DRAFT.md (line 2);
  rust/shim/stb_impl.c cites STB_compare_rule_DRAFT_r2.md (line 2). record/stb_zlib_png_core_unreachable.tsv
  line 2 names an internal working directory, build/stb_dev_2026-12-18/a4_work.
- The bundle states no licence for rust/port/core: its Cargo.toml names none and no LICENSE ships with it. The
  run's record names clang version 23.1.5 and no Rust toolchain version.

How to check the bundle, before you run anything from it, with your own tools. Copy it to a local disk and,
in the bundle's directory, in a POSIX shell with GNU coreutils (sha256sum -c --quiet is GNU's):
  1. sha256sum MANIFEST.sha256        must print the fingerprint we sent you separately;
  2. sha256sum -c --quiet MANIFEST.sha256        must print nothing;
  3. grep -n '^\\' MANIFEST.sha256        must print nothing;
  4. f=$(mktemp); l=$(mktemp); find . ! -type d ! -path ./MANIFEST.sha256 | sed 's|^\./||' | LC_ALL=C sort > "$f";
     cut -c67- MANIFEST.sha256 | LC_ALL=C sort > "$l"; LC_ALL=C comm -23 "$f" "$l"; rm -f "$f" "$l"
     must print nothing (it lists anything in the bundle the manifest does not name).
Then sh verify_bundle.sh --expect <fingerprint> rechecks the pins between the files (V1-V9). It is itself in
the bundle, so it cannot vouch for itself: the four steps above come first. It never builds or runs bundle
code. It cannot recheck that the port matches the C (that needs our toolchain and the check itself, which are
not shipped), nor the coverage, sanitizer, fuzzing and mutation results: those are the run's logs, and it
shows only that they are the run's.
Optional, and it runs bundle code: cargo build --offline in rust/port/core builds the core, and in rust/shim
it builds the shim's Rust half, which finds the core at ../port/core as shipped. The shim's C half is not
built by cargo; c_fallback.c includes stb_impl.c beside it, which includes stb_image.h from the C in c/.
