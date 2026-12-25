# A1: first run on stock Ubuntu 24.04

An outside reader followed the README on a clean Ubuntu 24.04 machine (rustup Rust, gcc 13, clang 18, bubblewrap
0.9.0). Neither script worked:

1. `./break-it.sh` stopped within a second: `prlimit: failed to execute cargo: No such file or directory`. Every box
   gets the fixed PATH `/usr/bin:/bin`, and rustup puts cargo in `~/.cargo/bin`. break-it.sh then printed "NOT caught
   ... Please report this", which is wrong: the check never ran.
2. The coverage workers need clang's profile runtime (libclang_rt.profile). The README listed only gcc.
3. Ubuntu's llvm-profdata 18 can't read the profiles that the Rust core's coverage build writes (rustup's rustc uses a
   newer LLVM): "file header is corrupt". The honest sample then ends in RESULT: FAIL although every case is SAME.

## What changes

- **Finding the Rust toolchain.** verimun-check finds rustc on the caller's PATH or in `~/.cargo/bin`, asks it for
  its sysroot, and puts that sysroot's `bin` (the real cargo and rustc, not rustup's proxies) first on the box PATH.
  The sysroot is bound into the box read-only. Nothing else about the box changes: no network, all capabilities
  dropped, the same limits, the home still hidden.
- **Profile tools that match each compiler.** The C coverage build uses clang with that clang's own llvm-profdata and
  llvm-cov (same LLVM major). The Rust core's coverage build uses llvm-profdata and llvm-cov from rustup's llvm-tools
  component, which match rustc's LLVM; a system llvm-profdata is used only if its LLVM major equals rustc's.
- **A preflight** (`tools/preflight.sh`, run at the start of check-sample.sh and break-it.sh, and by hand). It checks
  every tool and version the check needs, and for each one that is missing prints the exact command to install it.
  It exits 4 when something is missing.
- **break-it.sh** tells a failure to run apart from a result. A preflight or build failure, or a run that printed no
  RESULT line, exits 4 with "environment problem, not a result". It says "NOT caught" (exit 1) only when the check
  ran and printed a RESULT line with no divergence.
- **The toolchain is recorded** (outside review L4: rustc is neither pinned nor recorded, so a buyer's tested-build
  sha256 can't be compared with another's). The check logs the versions of rustc, cargo, clang and both
  llvm-profdata tools at its start, and the RESULT line's "tested build" names them after the sha256. Recorded, not
  pinned: nothing is graded on them.
- **User namespaces.** Stock Ubuntu 23.10 and later (24.04 included) restrict unprivileged user namespaces through
  AppArmor, and bwrap needs one. The preflight starts a box, names `kernel.apparmor_restrict_unprivileged_userns`
  when it reads 1, and prints the fix; the README gives it too.
- **README prerequisites** for stock Ubuntu 24.04, in order: the apt packages, then rustup and its llvm-tools.

## What must not change

The comparison logic and rule, the floors and thresholds, the case counts, the seeds, the planted bug, the expected
results, the time budget and the lists. Nothing under bundles/. None of the 18 files the stb_image run of record froze
(tools/stb/stb_rerun.py refuses a checker whose frozen files differ); the change goes in engine.py, box.py,
ports/bundle.py, dev_common.py and check.py's coverage calls, which are not frozen. If a fix needs one of the things
above, the work stops and that is reported.

## Acceptance test

In a fresh `ubuntu:24.04` container, following only the new README (apt, rustup, then this branch copied in):

- (a) `./break-it.sh` catches the planted bug (`RESULT: FAIL — first divergence`, exit 0).
- (b) `./check-sample.sh` ends `RESULT: PASS` with the README's default settings.
- (c) In a container missing one prerequisite (rustup's llvm-tools), the preflight names it and prints the fix, and
  `./break-it.sh` exits 4 without saying "NOT caught".

The logs go in docs/a1_logs/, with no host paths.
