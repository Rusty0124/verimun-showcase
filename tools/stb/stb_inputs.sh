#!/usr/bin/env bash
# stb_image zlib + PNG: the check's inputs for the run of record, made fresh from pinned files (build/review/
# STB_c_inputs_DRAFT.md, accepted; as libinjection's #252). The C: evidence/stb/stb_inputs/stb-2c980bb.tar.gz (a
# git archive of stb at 2c980bb), checked against its pin, extracted to <out>/c; --c and --corpus-root are
# <out>/c/stb-2c980bb, --c-sums evidence/stb/stb_inputs/c_SHA256SUMS. The port's core: the pinned core.tar (given
# as an argument; it is not in the repo), checked against its pin, extracted to <out>/core (core/Cargo.toml and
# core/src/lib.rs); --core-sums is its core_SHA256SUMS. Nothing may sit under /tmp, /var/tmp or /dev/shm; the output
# dir must be new. Prints the stb-dev arguments to use.
# Usage: tools/stb/stb_inputs.sh <new output dir> <core.tar> <core_SHA256SUMS>
set -u
cd "$(dirname "$0")/../.."
REPO=$(pwd -P)
[ $# -eq 3 ] || { echo "usage: $0 <new output dir> <core.tar> <core_SHA256SUMS>" >&2; exit 2; }
OUT=$(realpath -m "$1")
CORE_TAR=$(realpath -m "$2")
CORE_SUMS=$(realpath -m "$3")
for p in "$REPO" "$OUT" "$CORE_TAR" "$CORE_SUMS"; do
  case "$p/" in /tmp/*|/var/tmp/*|/dev/shm/*) echo "REFUSED: $p is under a temporary directory" >&2; exit 2;; esac
done
[ -e "$OUT" ] && { echo "REFUSED: $OUT already exists; inputs are made fresh" >&2; exit 2; }
IN=evidence/stb/stb_inputs
C_TGZ_SHA=bae5a1b525316d5f410771b48f691b59f346c4a0402d79002f85217956a329df
C_SUMS_SHA=abd55f4f7b27fcdef868ccaef520f13ab339ecb92212f163e5bae24a77773879
CORE_TAR_SHA=9ac36f9a653236a707ad90dd1ba5fc31225ef44ca83972b8622dd5e50b5437c3
CORE_SUMS_SHA=f6e7afc41bf46b05ed4e2956f4876ae82b80c12611b928e1fb3fcefa0a978c3b
C_DIR=stb-2c980bb
check() { got=$(sha256sum "$1" | cut -c1-64); [ "$got" = "$2" ] || { echo "REFUSED: $1 sha256 $got, pinned $2" >&2; exit 3; }; echo "pinned: $1 sha256 $got"; }
check "$IN/stb-2c980bb.tar.gz" "$C_TGZ_SHA"
check "$IN/c_SHA256SUMS" "$C_SUMS_SHA"
check "$CORE_TAR" "$CORE_TAR_SHA"
check "$CORE_SUMS" "$CORE_SUMS_SHA"
mkdir -p "$OUT/c" "$OUT/core"
tar -xzf "$IN/stb-2c980bb.tar.gz" -C "$OUT/c" || exit 4
tar -xf "$CORE_TAR" -C "$OUT/core" || exit 4
[ -f "$OUT/c/$C_DIR/stb_image.h" ] && [ -f "$OUT/core/core/src/lib.rs" ] || { echo "REFUSED: a tarball did not hold the pinned layout" >&2; exit 4; }
echo "made $(date -u +%FT%TZ) in $OUT"
echo "stb-dev arguments:"
echo "  --c $OUT/c/$C_DIR --corpus-root $OUT/c/$C_DIR --c-sums $REPO/$IN/c_SHA256SUMS"
echo "  --core $OUT/core --core-sums $CORE_SUMS"
