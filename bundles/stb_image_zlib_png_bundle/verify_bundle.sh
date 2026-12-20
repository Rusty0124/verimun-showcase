#!/bin/sh
# verify_bundle.sh: the offline recheck of this bundle's pins (V1-V9). A POSIX sh with GNU coreutils (sha256sum -c
# --quiet is GNU's), tar, gzip, grep, sed, cut, sort, comm, cmp, find, mktemp. It never builds or runs bundle code.
# Usage: sh verify_bundle.sh --expect <fingerprint>    (run in the bundle's directory, or give it as the 3rd arg)
# It is itself in the bundle, so it cannot vouch for itself: do README.txt's four manual steps first.
set -u
if [ "$#" -lt 2 ] || [ "$1" != "--expect" ]; then
  echo "usage: sh verify_bundle.sh --expect <fingerprint> [bundle dir]" >&2
  exit 2
fi
EXPECT=$2
cd "${3:-$(dirname "$0")}" || exit 2
LC_ALL=C
export LC_ALL
FAILS=0
T=$(mktemp -d) || exit 2
trap 'rm -rf "$T"' EXIT INT TERM
h() { sha256sum "$1" | cut -d' ' -f1; }
# the one file withheld from the bundle (README.txt says why); V3 and V9 accept exactly it as absent, nothing else
W=stb9_stb10/STB9_STB10.md
K=rust/port/core
ok() { echo "PASS $1"; }
no() { echo "FAIL $1"; FAILS=$((FAILS + 1)); }

# V1: the fingerprint first; if it differs, nothing else runs
FP=$(h MANIFEST.sha256 2>/dev/null)
if [ "$FP" != "$EXPECT" ]; then
  echo "FAIL V1 the fingerprint: sha256 of MANIFEST.sha256 is ${FP:-missing}, not the expected value"
  echo "RESULT: FAIL (nothing else checked)"
  exit 1
fi
ok "V1 the fingerprint matches"

# V2: the manifest, and nothing in the bundle that it does not name
if grep -q '^\\' MANIFEST.sha256; then
  no "V2 a manifest line starts with a backslash"
elif ! sha256sum -c --quiet MANIFEST.sha256 >"$T/v2" 2>&1; then
  no "V2 sha256sum -c MANIFEST.sha256: $(head -3 "$T/v2" | tr '\n' ' ')"
else
  find . ! -type d ! -path ./MANIFEST.sha256 | sed 's|^\./||' | sort >"$T/f"
  cut -c67- MANIFEST.sha256 | sort >"$T/l"
  x=$(comm -23 "$T/f" "$T/l")
  if [ -n "$x" ]; then no "V2 not in the manifest: $(echo "$x" | head -3 | tr '\n' ' ')"; else ok "V2 the manifest names every file, and each matches"; fi
fi

# V3: run/ is the run's evidence, every file against run/SHA256SUMS but the one withheld, nothing extra
grep -v "^[0-9a-f]\{64\}  $W\$" run/SHA256SUMS >"$T/rsums"
if [ "$(grep -c "^[0-9a-f]\{64\}  $W\$" run/SHA256SUMS)" != 1 ]; then
  no "V3 run/SHA256SUMS does not list the withheld $W exactly once"
elif [ -e "run/$W" ]; then
  no "V3 run/$W is declared withheld but is present"
elif ! (cd run && sha256sum -c --quiet -) <"$T/rsums" >"$T/v3" 2>&1 || grep -q '^\\' run/SHA256SUMS; then
  no "V3 run/SHA256SUMS: $(head -3 "$T/v3" | tr '\n' ' ')"
else
  (cd run && find . ! -type d ! -path ./SHA256SUMS | sed 's|^\./||' | sort) >"$T/rf"
  cut -c67- "$T/rsums" | sort >"$T/rl"
  if cmp -s "$T/rf" "$T/rl"; then ok "V3 run/ is the run's evidence, every file but the withheld $W"; else no "V3 run/ and run/SHA256SUMS name different files"; fi
fi

# V4: the core
v4=""
sed 's|  core/|  |' "$K/core_SHA256SUMS" | (cd "$K" && sha256sum -c --quiet -) >/dev/null 2>&1 || v4="$v4 $K vs core_SHA256SUMS;"
mkdir "$T/core" && tar -xf "$K/core.tar" -C "$T/core" 2>/dev/null || v4="$v4 core.tar does not extract;"
cmp -s "$T/core/core/Cargo.toml" "$K/Cargo.toml" || v4="$v4 core.tar's Cargo.toml differs;"
cmp -s "$T/core/core/src/lib.rs" "$K/src/lib.rs" || v4="$v4 core.tar's lib.rs differs;"
grep -Eq "^pinned: .*/core\.tar sha256 $(h "$K/core.tar")\$" run/make_inputs/out.txt || v4="$v4 core.tar is not the pin run/make_inputs/out.txt names;"
grep -Eq "^pinned: .*/core_SHA256SUMS sha256 $(h "$K/core_SHA256SUMS")\$" run/make_inputs/out.txt || v4="$v4 core_SHA256SUMS is not the pin run/make_inputs/out.txt names;"
grep -Fq "core/Cargo.toml $(h "$K/Cargo.toml")" run/honest/out.txt || v4="$v4 Cargo.toml is not the one run/honest/out.txt names;"
grep -Fq "core/src/lib.rs $(h "$K/src/lib.rs")" run/honest/out.txt || v4="$v4 lib.rs is not the one run/honest/out.txt names;"
B='^// BEGIN GIVEN: stbi_fresh alloc + harness wire module'
E='^// END GIVEN: stbi_fresh alloc + harness wire module'
if [ "$(grep -c "$B" "$K/src/lib.rs")" = 1 ] && [ "$(grep -c "$E" "$K/src/lib.rs")" = 1 ]; then
  G=$(sed -n "\\|$B|,\\|$E|p" "$K/src/lib.rs" | sha256sum | cut -d' ' -f1)
  grep -Fq "the given region $G (as pinned)" run/honest/out.txt || v4="$v4 the given region's sha256 is not the one run/honest/out.txt names;"
