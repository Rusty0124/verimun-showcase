# Survivors of the mutation run: one line each (2026-12-16). The run was interrupted by a power loss (storm) and resumed; see RESULTS.md

There is one line for each of the 17 survivors, from reading the sample core (sample/cjson-core/rust/core/src/lib.rs in this
repository) and BV1's glue. **No survivor was re-run.** The classes:
- **equivalent:** no input can tell the mutant from the core, for the reason given;
- **allocation size only:** the output bytes are the same. Only the size passed to cJSON_malloc changes, which a
  buyer's allocator hook could see but BV1's comparison does not record;
- **real gap:** an input exists that would tell them apart; BV1's 1,000 cases and the corpus did not contain one. The
  killing input is given.

| # | mutant | class | reason, or the input that would kill it |
|---|---|---|---|
| 14 | 129:9 `can_read -> true` | equivalent | can_read is used only in `starts()`, whose `content.get(offset..offset+len) == Some(lit)` bounds-checks by itself, and `length` is `content.len()` (lib.rs:568) |
| 88 | 196:32 `\|\|` → `&&` | real gap | A high surrogate followed by an escape that is not `\u` but has 4 hex digits after it, e.g. the JSON string `"\uD800\nDC00"`: the C fails the string, the mutant accepts it |
| 101 | 203:49 `\|` → `^` | equivalent | `(first & 0x3FF) << 10` and `second & 0x3FF` have no bits in common, so `\|` equals `^` |
| 109 | 208:29 `cp < 0x80` → `<=` | real gap | `"\u0080"`: the C writes the 2 bytes C2 80; the mutant writes 1 byte, 00. Exact boundary values are about 1 in 65,536 for random \u escapes |
| 115 | 212:18 `cp < 0x800` → `<=` | real gap | `"ࠀ"`: the C writes 3 bytes, the mutant 2 |
| 135 | 226:32 `\|` → `^` | equivalent | After the shifts, `cp` is below 0x20, 0x10 or 0x08 (for len 2, 3, 4), so it has no bits in common with mark 0xC0, 0xE0 or 0xF0 |
| 152 | 247:21 `skipped += 1` → `-= 1` | allocation size only, **with the overflow caveat** | Under BV1's profile (`overflow-checks = false`), `skipped` wraps, and cap = (ie - start) - skipped becomes (ie - start) + k: a larger allocation, the same bytes. With overflow checks on it panics, and our internal harness caught it as an overflow panic (the overflow caveat in RESULTS.md) |
| 153 | 247:21 `+=` → `*=` | allocation size only | `skipped` stays 0, so the capacity is (ie - start) instead of minus the escapes: larger, with the same bytes |
| 161 | 256:28 `- skipped` → `+ skipped` | allocation size only | The capacity is larger by 2 × skipped, with the same bytes |
| 163 | 256:19 `ie - start` → `ie + start` | allocation size only | The capacity is larger by 2 × start, with the same bytes |
| 258 | 384:21 `ed.len() > 9` → `>= 9` | equivalent within the input cap | A 9-digit exponent (10^8 to 10^9 - 1) becomes 999999999. The value is inf or 0 either way, unless the mantissa shifts it by about 10^8 places, which needs an input of about 100 MB, far over the cap |
| 288 | 486:15 `depth -= 1` → `+= 1` (parse_array) | real gap | depth never goes down, so containers count in total, not by nesting. Input: an array of 1,000 empty arrays, `[[],[],…]`. The C parses it; the mutant stops at NESTING_LIMIT |
| 289 | 486:15 `-=` → `/=` | real gap | As #288 (`depth /= 1` never decrements) |
| 311 | 542:15 `depth -= 1` → `+= 1` (parse_object) | real gap | As #288, with 1,000 sibling objects: `[{},{},…]` |
| 312 | 542:15 `-=` → `/=` | real gap | As #311 |
| 369 | 644:30 `lx - ly` → `lx + ly` | equivalent | ci_cmp's only use is `!= 0` (lib.rs:667). When lx != ly, lx + ly is never 0 |
| 411 | 719:19 `TRUE \| FALSE` → `TRUE ^ FALSE` | equivalent | TRUE is 1 << 1 and FALSE is 1 << 0, which are distinct bits |

**Totals:** 6 equivalent (#14, #101, #135, #258, #369, #411); 4 allocation size only (#152, #153, #161, #163); 7 real
gaps (#88, #109, #115, #288, #289, #311, #312). The real gaps come from 3 input shapes the generator does not make:
- a surrogate followed by a non-`\u` escape;
- the exact UTF-8 boundary code points;
- 1,000 or more containers in one document, without deep nesting.

This is a finding about the reach of verimun-check's generator, not about the sample core. The generator is
frozen for this version. Widening it is a question for a later version.

## The 8 core-API pin catches (counted inside caught-other, but shown apart: a text check, not behaviour)

| # | mutant | what the mutant changes | internal harness |
|---|---|---|---|
| 1 | 25:26 FALSE `1 << 0` → `1 >> 0` | **nothing: equivalent.** Both are 1. Only the pin's text check catches it | missed |
| 2 | 27:25 TRUE `1 << 1` → `1 >> 1` | TRUE becomes 0 | caught (mismatch) |
| 3 | 29:25 NULL `1 << 2` → `>>` | NULL becomes 0 | caught (mismatch) |
| 4 | 31:27 NUMBER `1 << 3` → `>>` | NUMBER becomes 0 | caught (mismatch) |
| 5 | 33:27 STRING `1 << 4` → `>>` | STRING becomes 0 | caught (mismatch) |
| 6 | 35:26 ARRAY `1 << 5` → `>>` | ARRAY becomes 0 | caught (mismatch) |
| 7 | 37:27 OBJECT `1 << 6` → `>>` | OBJECT becomes 0 | caught (mismatch) |
| 8 | 39:24 RAW `1 << 7` → `>>` | RAW becomes 0 (INVALID's value). The parser never makes a raw item, so only IsRaw on an invalid item could show it | missed |

The pin check stops the run before behaviour is compared. So for #2-#8 the table cannot say whether the comparison
would also have caught them. Our internal harness did catch #2-#7.

The other 4 caught-other are [BV1.16], coverage: #131, #150, #151 and #256. The internal harness missed all four.
