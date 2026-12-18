#!/usr/bin/env bash
# Run verimun-check on mutants of the sample core: copies with one small change each, made by cargo-mutants.
#
# The 422 mutants are listed, as diffs, in mutants/cjson-core.json; you do not need cargo-mutants (mutants/make_list.py
# remakes the list if you have it). For each mutant this copies sample/cjson-core to a temporary directory, applies the
# change to the copy, runs verimun-check (unchanged) on it, and sorts the RESULT into: caught-mismatch, caught-other,
# survived, not-graded (would have passed with the demo's floors off; counted against the score), unviable (does not
# build) or error. The unchanged core runs first and must PASS or come back NOT GRADED.
#
# Each run uses break-it.sh's SHORT DEMO settings: one fixed seed of 1000 cases plus the JSONTestSuite corpus, about
# 4-5 minutes per mutant on a 12-CPU desktop (our trial: 242-288 s; a mutant that does not compile stops in seconds).
#   ./mutants.sh              a fixed sample of 20 mutants (about 1.5 hours)
#   ./mutants.sh --all        all 422 (about 30 hours)
#   ./mutants.sh 17 203       chosen mutants, by number (./mutants.sh --list) or name
#   ./mutants.sh --keep DIR   also keep every run's full output and a results.tsv in DIR (a new directory)
#
# It never changes this repository's files. Its temporary directory is removed when it ends, also on Ctrl-C.
cd "$(dirname "$0")" || exit 2
exec python3 -I -B mutants/run.py "$@"
