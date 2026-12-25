#!/usr/bin/env bash
# Runs verimun-check, the buyer's checker, on the sample's translated core against the stand-in for your C (sample/your-c/).
# The same command as the honest case in BV1's run of record. It reads only the core's rust/core/src and the --c
# files. Needs: Linux x86-64, Python 3, bwrap, gcc, clang with its profile runtime and LLVM tools, and a Rust toolchain
# (cargo, rustc, llvm-tools); README's "Before you start" installs them on Ubuntu 24.04. No network. About 30 minutes on an idle 12-CPU desktop,
# longer on smaller or busy machines; the budget is 120 minutes, and going over it is a FAIL. Exit 0 only on RESULT: PASS.
# The check runs the preflight (tools/preflight.sh) first: a missing tool exits 4, "environment problem, not a result".
# To check your own copy of cJSON 1.7.19 instead: ./check-sample.sh --c <dir with your cJSON.c and cJSON.h>
set -u
cd "$(dirname "$0")"
C=sample/your-c
[ "${1:-}" = --c ] && [ -n "${2:-}" ] && C="$2"
exec python3 -I verimun-check/bin/verimun-check check \
  --bundle sample/cjson-core --c "$C" \
  --n-seeds 5 --cases 3000 --n-min 600 \
  --corpus verimun-check/corpora/jsontestsuite/test_parsing \
  --unreachable lists/cjson_core_unreachable.tsv --c-unreachable lists/cjson_c_unreachable.tsv --c-file-min 85 \
  --observation lists/cjson_observation.tsv --unobserved lists/cjson_core_unobserved.tsv \
  --budget-min 120 \
  --expect cJSON_GetArrayItem cJSON_GetArraySize cJSON_GetErrorPtr cJSON_GetNumberValue cJSON_GetObjectItem \
           cJSON_GetObjectItemCaseSensitive cJSON_GetStringValue cJSON_HasObjectItem cJSON_IsArray cJSON_IsBool \
           cJSON_IsFalse cJSON_IsInvalid cJSON_IsNull cJSON_IsNumber cJSON_IsObject cJSON_IsRaw cJSON_IsString \
           cJSON_IsTrue cJSON_Parse cJSON_ParseWithLength cJSON_ParseWithLengthOpts cJSON_ParseWithOpts cJSON_Version
