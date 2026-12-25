# Verimun showcase

Check a C-to-Rust translation yourself, on your own machine, without having to trust whoever translated it.

It holds two translations:
- **cJSON, to rerun yourself:** verimun-check, a checker you run on your own machine (Apache-2.0); the safe Rust core
  of one translation of cJSON 1.7.19's parsing and lookup functions; and cJSON 1.7.19's own source as a stand-in for
  your C (MIT).
- **stb_image's zlib and PNG decoders, as a client bundle:** the Rust translation behind a C interface, the record
  of the run that checked it against stb_image's C (Rust: MIT), and the stb_image check, so you can rerun it. See
  stb_image bundle below.

**More bundles are coming.** We'll add other C libraries here as we check them.

## Before you start: what to install

These steps are for a stock Ubuntu 24.04 machine on x86-64, run in this order. Other Linux systems need the same
tools; the preflight (step 4) names any that are missing.

1. The system packages:

   ```
   sudo apt update
   sudo apt install -y git curl ca-certificates python3 bubblewrap util-linux binutils gcc clang libclang-rt-18-dev llvm
   ```

   clang, libclang-rt-18-dev and llvm are for the coverage builds: clang 18, its profile runtime
   (libclang_rt.profile), and LLVM 18's llvm-profdata and llvm-cov to read what it writes.

