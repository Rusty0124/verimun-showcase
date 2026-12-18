# Mutation run over the sample core: results

**This run was interrupted by a power loss caused by a storm, and resumed.** The power went out between 2026-12-16T05:55:11Z (the last file written) and 06:10:20Z (the machine's boot). At that point 193 of the 422 mutants were done, and #194 had had its first try. Afterwards the unchanged core was checked again (PASS), and #194-#211 were run from the same recorded code with the same settings. #194's second try ran after the cut, and that is the result that counts. Every file from the resumed part is marked.

Settings: mutants.sh's short demo setting, one seed (2904216259599848219) of 1,000 generated cases plus the JSONTestSuite files, for each of cargo-mutants 27.1.0's 422 mutants of sample/cjson-core. These are short demo settings. A mutant that survives here might be caught by the full check (check-sample.sh: five fresh seeds of 3,000 cases); this table doesn't test that.

mutants/run.py sha256 9e247d035bd75c9a9f583d0e840499595df01ee050acfb7b59a15b70bc1256e4

| class | mutants |
|---|---|
| caught: the port's behaviour differed from the C's | 359 |
| caught another way | 12 |
| survived: the check passed | 17 |
| error: the check crashed instead of giving a result | 8 |
| did not build (not counted) | 26 |
| total | 422 |

**Of the 396 mutants that build, the check caught 359 (90.66%) by a mismatch with the C.**

Caught another way: 12, of which 8 by the core API text check and 4 by the coverage rule [BV1.16].
- The core API text check fails when the core's public items differ from the pinned list (#1, #2, #3, #4, #5, #6, #7, #8). It is not behaviour, and it also fails on a change that does nothing: #1, `1 << 0` to `1 >> 0`.
- The coverage rule [BV1.16] fails when a part of the core that should be reached is not (#131, #150, #151, #256).

## The 8 errors: a known checker bug, counted against the score

Each of these mutants makes the port loop. verimun-check's memory-error (ASan) pass runs without the per-case time limits, so the run is killed and the check crashes with no RESULT line: a crash, not a PASS. Fixed 2026-12-18: worker runs now have per-case time limits and a RESULT line is always printed, so a looping port ends as a named FAIL within the budget. This table was measured before the fix and stays as it was. Each error was retried once, as mutants.sh does.

| # | mutant | seconds (all tries) | tries |
|---|---|---|---|
| 29 | src/lib.rs:142:25: replace += with *= in Buf<'a>::skip_ws | 17549 | 2 |
| 128 | src/lib.rs:224:13: replace -= with /= in utf16_to_utf8 | 9848 | 2 |
| 154 | src/lib.rs:248:16: replace += with -= in parse_string | 12310 | 2 |
| 157 | src/lib.rs:250:12: replace += with *= in parse_string | 17380 | 2 |
| 194 | src/lib.rs:320:65: replace += with *= in parse_number | 15665 | 3 |
| 203 | src/lib.rs:333:11: replace += with *= in parse_number | 14804 | 2 |
| 216 | src/lib.rs:341:15: replace += with *= in parse_number | 11216 | 2 |
| 242 | src/lib.rs:359:15: replace += with *= in parse_number | 10542 | 2 |

Total: 109314 seconds over 8 mutants. #194's first try, before the power loss, is not in its seconds.

## Survivors

One line each, with the reason or the input that would catch it: [SURVIVORS.md](SURVIVORS.md).

- #14 src/lib.rs:129:9: replace Buf<'a>::can_read -> bool with true (internal harness: missed)
- #88 src/lib.rs:196:32: replace || with && in utf16_to_utf8 (internal harness: missed)
- #101 src/lib.rs:203:49: replace | with ^ in utf16_to_utf8 (internal harness: missed)
- #109 src/lib.rs:208:29: replace < with <= in utf16_to_utf8 (internal harness: missed)
- #115 src/lib.rs:212:18: replace < with <= in utf16_to_utf8 (internal harness: missed)
- #135 src/lib.rs:226:32: replace | with ^ in utf16_to_utf8 (internal harness: missed)
- #152 src/lib.rs:247:21: replace += with -= in parse_string (internal harness: caught (overflow panic)) (the overflow caveat: it only wraps around in verimun-check's release build, which has overflow checks off; a build with overflow checks on would panic)
- #153 src/lib.rs:247:21: replace += with *= in parse_string (internal harness: missed)
- #161 src/lib.rs:256:28: replace - with + in parse_string (internal harness: missed)
- #163 src/lib.rs:256:19: replace - with + in parse_string (internal harness: missed)
- #258 src/lib.rs:384:21: replace > with >= in parse_number (internal harness: missed)
- #288 src/lib.rs:486:15: replace -= with += in parse_array (internal harness: missed)
- #289 src/lib.rs:486:15: replace -= with /= in parse_array (internal harness: missed)
- #311 src/lib.rs:542:15: replace -= with += in parse_object (internal harness: missed)
- #312 src/lib.rs:542:15: replace -= with /= in parse_object (internal harness: missed)
- #369 src/lib.rs:644:30: replace - with + in ci_cmp (internal harness: missed)
- #411 src/lib.rs:719:19: replace | with ^ in type_tests (internal harness: missed)

## Against our internal harness

Our own internal harness scored 86.11% on the same 422 mutants, counting panics as catches and with overflow checks on.

| this check | internal harness | mutants |
|---|---|---|
| caught-mismatch | caught (mismatch) | 300 |
| caught-mismatch | missed | 21 |
| caught-mismatch | no result | 4 |
| caught-mismatch | caught (panic) | 23 |
| caught-mismatch | caught (overflow panic) | 11 |
| caught-other | caught (mismatch) | 6 |
| caught-other | missed | 6 |
| error | no result | 8 |
| survived | missed | 16 |
| survived | caught (overflow panic) | 1 |
| unviable | did not build | 26 |

The per-mutant list is [results.tsv](results.tsv).
