# Verimun showcase

Check a C-to-Rust translation yourself, on your own machine, without having to trust whoever translated it.

It holds three things:
- **verimun-check:** a checker you run yourself (Apache-2.0);
- **a sample translation:** the safe Rust core of one translation of cJSON 1.7.19's parsing and lookup functions;
- **a stand-in for your C:** cJSON 1.7.19's own source (MIT).

**More bundles are coming.** cJSON is the first. We'll add sample bundles for other C libraries here as the
checker learns to cover them.

## Rerun it yourself

```
./check-sample.sh
```

It runs verimun-check on the sample core against the C in sample/your-c/, and prints a RESULT
line. It exits 0 only on RESULT: PASS.

**What it needs:** Linux on x86-64, Python 3 (standard library only), bwrap (bubblewrap), gcc, and a Rust toolchain
(cargo and rustc). It uses no network.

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
temporary directory when it ends, also on Ctrl-C. It exits 0 when the check catches the bug.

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

## What a PASS does not show

- **It is not a proof.** It shows that on these inputs the port behaved like your C, under the written rule.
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
- **Only cJSON.** verimun-check supports cJSON 1.7.19 only. Another library needs its own driver, generator and rule.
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

## What is in here

- **verimun-check/:** the checker, its tests, its comparison rule and the JSONTestSuite corpus, with that corpus's
  licence.
- **lists/:** the checker's four lists for cJSON 1.7.19:
  - the port's core regions no input reaches (cjson_core_unreachable.tsv);
  - your C's branch sides no input reaches (cjson_c_unreachable.tsv);
  - which calls drop an output (cjson_observation.tsv);
  - the core regions only a partial call can reach (cjson_core_unobserved.tsv).
- **check-sample.sh:** the command above.
- **break-it.sh:** the short demo that plants a bug in a copy of the sample core (see Break it yourself).
- **mutants.sh and mutants/:** runs verimun-check on mutants of the sample core: 422 copies, each with one small
  change made by cargo-mutants 27.1.0, listed as diffs in mutants/cjson-core.json (you do not need cargo-mutants).
  It uses break-it.sh's short settings. Our full run and its table are not published yet.
- **KNOWN_LIMITS.md:** the limits above, in short.
- **SECURITY.md:** what counts as a break, how to challenge an exemption, and where to report.
- **CHANGELOG.md:** what changed in each commit, including the fixes for checks that could pass when they should fail.
- **sample/your-c/:** cJSON 1.7.19's cJSON.c, cJSON.h and LICENSE (MIT).
- **sample/cjson-core/:** the translated core alone, rust/core/src/lib.rs, with its LICENSE (MIT). A full bundle, as a buyer would receive
  it, also holds the seller's own verifier, harness, C and records. verimun-check reads none of those apart from the API
  description (see above), so they are not included here.

## Provenance

- **verimun-check/ and lists/** are byte-identical to the builders' private repository at commit `2e4d2e3`, except
  verimun-check/README.md, whose Status section was rewritten for this release.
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