2. Rust, from rustup, with its llvm-tools component (the llvm-profdata and llvm-cov that match rustc's own LLVM, which
   is newer than Ubuntu's LLVM 18):

   ```
   curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
   . "$HOME/.cargo/env"
   rustup component add llvm-tools
   ```

3. This repository:

   ```
   git clone https://github.com/Rusty0124/verimun-showcase
   cd verimun-showcase
   ```

4. The preflight. It checks every tool and version the check needs and prints the command that installs each one
   that is missing. It changes nothing.

   ```
   tools/preflight.sh
   ```

   It should end with "every tool the check needs is here". check-sample.sh and break-it.sh run the preflight first
   too. When a tool is missing they stop with exit 4 and say "environment problem, not a result".

   **On stock Ubuntu 24.04 the box may not start.** Ubuntu 23.10 and later restrict unprivileged user namespaces
   through AppArmor (`kernel.apparmor_restrict_unprivileged_userns=1`), and bwrap needs one. The preflight then says
   "MISSING a box starts" and names the setting. To lift the restriction until the next reboot:

   ```
   sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0
   ```

   To allow it for bwrap alone and keep it across reboots, give bwrap an AppArmor profile instead:

   ```
   printf 'abi <abi/4.0>,\ninclude <tunables/global>\nprofile bwrap /usr/bin/bwrap flags=(unconfined) {\n  userns,\n}\n' \
     | sudo tee /etc/apparmor.d/bwrap
   sudo apparmor_parser -r /etc/apparmor.d/bwrap
   ```

   Either way, run `tools/preflight.sh` again.

verimun-check finds rustc on your PATH or in ~/.cargo/bin. Each box gets that toolchain's own bin directory,
read-only, and nothing else of your home directory.

## Rerun it yourself

```
./check-sample.sh
```

It runs verimun-check on the sample core against the C in sample/your-c/, and prints a RESULT
line. It exits 0 only on RESULT: PASS. RESULT: NOT GRADED (exit 3) means the port would have passed, but some of the check's floors
(minimum cases, coverage lists, corpus, time budget) were off. The sample's own command sets them all, so it never gives
that.

**What it needs:** Linux on x86-64, Python 3 (standard library only), bwrap (bubblewrap), gcc, clang with its profile
runtime and LLVM tools of the same version, and a Rust toolchain (cargo and rustc) with llvm-tools of rustc's LLVM
(see Before you start). It uses no network. It also needs prlimit (from util-linux, under /usr) and unprivileged user namespaces. Every
box the check starts drops all capabilities and runs under limits on memory, processes, file size and CPU time. It
needs about 10 GB of memory and at least 9 GB of free space for temporary files (the check asks for 8.2 GB before it starts); set TMPDIR to a folder on disk if /tmp
is a RAM disk. On our machine it took 32 minutes on 12 CPU threads and 36 on 4, so per-core speed matters more than
core count.

**How long:** about 30 minutes on an idle 12-CPU desktop, longer on smaller or busy machines. The sample command
allows 120 minutes; going over counts as a FAIL. (Our own evaluation used 45 minutes on this machine.)

**What it does:**
- It builds your C and the port's safe Rust core.
- It runs both on about 15,000 inputs it generates itself, plus the JSONTestSuite parsing files.
- It compares what they do, call by call, under a written rule (verimun-check/spec/cjson_compare_rule_r2.md).
- From a translation bundle it reads only rust/core/src and, if present, the API description
  (harness/description/api.toml). It never runs the bundle's own scripts, harness, tests or verifier, and it takes no
  environment from them.
- The sample here is the core alone, without an API description. So check B4, which compares the bundle's API
  description with your header, has nothing to compare on the sample, and the log says so. On a full bundle it runs.

The full command, in check-sample.sh, is:

```
python3 -I verimun-check/bin/verimun-check check --bundle sample/cjson-core --c sample/your-c \
  --n-seeds 5 --cases 3000 --n-min 600 --corpus verimun-check/corpora/jsontestsuite/test_parsing \
  --unreachable lists/cjson_core_unreachable.tsv --c-unreachable lists/cjson_c_unreachable.tsv --c-file-min 85 \
  --observation lists/cjson_observation.tsv --unobserved lists/cjson_core_unobserved.tsv --budget-min 120 \
  --expect cJSON_GetArrayItem cJSON_GetArraySize … cJSON_Version      (23 functions; see check-sample.sh)
```

Here `--expect` takes **function names**: the C functions the seller says it translated, each of which must be claimed.

**Use your own C, not ours.** sample/your-c/ is a convenience copy. Get cJSON 1.7.19 from its upstream release
yourself and compare:
- cJSON.c: sha256 `298581a04a36c0165da4b0aade235c23088cb2faa58651d720ea2f3706ed0b0d`
- cJSON.h: sha256 `25b0145150d500498e4d209cec69c18c42cf818bffcc54690be3b895a2a16dee`

Then run `./check-sample.sh --c <your dir>`. The lists in lists/ are keyed to exactly these two files.

## Break it yourself

```
./break-it.sh
```

It copies the sample's Rust core to a temporary directory, changes one line in the copy, and runs verimun-check on the
broken copy. The changed line flips the sign of a number's exponent, so the port reads "1e-2" as 100 and "1e+2" as
0.01. It is the same bug as the planted-bug run on our website.

This is a **short demo run, not a full check**: one fixed seed of 1,000 generated cases plus the JSONTestSuite files.
It takes about 3 minutes on an idle 12-CPU desktop. It never changes this repository's files, and it removes its
temporary directory when it ends, also on Ctrl-C. It exits 0 when the check catches the bug, and 1 when the check
ran to a result and missed it. If a tool is missing, or the check can't build or run, it exits 4 and says
"environment problem, not a result": that says nothing about the bug.

What you should see (from our run, with paths shortened):

```
Planted in the copy's rust/core/src/lib.rs, line 354 (parse_number):
  before: en = s[k] == b'-';
  after:  en = s[k] == b'+';      // PLANTED: the exponent's sign inverted
...
seed 2904216259599848219: 1000 cases: SAME 655, DIFFERENT 345; 345 DIFFERENT
corpus verimun-check/corpora/jsontestsuite/test_parsing: 318 files: DIFFERENT 11, SAME 307
...
RESULT: FAIL — first divergence in step 0 cJSON_ParseWithOpts: obs.snap[0].nodes[1].vd on input seed 2904216259599848219 case 1 step 0 (the script: …/seed_2904216259599848219/script.txt); …
Caught: the check failed on the planted bug, as it should. (Short demo run; the repository is unchanged.)
```

`nodes[1].vd` is a parsed number's value (cJSON's valuedouble): your C and the broken port read the same text as
different numbers. The seed is fixed so that you see this output. Any seed catches the bug, but with another seed a run
this short can also print a coverage FAIL, because 1,000 cases may miss a part of the code that the full check reaches.

## Mutation run: how many small bugs does the check catch?

We ran verimun-check on all 422 mutants of the sample core, with mutants.sh. Each mutant is a copy of the core with
one small change made by cargo-mutants 27.1.0, such as `<` turned into `<=`. Each run uses break-it.sh's short
setting: one seed of 1,000 generated cases plus the JSONTestSuite files. It is a demo setting, not a full check.

**Of the 396 mutants that build, the check caught 359 (90.66%) by a mismatch with your C.**

These are short demo settings. A mutant that survives here might be caught by the full check (check-sample.sh: five
fresh seeds of 3,000 cases); this table doesn't test that.

