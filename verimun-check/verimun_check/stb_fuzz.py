"""stb S-E, differential fuzzing (zlib + PNG; texts b r1 §S-E, plan condition 6). DRAFT.

- build: one libFuzzer binary per target (png, zlib), in the box: fuzz/stb/stb_fuzz.c (-DVMC_FUZZ_PNG or
  -DVMC_FUZZ_ZLIB) with fuzz/stb/oracle.c (the C's zero build, renamed oc_*) and the port side (the shim's staticlib
  and c_fallback.c), under ASan. The C halves are instrumented; the Rust staticlib is linked uninstrumented (a stable
  toolchain has no Rust ASan): memory errors inside the port's crate are not covered.
- seeds: the seed corpus: the pinned corpus's files (png) and seed 1's generated payloads (each target's own calls).
- run: libFuzzer for a fixed time, a fixed input size cap (-max_len) and a fixed libFuzzer seed, the working dir the
  run's flagged dir (stb_fuzz.c writes flagged inputs to "." when VMC_FUZZ_FLAGGED is unset; the box's environment
  list is not widened for it); crashes are libFuzzer's crash-* files there.
- judge: every flagged and crash input, as a script of the target's own calls, through check_stb's own comparison
  (forked workers, the rule's marks): a separate check run whose RESULT line is the judgement for STB.7. DIFFERENT or a
  port crash fails; OUT_OF_DOMAIN is counted. The in-process comparison is a filter only, and nothing here enters a
  graded run's seeds or corpus.
The time per target and the size cap come from the dev fuzz and go in the amendment; the fuzz sources freeze at F.
"""
import math
import pathlib
import re
import time

from . import box, check_stb, engine, gen_stb, runner
from .ports import stb_shim

ROOT = pathlib.Path(__file__).resolve().parents[1]
FUZZ = ROOT / "fuzz" / "stb"
TARGETS = {"png": "-DVMC_FUZZ_PNG", "zlib": "-DVMC_FUZZ_ZLIB"}
C_FLAGS = ("-std=gnu11", "-O1", "-g", "-fwrapv", "-ftrivial-auto-var-init=zero", "-fsanitize=address",
           "-fno-omit-frame-pointer")      # the project's fuzz C flags, with the zero build's stack
# a request over 2 GiB gets NULL from ASan (the C's own allocation-failure path, which the judge marks OUT_OF_DOMAIN as
# r5 section 3), so the run does not stop at libFuzzer's malloc limit; RSS and the single-malloc limit at 6 GiB
ASAN = "detect_leaks=0:abort_on_error=0:allocator_may_return_null=1:max_allocation_size_mb=2048"
RSS_MB = 6144
ARTIFACTS = ("crash-", "oom-", "timeout-", "leak-", "slow-unit-")      # libFuzzer's artifact files; all judged
PNG_CALLS = ("S stbi_load_from_memory {b} I0", "S stbi_info_from_memory {b}", "S stbi_is_16_bit_from_memory {b}")
ZLIB_CALLS = ("S stbi_zlib_decode_malloc {b}", "S stbi_zlib_decode_noheader_malloc {b}")
CALLS = {"png": PNG_CALLS, "zlib": ZLIB_CALLS}
# libFuzzer's own ways to end, under this file's flags (-error_exitcode=77 -timeout_exitcode=70 set in run(); ASan's
# exitcode 1 with abort_on_error=0; libFuzzer's OOM exit 71), each measured on clang 23.1.5 with a throwaway target:
# every one prints the final stats and, past 0, writes its artifact. Anything else (a signal, another code, no final
# stats, no artifact) is a run that did not complete: STB.7 fails closed (an operator
# ruling; the rehearsal's runs were killed by the box's 600 CPU s, exit 137, no final stats).
OWN_EXITS = {0: ("its time ran out", ()), 1: ("ASan's report", ("crash-",)), 70: ("a timeout", ("timeout-",)),
             71: ("out of memory", ("oom-",)), 77: ("a deadly signal it caught", ("crash-",))}