else
  v4="$v4 the given region's markers do not each occur once;"
fi
if [ -n "$v4" ]; then no "V4 the core:$v4"; else ok "V4 the core is the pinned core the run checked (given region $G)"; fi

# V5: the C
v5=""
grep -Fxq "frozen evidence/stb/stb_inputs/stb-2c980bb.tar.gz sha256 $(h c/stb-2c980bb.tar.gz) (checked)" run/run.log || v5="$v5 the tarball is not run.log's frozen row;"
grep -Fxq "frozen evidence/stb/stb_inputs/c_SHA256SUMS sha256 $(h c/c_SHA256SUMS) (checked)" run/run.log || v5="$v5 c_SHA256SUMS is not run.log's frozen row;"
mkdir "$T/c" && gzip -dc c/stb-2c980bb.tar.gz | tar -xf - -C "$T/c" 2>/dev/null || v5="$v5 the tarball does not extract;"
(cd "$T/c/stb-2c980bb" && sha256sum -c --quiet -) <c/c_SHA256SUMS >/dev/null 2>&1 || v5="$v5 the extracted C vs c_SHA256SUMS;"
# the closing ")" ends the sha in the RESULT's "(stb_image.h sha256 <h>)"; the builder matches the same string
grep -Fq "stb_image.h sha256 $(h "$T/c/stb-2c980bb/stb_image.h" 2>/dev/null))" run/honest/out.txt || v5="$v5 stb_image.h is not the one run/honest/out.txt names;"
cmp -s "$T/c/stb-2c980bb/LICENSE" c/LICENSE || v5="$v5 c/LICENSE is not the tarball's;"
if [ -n "$v5" ]; then no "V5 the C:$v5"; else ok "V5 the C is the pinned C the run checked"; fi

# V6: the shim's four files and the stb_impl.c it includes, against run.log's "(checked)" rows
v6=""
for f in Cargo.toml Cargo.lock src/lib.rs c_fallback.c; do
  grep -Fxq "frozen verimun-check/ports/stb/shim/$f sha256 $(h "rust/shim/$f") (checked)" run/run.log || v6="$v6 $f;"
done
grep -Fxq "frozen verimun-check/driver/stb/stb_impl.c sha256 $(h rust/shim/stb_impl.c) (checked)" run/run.log || v6="$v6 stb_impl.c;"
# the unreachable list, shipped in record/, against its row
grep -Fxq "frozen tools/bundle/bv1_lists/stb_zlib_png_core_unreachable.tsv sha256 $(h record/stb_zlib_png_core_unreachable.tsv) (checked)" run/run.log || v6="$v6 record/stb_zlib_png_core_unreachable.tsv;"
if [ -n "$v6" ]; then no "V6 not run.log's frozen rows:$v6"; else ok "V6 the shim, its stb_impl.c and the unreachable list are the ones the run checked"; fi

# V7: the result
v7=""
cmp -s result/criteria.txt run/criteria.txt || v7="$v7 result/criteria.txt is not run/criteria.txt;"
while IFS= read -r l; do
  grep -Fxq -- "$l" run/criteria.txt || v7="$v7 a VERDICT.txt line is not in criteria.txt;"
done <result/VERDICT.txt
[ "$(grep -c '^VERDICT: ' result/VERDICT.txt)" = 1 ] || v7="$v7 VERDICT.txt has not exactly one VERDICT line;"
if [ -n "$v7" ]; then no "V7 the result:$v7"; else ok "V7 the result is the run's: $(grep '^VERDICT: ' result/VERDICT.txt)"; fi

# V8: the blind reveal against the commitment
R=$(h record/blind_reveal.patch)
C=$(sed -n 1p record/stb_blind_commitment.txt)
if [ "$R" = "$C" ] && cmp -s record/blind_reveal.patch run/blind_reveal.patch && sed -n 1p run/run.log | grep -Fq "blind commitment $C (committed)"; then
  ok "V8 the blind reveal is the committed plant ($C)"
else
  no "V8 the blind reveal's sha256 is not the commitment in record/ and run.log, or record/ and run/ differ"
fi

# V9: STB9_STB10.md, withheld: absent in both places, one sha256 in run/SHA256SUMS, record/ and PROVENANCE.txt
S=$(grep "^[0-9a-f]\{64\}  $W\$" run/SHA256SUMS | cut -c1-64)
P1=$(grep "^run/$W	" PROVENANCE.txt | cut -f3)
P2=$(grep "^record/STB9_STB10.md	" PROVENANCE.txt | cut -f3)
if [ -n "$S" ] && [ "$S" = "$(sed -n 1p record/STB9_STB10.sha256)" ] && [ "$S" = "$P1" ] && [ "$S" = "$P2" ] \
   && [ ! -e "run/$W" ] && [ ! -e record/STB9_STB10.md ]; then
  ok "V9 STB9_STB10.md is withheld, its sha256 $S listed in run/SHA256SUMS, record/ and PROVENANCE.txt"
else
  no "V9 STB9_STB10.md: present, or its sha256 differs between run/SHA256SUMS, record/STB9_STB10.sha256 and PROVENANCE.txt"
fi

if [ "$FAILS" = 0 ]; then echo "RESULT: PASS (V1-V9); fingerprint $FP"; exit 0; fi
echo "RESULT: FAIL ($FAILS of V2-V9 failed); fingerprint $FP"
exit 1