| what happened | mutants |
|---|---|
| caught: the port's behaviour differed from the C's | 359 |
| caught another way | 12 |
| survived: the check passed | 17 |
| error: the check crashed instead of giving a result | 8 |
| did not build (not counted) | 26 |

This table was measured before the 2026-12-18 checker update. If you rerun mutants.sh today, a mutant the check
does not notice shows as **not-graded** instead of survived, because its short demo settings leave some of the newer
floors off; the CHANGELOG explains why. It still counts against the score.

The 12 "caught another way" break down like this:
- **8 by the core API text check.** It fails when the core's public items differ from the pinned list. It is a text
  check, not behaviour, and it also fails on a change that does nothing. One of the 8 is such a change: `1 << 0`
  becomes `1 >> 0`.
- **4 by the coverage rule.** It fails when a part of the core that should be reached is not.

**The 8 errors are a known bug in the checker, and they count against the score.** Each of those mutants makes the
port loop. verimun-check's memory-error (ASan) pass runs without the per-case time limits, so the run is killed and
the check crashes with no RESULT line. That is a crash, not a PASS. The 8 took about 30 hours of the run.
**Fixed 2026-12-18:** every worker run now has per-case time limits, every step ends in a named result, and a RESULT
line is always printed, so a looping port ends as a named FAIL within the budget. The table above was measured before
the fix and stays as it was.

**The overflow caveat.** verimun-check builds the port with integer overflow checks off, the way a release build
ships. One survivor (a counter changed from `+= 1` to `-= 1`) only wraps around in that build. A build with overflow
checks on would panic.

**Against our internal harness.** Our own internal harness scored 86.11% on the same 422 mutants, counting panics as
catches and with overflow checks on. Of the 17 that survived here, it missed 16 too. It caught the 17th only through its overflow checks. The 26
mutants that don't build are the same 26 in both. The check here caught 27 mutants that the internal harness
missed: 21 by a behaviour mismatch and 6 another way.

**The 17 survivors, one line each** ([mutants/results/SURVIVORS.md](mutants/results/SURVIVORS.md)):
- 6 can't be told apart from the core by any input.
- 4 change only how many bytes are allocated.
- 7 are real gaps: inputs the generator does not make. Those are a broken surrogate pair, the exact code points
  U+0080 and U+0800, and 1,000 or more containers in one document. For each one, the file gives an input that would
  catch it.

The full results: [mutants/results/RESULTS.md](mutants/results/RESULTS.md), and per mutant
[mutants/results/results.tsv](mutants/results/results.tsv).

**A disclosure: a power loss cut this run.** A storm cut the power partway through. When it came back, we checked the
unchanged core again (it passed) and ran the 18 unfinished mutants, from the same recorded code with the same
settings. Every file from the resumed part is marked.

## What a PASS does not show

- **It is not a proof.** It shows that on these inputs the port behaved like your C, under the written rule.
- **A PASS needs every claimed function exercised.** The RESULT line says "m of k claimed functions exercised", and a
  claimed function no graded case reached is a FAIL. So is a run where more than 5% of a seed's, or the corpus's,
  cases fall outside what your C accepts (OUT_OF_DOMAIN).
- **Inputs outside its generators and the corpus** are not covered. The RESULT line says how many cases ran and the
  coverage they reached.
- **The functions your C keeps** are not tested as Rust. The RESULT line lists the claimed functions and the ones
  that stay your C.
- **Compiler soundness and performance** are not covered.
- **The seller's C interface layer (the shim) is not tested.** A full bundle has a shim that gives the safe core cJSON's
  C interface, so your program can call it like cJSON.c. The shim has to use `unsafe` Rust. In the bundle this sample
  core comes from, the shim is 841 lines (rust/shim/src/lib.rs, 700 lines, and adapter.rs, 141 lines), with 56
  `unsafe` blocks. verimun-check does not build or run any shim: it links the core to its own glue code. The shim is
  not in this repository, and the RESULT line says that it is not covered.
- **Only the first build is tested.** verimun-check builds the port twice and logs whether the two builds match, but a
  mismatch does not fail the check. The tested build is the first one, and its sha256 is in the RESULT line.
- **Memory errors are checked on the first seed only.** The AddressSanitizer pass runs on the first seed's generated
  cases, with leak checks turned off.
- **Only cJSON and stb_image.** verimun-check's bundle mode supports cJSON 1.7.19. stb_image's zlib and PNG decoders
  are checked by its stb_image check, which you rerun from the bundle with tools/stb/stb_rerun.sh. Another library
  needs its own driver, generator and rule.
