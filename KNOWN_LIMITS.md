# Known limits

2026-12-14

What verimun-check does not show. The README's section [What a PASS does not show](README.md#what-a-pass-does-not-show)
has more on each.

- **Testing, not a proof.** A PASS means the port behaved like your C on the inputs that ran, under the written rule.
- **Only the inputs it runs.** Inputs outside its generators and the JSONTestSuite corpus are not covered.
- **Not an independent audit.** We wrote the generators, the comparison rule and the checker, and we also make the
  translations. The code is open so you can read it and judge.
- **The shim is not tested.** The seller's C interface layer, which uses `unsafe` Rust, is not built or run.
- **cJSON 1.7.19 only.** Another library needs its own driver, generator and rule.
- **Check B4 is skipped on the sample.** The sample is the core alone, with no API description, so B4 has nothing to
  compare. The log says so. On a full bundle it runs.
- **One translator so far.** Only translations from one translator model family have been run through it.
- **Run time depends on the machine.** About 30 minutes on an idle 12-CPU desktop, longer on smaller or busy ones. The
  sample command allows 120 minutes, and going over counts as a FAIL.
