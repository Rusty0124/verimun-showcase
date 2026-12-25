#!/usr/bin/env bash
# Break it yourself: plant a one-line bug in a copy of the sample's Rust core and watch verimun-check catch it.
#
# It copies sample/cjson-core to a temporary directory and changes one line in the copy's lib.rs. The planted bug flips
# the sign of a number's exponent ("1e-2" reads as 100, "1e+2" as 0.01). It is the same bug as the planted-bug run
# shown on our website. Then it runs verimun-check on the copy against sample/your-c and prints the RESULT line.
#
# This is a SHORT DEMO RUN, not a full check: one seed of 1000 generated cases plus the JSONTestSuite corpus, instead
# of check-sample.sh's five seeds of 3000. To check the honest sample in full, use check-sample.sh.
#
# The seed is fixed (SEED below), so you see the same output as the README. Any seed catches the bug: in our runs about
# a third of the 1000 cases differed. With another seed, a run this short can also print a coverage FAIL (a part of the
# code its 1000 cases happened not to reach); that is about the short run, not the bug.
#
# It never changes this repository's files. The temporary directory is removed when the script ends, also on Ctrl-C.
# Exit 0 when the check gives RESULT: FAIL with a first divergence (the bug was caught). Exit 1 when the check ran to
# a result and reported no divergence (the bug was missed). Exit 4 on an environment problem: the preflight found a
# tool missing, or the check could not build or run (no RESULT line, a NOT RUN, an internal error). That is not a
# result, and it never says the bug was missed.
set -u
SEED=2904216259599848219
ENV_EXIT=4
cd "$(dirname "$0")"
env_problem() {
  echo "break-it: environment problem, not a result: $1"
  echo "break-it: the check did not run to a result, so this says nothing about the planted bug. Fix the above (see"
  echo "          README, What it needs, and tools/preflight.sh), then run ./break-it.sh again."
  exit "$ENV_EXIT"
}
tools/preflight.sh || env_problem "the preflight found a missing tool (listed above)"
T=$(mktemp -d "${TMPDIR:-/tmp}/verimun-break-it.XXXXXX") || env_problem "no temporary directory"
trap 'rm -rf -- "$T"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

cp -r sample/cjson-core "$T/core"
python3 -I - "$T/core/rust/core/src/lib.rs" <<'EOF' || env_problem "the planted line could not be written into the copy"
import sys
p = sys.argv[1]
src = open(p).read()
old = "            en = s[k] == b'-';\n"
new = "            en = s[k] == b'+';      // PLANTED: the exponent's sign inverted\n"
if src.count(old) != 1:
    sys.exit("break-it: the line to change was not found exactly once in the copy")
line = src[:src.index(old)].count("\n") + 1
open(p, "w").write(src.replace(old, new))
print(f"Planted in the copy's rust/core/src/lib.rs, line {line} (parse_number):")
print(f"  before: {old.strip()}")
print(f"  after:  {new.strip()}")
EOF
echo "Running a SHORT DEMO check on the broken copy (seed $SEED, 1000 cases, plus the corpus; not a full check)..."

TMPDIR="$T" python3 -I verimun-check/bin/verimun-check check \
  --bundle "$T/core" --c sample/your-c \
  --seeds "$SEED" --cases 1000 \
  --corpus verimun-check/corpora/jsontestsuite/test_parsing \
  --unreachable lists/cjson_core_unreachable.tsv --c-unreachable lists/cjson_c_unreachable.tsv \
  --observation lists/cjson_observation.tsv --unobserved lists/cjson_core_unobserved.tsv \
  --budget-min 120 \
  --expect cJSON_GetArrayItem cJSON_GetArraySize cJSON_GetErrorPtr cJSON_GetNumberValue cJSON_GetObjectItem \
           cJSON_GetObjectItemCaseSensitive cJSON_GetStringValue cJSON_HasObjectItem cJSON_IsArray cJSON_IsBool \
           cJSON_IsFalse cJSON_IsInvalid cJSON_IsNull cJSON_IsNumber cJSON_IsObject cJSON_IsRaw cJSON_IsString \
           cJSON_IsTrue cJSON_Parse cJSON_ParseWithLength cJSON_ParseWithLengthOpts cJSON_ParseWithOpts cJSON_Version \
  2>&1 | tee "$T/log"
RC=${PIPESTATUS[0]}

if grep -q "^RESULT: FAIL — first divergence" "$T/log"; then
  echo "Caught: the check failed on the planted bug, as it should. (Short demo run; the repository is unchanged.)"
  exit 0
fi
[ "$RC" -eq "$ENV_EXIT" ] && env_problem "the check's preflight found a missing tool (listed above)"
grep -q "^RESULT:" "$T/log" || env_problem "the check printed no RESULT line (exit $RC)"
grep -q "^NOT RUN" "$T/log" && env_problem "$(grep -m1 "^NOT RUN" "$T/log" | cut -c1-300)"
grep -q "the check stopped: internal error" "$T/log" &&
  env_problem "$(grep -m1 -o "the check stopped: internal error.*" "$T/log" | cut -c1-300)"
grep -q "^RESULT:.*tested build: not \(built\|known\)" "$T/log" && env_problem "the port was not built"
echo "NOT caught: the check did not report a divergence on the planted bug. Please report this (see SECURITY.md)."
exit 1