- **Not an independent audit.** verimun-check and its own evaluation were made by the same people who make the
  translations. It is open source so that you can read it and judge.
- **The sample is ours.** A PASS here shows the checker working on an honest port. It says nothing about any other
  port.

## Questions you may have

**Could the translator have tuned the port to the tests?**
- The generated cases come from seeds that are drawn when you run the check, after the port is built. Each seed is
  63 random bits from your operating system. Nobody who made the port saw them.
- You can choose your own seeds with `--seeds`.
- The generators themselves are public, in verimun-check/. A port that only works on the inputs they make would still
  have to match your C on every case a fresh seed produces.
- The JSONTestSuite corpus is public, so a translator could have seen it. That is why it is only one part of the
  inputs.

**Why are memory errors checked on one seed only?**
- The core has to begin with `#![forbid(unsafe_code)]`, and verimun-check fails a core that uses `unsafe` anywhere
  (FAIL [core rules]).
- In safe Rust, the core cannot read past the end of a buffer or use memory after it was freed. A bad index stops the
  program instead, and the check sees that as a crash on whichever seed hits it, not only the first.
- So the AddressSanitizer pass mainly guards the C side of the boundary: your C, and the glue between your C and the
  core.

**Why cJSON, when Rust already has serde_json?**
- The aim is not a new JSON library for Rust programs. It is replacing C inside an existing C program without
  changing the code that calls it. The port keeps cJSON's C interface, so the program can link it in place of
  cJSON.c.
- cJSON is small, widely used and well known, which makes it a good first library to check.

## stb_image bundle (zlib + PNG)

bundles/stb_image_zlib_png_bundle/ is a client bundle exactly as we built it for the client: a Rust translation of the zlib and
PNG decoders of stb_image.h (upstream commit 2c980bb), behind a C ABI shim, and the record of the run of the check
that compares it with the C. Its README.txt says what it is, what the run covered and what it does not cover; start
there.

- **Its fingerprint** (the sha256 of its MANIFEST.sha256) is
  `9380a46e70f7434b22e8072580f2563b9818a84d837566cb11a39f31c7a85a4d`. Check it from somewhere other than
  this repository if you can, such as the release notes or a message from us.
- **To check it:** the four steps in its README.txt, then `sh verify_bundle.sh --expect <fingerprint>` in its
  directory. That rechecks the pins between its files. It never builds or runs bundle code.
- **To rerun the check:** from a git clone of this repository, run
  `tools/stb/stb_rerun.sh <new run dir> bundles/stb_image_zlib_png_bundle`. Add `--dry` to see every step without
  running it.
  - It first checks the bundle's C, Rust core and unreachable list against the sha256s the run of record pinned, and
    this repository's frozen check files against theirs. If one byte is off, nothing runs.
  - Then it runs the run of record's steps on those files.
  - Every line it writes is labelled "RERUN (not of record)". Your seeds are drawn fresh, so your cases are not the
    run's cases.
  - A rerun's "blind" plant is the bundle's revealed patch, record/blind_reveal.patch. The rerun checks it against the
    commitment and checks that the check still catches it. But it is no longer secret, so a rerun does not show that a
    secret plant gets caught.
  - STB.9 and STB.10 are the reviewer's notes, which the bundle withholds, so a rerun does not grade them.
  - It needs exactly clang 23.1.5, with libFuzzer and llvm-profdata, llvm-cov, llvm-readelf and llvm-cxxfilt.
  - It also needs cargo-mutants 27.1.0 (`cargo install cargo-mutants@27.1.0 --locked`), GNU patch, and what
    check-sample.sh needs: bwrap, prlimit, Python 3 and a Rust toolchain.
  - The run of record's timed steps took about 3.1 hours. Its largest step, the PNG fuzzing, peaked at about 4.1 GB of
    memory.
  - The run dir can't be under /tmp.
- It is not upstream's work and not endorsed by upstream. stb_image's repository asks for no AI-made contributions;
  this is not a contribution, and it is not to be sent upstream.
- The files inside the bundle are unchanged, so its fingerprint still holds. Its README.txt says it states no
  licence; this repository gives it one (see Licences).

## What is in here

- **verimun-check/:** the checker, its tests, its comparison rule and the JSONTestSuite corpus, with that corpus's
  licence.
