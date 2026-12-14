# toy bundle mode: what BV1's glue takes each pinned core item to mean, and the toy's compare rule

BV1 amendment 1 (4), and T-B6 (the toy's honest PASS and planted FAIL). Written before the glue, for review.

## The pin

Copied from the scaffold stub the pipeline makes at commit d8e069b from tools/target/fixtures/toy/api.toml (sha256
e579b51bce9b691d25b043bc41c28ece2eda6c3df2ca6b4b24270ff04eeb7fe4); that stub's lib.rs has sha256
8cea78d9061ab826ff7a2b5bd733697e430c6676eadfc274b7e7bec36013701e (RT1.1c run 4's evidence, fa545a3). BV1 never reads a
bundle's stub_core, api.toml or shim.

## The functions

| Core | C function (toy.h) | The glue |
|---|---|---|
| `toy_checksum(data)` | `uint32_t toy_checksum(const uint8_t *data, size_t n)` | `data[0..n)`; the value |
| `toy_utf8_valid(data)` | `int toy_utf8_valid(const uint8_t *s, size_t n)` | `s[0..n)`; the value |
| `toy_rle_encode(input, cap)` | `int toy_rle_encode(const uint8_t *in, size_t n, uint8_t *out, size_t cap)` | `in[0..n)`, `cap`; `Transformed{ret, out}`: returns `ret`; when `ret >= 0`, writes `out` (which must be exactly `ret` bytes, and `ret <= cap`, or the glue aborts: DIFFERENT) to `out[0..ret)`; when `ret < 0`, writes nothing |
| `toy_rle_decode(input, cap)` | `int toy_rle_decode(...)` | as for encode |

A NULL pointer with `n > 0` is outside the toy's domain (toy.h does not allow it), so the glue never receives one. The
claimed set is at most these 4.

## The toy's compare rule (the cJSON rule's sections 0 and 1, applied to four byte functions)

Per call (the reviewer's ruling, option (b)): the return value as a full integer. When `ret >= 0`, every byte of
`out[0..cap)` (pre-filled with the same canary on both sides) and the guard bytes after it are compared strictly. When
`ret < 0`, the return value and the guard bytes are graded; the bytes of `out[0..cap)` are recorded side by side and
counted per function, not graded. The report shows that count under its own heading, "error-path output differs: the C
leaves partial output, the translation writes none (the scaffold's API defines no output on error)", and the
does-not-cover list names "the contents of out when a toy function fails".
Why: toy.c writes pairs (encode) and runs (decode) before it finds that the next one does not fit, then returns -1 or -3
with those bytes left in `out`. The scaffold's `Transformed` defines no output for `ret < 0`, so through this glue an
honest core leaves the canary there.
Outcome classes, OUT_OF_DOMAIN, the RD4-9 repeat and the ASan pass are the cJSON rule's.