CPU_OVER = 600      # the S-E box's CPU limit is the run's time plus this (1800 + 600); every other box keeps 600
# the code-review fixes (an operator ruling):
# #4: libFuzzer's per-input -timeout, set under CPU_OVER, so a hang ends as libFuzzer's own timeout-* (exit 70) and not
# as a box kill; #2: the full time is fuzzed. A segment that ends early on a finding keeps its artifact and libFuzzer is
# restarted on the same corpus dir, same flags, a new seed (the first seed + the segment's number), for the time left,
# until the summed time is used; past MAX_SEGMENTS, the run is NOT COMPLETED. Measured on clang 23.1.5 with a
# throwaway target: a restart reloads the corpus dir (the crashing input is never in it), and an exit-0 run's wall is at
# least its -max_total_time.
TIMEOUT_S = 300
MAX_SEGMENTS = 1000


class FuzzError(RuntimeError):
    """A fuzz step that could not run."""


def _cc(private, work, argv, name, readonly):
    r = runner.run(box.command(private, work, argv, {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"},
                               writable=[work], readonly=readonly, asan=True), 900, work / f"{name}.out",
                   work / f"{name}.err")
    if r["outcome"] != "returned" or r["exit"] != 0:
        raise FuzzError(f"FAIL [S-E] {name} did not build ({work / (name + '.err')})")


def build(work, c_dir, shim_work, private):
    """shim_work: a dir stb_shim.prepare filled (the pinned core and the shim crate); the staticlib is built there.
    Returns {target: binary}."""
    work, c_dir = pathlib.Path(work), pathlib.Path(c_dir)
    work.mkdir(parents=True, exist_ok=True)
    (_, lib), libs = stb_shim.build(shim_work, c_dir, private)      # its c_fallback.o is the plain one; rebuilt below
    cc = engine._which("clang")      # libFuzzer is clang's; every object of the fuzz binary is built by it (the project's fuzz C flags)
    ro = [FUZZ, check_stb.IMPL.parent, stb_shim.SHIM, c_dir, pathlib.Path(lib).parent]
    inc = [f"-I{check_stb.IMPL.parent}", f"-I{c_dir}"]
    # both C halves carry libFuzzer's coverage feedback (fuzzer-no-link): dev run (d)'s first try had it on the harness
    # alone (cov 10-12), so the fuzzer could not steer into the C's or the fallback's code
    fl = (*C_FLAGS, "-fsanitize=fuzzer-no-link")
    _cc(private, work, [cc, *fl, *inc, "-c", str(FUZZ / "oracle.c"), "-o", str(work / "oracle.o")], "oracle", ro)
    _cc(private, work, [cc, *fl, *inc, "-c", str(stb_shim.SHIM / "c_fallback.c"), "-o", str(work / "c_fallback.o")],
        "c_fallback", ro)
    out = {}
    for t, d in TARGETS.items():
        b = work / f"fuzz_{t}"
        _cc(private, work, [cc, *C_FLAGS, "-fsanitize=fuzzer", d, *inc, str(FUZZ / "stb_fuzz.c"), str(work / "oracle.o"),
                            str(work / "c_fallback.o"), str(lib), "-lm", *libs, "-o", str(b)], f"fuzz_{t}", ro)
        out[t] = b
    return out


_B = re.compile(r"\bB(\d+):([0-9a-f]+|-)")


def payloads(script, target):
    """The payloads of the target's own calls in a check script (seed 1's generated inputs), deduplicated in order."""
    want = ("stbi_load_from_memory", "stbi_load_16_from_memory", "stbi_info_from_memory", "stbi_is_16_bit_from_memory",
            "stbi_load_from_callbacks", "stbi_info_from_callbacks") if target == "png" else (
        "stbi_zlib_decode_malloc", "stbi_zlib_decode_noheader_malloc", "stbi_zlib_decode_malloc_guesssize",
        "stbi_zlib_decode_malloc_guesssize_headerflag", "stbi_zlib_decode_buffer", "stbi_zlib_decode_noheader_buffer")
    seen, out = set(), []
    for line in script.splitlines():
        parts = line.split(" ", 2)
        if len(parts) < 3 or parts[0] != "S" or parts[1] not in want:
            continue
        m = _B.search(parts[2])
        if m:
            b = b"" if m.group(2) == "-" else bytes.fromhex(m.group(2))
            if b not in seen:
                seen.add(b)
                out.append(b)
    return out


def seeds(dst, target, corpus_root, n_generated):
    """The seed corpus at dst: the pinned corpus's files (png only) and seed 1's generated payloads. Returns the count."""
    dst = pathlib.Path(dst)
    dst.mkdir(parents=True, exist_ok=False)
    items = []
    if target == "png" and corpus_root:
        items += [b for _, b in gen_stb.corpus_inputs(corpus_root)]
    items += payloads(gen_stb.generate(1, n_generated), target)
    for i, b in enumerate(items):
        (dst / f"seed_{i:06d}").write_bytes(b)
    return len(items)


def run(binary, seed_dir, flagged, private, max_len, seconds, libfuzzer_seed, segment=0):
    """One libFuzzer run (one segment) of a fixed time; flagged inputs and crash-* files land in `flagged`, its output
    in fuzz.<segment>.out/.err there. Segment 0 makes `flagged` and the corpus dir; later segments reuse them. Returns
    runner's result."""
    flagged = pathlib.Path(flagged)
    corpus = flagged.parent / f"{flagged.name}_corpus"
    if segment == 0:
        flagged.mkdir(parents=True, exist_ok=False)
        corpus.mkdir()
    elif not (flagged.is_dir() and corpus.is_dir()):
        raise FuzzError(f"FAIL [S-E] segment {segment}: no earlier segment's dirs at {flagged}")
    argv = [str(binary), f"-max_len={int(max_len)}", f"-max_total_time={int(seconds)}", f"-seed={int(libfuzzer_seed)}",
            f"-timeout={TIMEOUT_S}", f"-rss_limit_mb={RSS_MB}", f"-malloc_limit_mb={RSS_MB}", "-error_exitcode=77",
            "-timeout_exitcode=70", f"-artifact_prefix={flagged}/", "-print_final_stats=1", str(corpus), str(seed_dir)]
    return runner.run(box.command(private, flagged, argv, {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C",
                                                           "TMPDIR": "/tmp", "ASAN_OPTIONS": ASAN},
                                  writable=[flagged, corpus], readonly=[binary, seed_dir], asan=True,
                                  cpu=int(seconds) + CPU_OVER),
                      int(seconds) + CPU_OVER, flagged / f"fuzz.{segment}.out", flagged / f"fuzz.{segment}.err")


def final_stats(err_text):
    """libFuzzer's -print_final_stats lines (stat::name: value) as {name: value}."""
    return {l.split(":")[2].strip(): l.split(":", 3)[3].strip() for l in err_text.splitlines()
            if l.startswith("stat::") and l.count(":") >= 3}


def run_status(r, err_text, flagged, seconds, since=None):
    """(ended by itself, why) for one libFuzzer segment: only when libFuzzer ended by itself (OWN_EXITS) with its final
    stats, a 0 exit no earlier than its time, and any other own exit with its artifact in `flagged` (written at or after
    `since`, a time.time(), when given: artifacts are named by content, so a re-found one is rewritten). r: runner's
    result. A segment killed by a signal (the rehearsal's exit 137), by the wall clock, or with no final stats did not.
    Whether the target's full time was fuzzed is fuzz_target's."""
    ex = r.get("exit")
    if r.get("outcome") == "timed out":
        return False, f"killed at the wall-clock limit ({r.get('wall')} s)"
    if not isinstance(ex, int):
        return False, f"no exit code ({ex!r})"
    if ex < 0 or ex >= 128:
        return False, f"ended by signal {-ex if ex < 0 else ex - 128} (exit {ex})"
    if ex not in OWN_EXITS:
        return False, f"exit {ex}, not one of libFuzzer's own ({', '.join(map(str, sorted(OWN_EXITS)))})"
    if "number_of_executed_units" not in final_stats(err_text):
        return False, f"exit {ex} with no final stats"
    what, prefixes = OWN_EXITS[ex]
    if ex == 0 and float(r.get("wall") or 0) < int(seconds):
        return False, f"exit 0 after {r.get('wall')} s, under the {int(seconds)} s set"
    if prefixes and not any(p.is_file() and p.name.startswith(prefixes) and (since is None or p.stat().st_mtime >= since)
                            for p in pathlib.Path(flagged).iterdir()):
        return False, f"exit {ex} ({what}) with no {'/'.join(x + '*' for x in prefixes)} artifact"
    return True, f"exit {ex}, {what}; final stats present"


def fuzz_target(t, binary, seed_dir, flagged, private, max_len, seconds, fuzz_seed, log=print,
                max_segments=MAX_SEGMENTS):
    """#2: libFuzzer on one target until `seconds` of fuzzing are used, in segments (see TIMEOUT_S's note). Each
    segment is logged ("S-E <t> segment <k>: …"). Returns (completed, why): completed only when every segment ended by
    itself with its final stats (run_status) and the segments' summed wall is at least `seconds`."""
    used, k = 0.0, 0
    while used < int(seconds):
        if k >= max_segments:
            return False, f"the cap of {max_segments} segments reached with {used:.1f} of {int(seconds)} s fuzzed"
        seg_s = max(1, math.ceil(int(seconds) - used))
        seed = (int(fuzz_seed) + k) % (1 << 31)
        since = time.time()
        r = run(binary, seed_dir, flagged, private, max_len, seg_s, seed, segment=k)
        err = (pathlib.Path(flagged) / f"fuzz.{k}.err").read_text(errors="replace")
        ok, why = run_status(r, err, flagged, seg_s, since=since)
        stats = final_stats(err)
        log(f"S-E {t} segment {k}: libFuzzer seed {seed}, -max_total_time {seg_s}; {r.get('outcome')} exit "
            f"{r.get('exit')}; runs {stats.get('number_of_executed_units', '?')}, "
            f"{stats.get('average_exec_per_sec', '?')}/s, peak RSS {stats.get('peak_rss_mb', '?')} MB; wall "
            f"{r.get('wall')} s; {'ended by itself' if ok else 'NOT ended by itself'} — {why}")
        if not ok:
            return False, f"segment {k}: {why} ({used:.1f} of {int(seconds)} s fuzzed before it)"
        used += float(r.get("wall") or 0)
        k += 1
    return True, (f"{k} segment(s), {used:.1f} s fuzzed of {int(seconds)} s; every segment ended by itself with its "
                  "final stats")


# the judge's case numbers: past the corpus's (gen_stb.corpus_script from 1,000,000, 264 files) and under the
# driver's limit of 1 << 20 (dev run (d) at a1f8048: 2,000,000 was refused as a malformed script line)
JUDGE_BASE = 1_040_000


def judge_script(files, target):
    """Every flagged or artifact input as one case of the target's own calls, numbered from JUDGE_BASE."""
    out = []
    for i, f in enumerate(sorted(files)):
        b = gen_stb.B(pathlib.Path(f).read_bytes())
        if JUDGE_BASE + i >= 1 << 20:
            raise FuzzError(f"FAIL [S-E] more flagged inputs than the driver's case range holds ({len(files)})")
        out.append(f"C {JUDGE_BASE + i}")
        out += [c.format(b=b) for c in CALLS[target]]
    return ("\n".join(out) + "\n") if out else ""


def judge(flagged_dirs, c_dir, port_shim, work, log=print):
    """check_stb's own comparison over every flagged and crash input of each target's run: a separate check run, no
    generated seeds and no corpus. Its RESULT line is not the judgement (with no generated seed it fails HF-H3 by
    construction); the judgement is each fuzz job's own verdict counts and the shim's FAIL events, printed as
    `S-E JUDGEMENT: <target>: …` lines: FAIL when any case is DIFFERENT (a port crash is DIFFERENT) or the job was not
    compared. flagged_dirs: {target: dir}. Returns 0 when every target's judgement passes, 1 otherwise."""
    jobs = []
    for t, d in flagged_dirs.items():
        files = [p for p in pathlib.Path(d).iterdir()
                 if p.is_file() and (p.name.startswith(f"{t}-") and p.suffix == ".bin" or p.name.startswith(ARTIFACTS))]
        log(f"S-E judge: {t}: {len(files)} flagged or crash input(s) from {d}")
        if files:
            jobs.append((f"fuzz {t}", judge_script(files, t), len(files)))
    lines = []

    def keep(s):
        lines.append(s)
        log(s)
    check_stb.run(c_dir, [], work=work, log=keep, port_shim=port_shim, extra_jobs=jobs)
    ok = True
    for where, _, n in jobs:
        counts = next((l for l in lines if l.startswith(f"{where}: {n} cases: ")), None)
        shim_fail = sum(1 for l in lines if l.startswith("FAIL [S-shim]") and f"({where} case " in l)
        incon = [l for l in lines if l.startswith(f"FAIL INCONCLUSIVE ({where})")]
        diff = re.search(r"\bDIFFERENT (\d+)", counts or "")
        bad = counts is None or bool(incon) or (diff and int(diff.group(1)) > 0) or shim_fail > 0
        ok = ok and not bad
        log(f"S-E JUDGEMENT: {where[5:]}: {'FAIL' if bad else 'PASS'} — {n} input(s); "
            f"{counts.split(' cases: ', 1)[1] if counts else 'not compared'}; shim FAIL events {shim_fail}"
            + (f"; {incon[0]}" if incon else ""))
    return 0 if ok else 1


def run_all(c_dir, corpus_root, core_root, core_sums, work, seconds, max_len, log=print, fuzz_seed=None):
    """S-E, end to end (STB.7; the run-of-record script text r2): build, the seed corpus (seed 1's 1,000 generated
    cases' payloads, and for png the pinned corpus), one libFuzzer run per target of `seconds` (the libFuzzer seed drawn
    here by secrets unless given, and logged), then the judge. Prints each target's `S-E JUDGEMENT` line and a last
    line `STB.7 FUZZ: PASS|FAIL — …`. Returns 0 PASS, 1 FAIL."""
    import secrets
    work = pathlib.Path(work).resolve()
    work.mkdir(parents=True, exist_ok=False)
    priv = work / "private"
    priv.mkdir()
    fuzz_seed = secrets.randbits(31) if fuzz_seed is None else fuzz_seed
    log(f"S-E: {seconds} s per target, -max_len {max_len}, -timeout {TIMEOUT_S} s per input, libFuzzer seed {fuzz_seed} "
        f"(drawn at the run; segment k's seed is it + k)")
    try:
        stb_shim.prepare(core_root, core_sums, work / "shim", log=log)
        bins = build(work / "build", c_dir, work / "shim", priv)
        flagged, incomplete = {}, []
        for t, b in bins.items():
            n = seeds(work / f"seeds_{t}", t, corpus_root, 1000)
            log(f"S-E {t}: {n} seed inputs; -timeout {TIMEOUT_S} s per input")
            done, why = fuzz_target(t, b, work / f"seeds_{t}", work / f"flagged_{t}", priv, max_len, seconds,
                                    fuzz_seed, log=log)
            log(f"S-E RUN: {t}: {'completed' if done else 'NOT COMPLETED'} — {why}")
            if not done:
                incomplete.append(f"{t} ({why})")
            flagged[t] = work / f"flagged_{t}"
        # the judge runs on whatever each run left, completed or not
        rc = judge(flagged, c_dir, {"core_root": core_root, "core_sums": core_sums}, work / "judge", log=log)
    except (FuzzError, RuntimeError, OSError, ValueError) as e:
        log(f"STB.7 FUZZ: FAIL — not run to the end: {e}")
        return 1
    if incomplete:
        log(f"STB.7 FUZZ: FAIL — libFuzzer's run did not complete: {'; '.join(incomplete)} (the S-E RUN lines above)")
        return 1
    log(f"STB.7 FUZZ: {'PASS' if rc == 0 else 'FAIL'} — both runs completed, each its full time (the S-E RUN lines "
        "above); every flagged and artifact input of every segment judged by the check's own comparison (the S-E "
        "JUDGEMENT lines above)")
    return rc