- **lists/:** the checker's four lists for cJSON 1.7.19:
  - the port's core regions no input reaches (cjson_core_unreachable.tsv);
  - your C's branch sides no input reaches (cjson_c_unreachable.tsv);
  - which calls drop an output (cjson_observation.tsv);
  - the core regions only a partial call can reach (cjson_core_unobserved.tsv).
- **check-sample.sh:** the command above.
- **tools/stb/:** the stb_image check's scripts.
  - stb_rerun.sh and stb_rerun.py rerun the check from the bundle.
  - stb_run_of_record.py and stb_inputs.sh are the run of record's own scripts. They are here to read; they need
    files that are not shipped.
- **tools/preflight.sh:** checks every tool the cJSON check needs and prints the fix for each one missing (see Before
  you start).
- **break-it.sh:** the short demo that plants a bug in a copy of the sample core (see Break it yourself).
- **mutants.sh and mutants/:** runs verimun-check on mutants of the sample core: 422 copies, each with one small
  change made by cargo-mutants 27.1.0, listed as diffs in mutants/cjson-core.json (you do not need cargo-mutants).
  It uses break-it.sh's short settings. Our run over all 422 and its results are in mutants/results/ (see
  Mutation run above).
- **KNOWN_LIMITS.md:** the limits above, in short.
- **SECURITY.md:** what counts as a break, how to challenge an exemption, and where to report.
- **CHANGELOG.md:** what changed in each commit, including the fixes for checks that could pass when they should fail.
- **sample/your-c/:** cJSON 1.7.19's cJSON.c, cJSON.h and LICENSE (MIT).
- **bundles/stb_image_zlib_png_bundle/:** the stb_image client bundle, unchanged from how we built it (see stb_image
  bundle above), and **bundles/stb_image_zlib_png_LICENSE**, the MIT licence for its Rust.
- **sample/cjson-core/:** the translated core alone, rust/core/src/lib.rs, with its LICENSE (MIT). A full bundle, as a buyer would receive
  it, also holds the seller's own verifier, harness, C and records. verimun-check reads none of those apart from the API
  description (see above), so they are not included here.

## Provenance

- **verimun-check/ and tools/stb/** come from the builders' private repository at commit `7b939c3`, the commit the
  stb_image run of record ran at.
  - The 18 files that run froze are byte-identical to it. Their sha256s are in the bundle's run/run.log.
  - 9 of those 18 still hold notes from the private build: the operator's first name, the names of the AI agents that
    built and reviewed the check, DECISIONS row numbers and decision-card ids, private folder and draft-file paths, and
    mentions of another library's check. They ship unchanged because the run of record pinned their sha256s. Editing
    them would break that match, and a rerun refuses a checker whose files don't match.
  - The test patches in verimun-check/tests/fixtures/stb_shim_patches/ quote comment lines from the bundle's Rust core
    as their context, so they carry those comments as the core has them.
  - In the other files, internal notes and names were taken out, and so were the libinjection parts.
  - verimun-check/README.md's Status section was rewritten for this release.
  - tools/stb/stb_rerun.py and stb_rerun.sh are new.
- **lists/** is byte-identical to that repository at commit `2e4d2e3`.
- **The frozen generator and driver files** last changed in that repository's commits d6c794a, 5465b29, 257491b and
  eba4467, each reviewed before it was made.
- The comparison rule's amendment headings name Mopus and Wopus, the team's reviewer and builder roles.
- **sample/cjson-core/rust/core/src/lib.rs** has sha256 `e5c3f1c4afc4aba008e2bddd37c3c677338c99c5f741c78fc096901cc720be8b`.
  It is byte-identical to the core of the bundles verified in our own tests, made in a translation run on
  2026-11-26.

## Licences

This repository: Apache License 2.0 (LICENSE), except the parts below, which keep their own licences.

- verimun-check: Apache License 2.0 (verimun-check/LICENSE).
- cJSON: MIT (sample/your-c/LICENSE).
- JSONTestSuite corpus: its own licence (verimun-check/corpora/jsontestsuite/LICENSE).
- The sample core: MIT (sample/cjson-core/LICENSE). It is a translation of cJSON, so it keeps cJSON's copyright notice.
- The stb_image bundle: its C (c/) is stb_image's own, under its MIT or Unlicense choice (c/LICENSE). Its Rust,
  rust/port/core and rust/shim: MIT (bundles/stb_image_zlib_png_LICENSE). It is a translation of stb_image, so it
  keeps stb_image's copyright notice.
