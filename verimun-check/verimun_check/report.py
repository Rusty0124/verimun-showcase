"""The report and the RESULT line (B7, R6, BV1.12, amendment 1 (5)).

RESULT is PASS only when every claimed function ran, nothing diverged, no named FAIL was printed, and the claimed set
is not empty. (A run whose two sides cover different cases is INCONCLUSIVE, a named FAIL here.) It always states what it covers and what it does not.
"""

DOES_NOT_COVER = ("inputs outside BV1's generators and your corpus", "the functions your C keeps",
                  "the seller's shim (not built; link BV1's tested build instead)",
                  "NULL-argument behaviour (it comes from BV1's glue, mirroring the C, not from the core)",
                  "address-dependent behaviour (seen only by chance)",
                  "a claimed function's code copied into your C by the compiler despite BV1's no-inline flags "
                  "(prevented by the flags; direct local calls are checked; copies cannot be proven absent by inspection)",
                  "regions on BV1's unreachable list (exempt by their reason, not proven unreachable in your core)",
                  "compiler soundness", "performance")


def result_line(*, fails, c_path, c_sha256, cases, claimed, exercised, kept, seeds, tested_build, coverage, mode,
                first_divergence=None, not_run=(), not_graded=(), does_not_cover=None):
    """fails: named FAIL lines; claimed: functions compared; exercised: how many of them have at least one graded
    case (HF-H3; required, so no caller prints "k of k" by default); kept: functions that stay the buyer's C;
    first_divergence: (function, input) of the first DIFFERENT, if any; not_run: NOT RUN lines; not_graded: what was
    off or loosened (HF-H3's looser --ood-max; HF-H4's floors): a run that would have passed is NOT GRADED, never a
    line starting `RESULT: PASS`. A FAIL stays a FAIL. does_not_cover: the clause's items; None is cJSON's (BV1's)
    DOES_NOT_COVER (stb_image passes its own)."""
    k = len(claimed)
    scope = (f"your C ({c_path}, sha256 {c_sha256}); {cases} generated cases; {exercised} of {k} claimed functions exercised "
             f"({', '.join(sorted(claimed)) or 'none'}); stays your C: {len(kept)} ({', '.join(sorted(kept)) or 'none'}); "
             f"seeds {', '.join(str(s) for s in seeds)}; mode {mode}; tested build: {tested_build}; {coverage}; "
             f"it does not cover {', '.join(DOES_NOT_COVER if does_not_cover is None else does_not_cover)}")
    if k == 0:
        fails = list(fails) + ["FAIL nothing claimed"]
    elif not any(f.startswith("FAIL [HF-H3]") for f in fails):      # HF-H3, here too: never a PASS without them
        if cases == 0:
            fails = list(fails) + ["FAIL [HF-H3] no graded case"]
        elif exercised < k:
            fails = list(fails) + [f"FAIL [HF-H3] {k - exercised} of {k} claimed functions: 0 graded cases"]
    if first_divergence:
        fn, inp = first_divergence
        return f"RESULT: FAIL — first divergence in {esc(fn, 80)} on input {esc(inp)}; {scope}"
    if fails or not_run:
        return f"RESULT: FAIL — {len(fails)} named FAIL(s), {len(not_run)} NOT RUN; {scope}"
    if not_graded:
        return f"RESULT: NOT GRADED — it would have passed, but these floors were off: {'; '.join(not_graded)}; {scope}"
    return f"RESULT: PASS — the port matched {scope}"


def esc(b, cap=200):
    """An input or value for a report or RESULT line: printable ASCII as itself (backslash doubled), every other byte
    as \\xNN, at most `cap` bytes, then the total length. Inputs are binary and may be large."""
    if isinstance(b, str):
        b = b.encode("utf-8", "surrogatepass")
    out = []
    for c in b[:cap]:
        out.append("\\\\" if c == 0x5C else chr(c) if 0x20 <= c < 0x7F else f"\\x{c:02x}")
    return "".join(out) + (f"...({len(b)} bytes)" if len(b) > cap else "")


def skip_lines(counts):
    """The report's per-function skip counts: (call, reason) -> n, one line each, most frequent first."""
    return [f"skipped {n:6d}  {call}: {reason}" for (call, reason), n in sorted(counts.items(), key=lambda kv: -kv[1])]
