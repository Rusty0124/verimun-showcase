# Changelog

Newest first. Times are UTC commit times, all on 2026-12-14 (each push came later). A "fail-open" is a check that could give PASS when it should have
given FAIL.

## Unreleased

- **New:** mutants.sh and mutants/: run verimun-check on cargo-mutants' 422 mutants of the sample core, or a
  fixed sample of 20, and sort each result (caught by a mismatch, caught by another FAIL, survived, did not compile).
  No results are published yet.

## 893303f, 22:00Z: what the port did where the C did not return

- **New (recorded only):** where the C did not return on a case (it crashed, hung or hit a sanitizer), the case is
  OUT_OF_DOMAIN and is not compared. The log now also says what the port did on those cases (returned, crashed,
  timed out, sanitizer), per seed, for the corpus and in total for the seeds and corpus. It changes no verdict
  and adds no FAIL.
- verimun-check/ now matches the private repository at commit 2e4d2e3.

## a2972b3, 21:44Z: README answers, the shim limit, how to challenge an exemption

- README:
  - the seller's shim is not tested, with its size;
  - answers to three questions: fresh seeds, the memory check, why cJSON.
- KNOWN_LIMITS.md: the shim line.
- SECURITY.md: how to challenge an exemption on the lists, or a line of the comparison rule.
- This changelog.

## 96a8eea, 16:50Z: break-it.sh

- **New:** break-it.sh plants one bug in a copy of the sample core and runs the check on it. The bug flips the
  exponent's sign in parse_number. The check is unchanged.

## 9a9736e, 15:53Z: ungraded cases fail; output is capped

- **Fixed (fail-open):** a generated case that the comparison rule could not grade (the two sides ran different
  calls, or the port ran extra steps) was only counted in the log, so the run could still PASS. It is now a named
  FAIL INCONCLUSIVE, for the generated cases and the corpus.
- **Fixed:** the checker read a step's whole error output before keeping its last 1 MiB. Very large output could
  use a lot of memory. It now keeps only the last 1 MiB as the output arrives, and says how much it dropped.
- **README:** two more things a PASS does not show:
  - only the first build is tested;
  - memory errors are checked on the first seed only, with leak checks off.

## 2705e54, 09:03Z: corpus INCONCLUSIVE fails

- **Fixed (fail-open):** when the C and the port recorded different corpus cases, or a different number of them, the
  corpus comparison was INCONCLUSIVE, but the run could still PASS. It now gives FAIL INCONCLUSIVE (corpus).

## 1836060, 07:48Z: first public release

- verimun-check, the cJSON 1.7.19 sample core, cJSON's own C, the four lists, and check-sample.sh.
