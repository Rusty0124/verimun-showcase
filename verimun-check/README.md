# verimun-check

A checker you run yourself, to see whether a Rust port behaves like your own C.

## What a PASS covers, and what it does not

- verimun-check builds your C and the port under test, runs both on inputs it generates itself, and compares what
  they do, call by call, under a written rule (spec/cjson_compare_rule_r2.md for cJSON).
- It never runs the seller's harness, scripts, verifier or tests, and it takes no environment from them.
- For a Verimun bundle (bundle mode, the only mode in this version), the tested build is the static library
  verimun-check emits; its sha256 is in the RESULT line.
- The RESULT line names your C (path and sha256), the cases run, the functions compared and the functions that stay your
  C, the seeds, the tested build and the coverage. It also says what it does not cover: inputs outside its generators
  and your corpus, the functions your C keeps, compiler soundness, and performance.
- A PASS is not a proof.

## Status

Version 0.1.0-dev. It checks cJSON 1.7.19 ports (and a small toy library used in its own tests) in bundle mode: the
engine, the cJSON driver and generator, the comparison rule, coverage, the report and its tests are all here.

Its own evaluation (called BV1) passed: its run of record on 2026-12-11, then a release gate on 2026-12-13. On an honest port it gave PASS; on deliberately broken ports,
including two planted by a reviewer without telling the builder what was wrong, it gave FAIL and named the first divergence or the check that failed.
That evaluation was run by the team that built the checker, which also makes the translations, so treat it as their evidence, not an independent audit.

In bundle mode, only cJSON is supported. The stb_image check (zlib and PNG) is also here: its own driver, generator, shim and comparison rule (spec/stb_compare_rule_r5.md), run with the stb-* commands. You rerun it from the client bundle with tools/stb/stb_rerun.sh, at the top of this repository. Another library needs its own driver, generator and comparison rule.

## Requirements

Linux x86-64, Python 3 (standard library only), bwrap (bubblewrap), a C compiler, and your own Rust toolchain.

## Licence

Apache License, Version 2.0 (LICENSE).
