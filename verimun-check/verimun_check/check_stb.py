"""The stb_image check (DRAFT, not the graded check): stb_image's C against a port, on generated seeds and the pinned
corpus, under build/review/STB_compare_rule_DRAFT_r3.md.

Before any translation exists, the port side can be a C build of its own (port_c_dir: a directory holding an
stb_image.h). That gives the self-test: the pinned C on both sides must PASS. A copy with a one-line planted change
must FAIL with a first divergence (tests/test_check_stb.py). Later the port side is a translated core behind a shim
(port_objects), linked with the same driver.

The rule's section 2 "C": driver/stb/stb_impl.c, compiled with clang -O2 -fwrapv and a zeroed stack (the zero build),
plus a second "pattern" build (a pattern-filled heap and stack). A case whose C answer differs between the two builds
is OUT_OF_DOMAIN: "the C reads uninitialised memory".

S-A (the pre-registration's section 1): the comparison runs in its own process (engine.compare_files, compare_proc.py,
T-B13), which applies the rule's recorded-only reduction itself (verimun_check.reduce.stb). The rule's C-only marks
(the pattern build's uninitialised reads, r5's allocator NULLs) are made here over the two C builds' records.
Not here yet: the ASan pass (S-B), coverage (S-C), the mutation sample (S-D) and fuzzing (S-E). The RESULT line says
"dev".
"""
import collections
import json
import pathlib
import re
import secrets
import shutil
import tempfile
import time

from . import box, canary, dev_common, engine, gen_stb, pins, records, reduce, report, runner

ROOT = pathlib.Path(__file__).resolve().parents[1]
DRIVER = ROOT / "driver" / "stb" / "driver.c"
IMPL = ROOT / "driver" / "stb" / "stb_impl.c"
CLAIMED = ["stbi_load_from_memory", "stbi_load_16_from_memory", "stbi_loadf_from_memory", "stbi_load_from_callbacks",
           "stbi_load", "stbi_load_from_file", "stbi_info_from_memory", "stbi_info_from_callbacks",
           "stbi_info_from_file", "stbi_is_16_bit_from_memory", "stbi_is_hdr_from_memory", "stbi_failure_reason",
           "stbi_zlib_decode_malloc", "stbi_zlib_decode_malloc_guesssize",
           "stbi_zlib_decode_malloc_guesssize_headerflag", "stbi_zlib_decode_noheader_malloc",
           "stbi_zlib_decode_buffer", "stbi_zlib_decode_noheader_buffer"]      # what the zlib_png family calls
FLAGS = ("-std=gnu11", "-O2", "-fwrapv")
# texts b r1 (the reviewer's Q1): with the hybrid shim, these two stay the C ("stays your C"), never claimed or counted
KEPT_C = ("stbi_loadf_from_memory", "stbi_is_hdr_from_memory")


# ---- stb's floors (texts b r1 §b6: check_li's #252-#254, carried over; DRAFT until the amendment)
STB_OOD = {"ood_max": (5.0, "stb_image's own until its amendment (texts b r1 §b6): HF-H3's default kept")}
STB_FLOORS = (("corpus_root", "--corpus-root", False), ("unreachable", "--unreachable", False), ("n_min", "--n-min", True),
              ("budget_min", "--budget-min", True), ("c_sums", "--c-sums", False), ("port_sums", "--core-sums", False),
              ("lock_sha256", "--lock-sha256", False))
STB_DOES_NOT_COVER = (
    "inputs other than the check's generated inputs (the zlib and PNG family) and the pinned upstream test images",
    "the formats outside zlib and PNG",
    "threads (the _thread setters are compared as setters)",
    "the SIMD paths (the C is built without them)",
    "platforms other than x86-64 Linux",
    "builds of the C other than the check's fixed zero and pattern builds",
    "behaviour inside the OUT_OF_DOMAIN classes (the C reads uninitialised memory, the C's allocator returned NULL, the "
    "C did not return)",
    "the port's behaviour when its allocator refuses (not exercised; such cases are OUT_OF_DOMAIN, as the C's allocator "
    "would return NULL too)",
    "the port side's own allocation failure (the shim returns NULL with no reason set; only when malloc fails)",
    "a read callback that returns a negative count (the C uses it, which is undefined behaviour; the generator never "
    "produces one)",
    "stbi_zlib_decode_buffer and stbi_zlib_decode_noheader_buffer with a NULL output and a positive length (the C "
    "writes through NULL)",
    "stbi_zlib_decode_malloc_guesssize and stbi_zlib_decode_malloc_guesssize_headerflag with initial_size 0 on a "
    "stream with output (the C loops forever)",
    "a req_comp outside 0 to 4 (excluded by the pre-registered compare rule r5, rule 3)",
    "memory errors inside the port's Rust core (the sanitizer pass and the fuzzing instrument the C halves; the Rust is "
    "linked without sanitizers)",
    "regions inside the core's given region (excluded by its markers) and regions on the port's unreachable list (each "
    "listed with its reason)",
    "secrecy of the corpus (the upstream test images are public; the seeds drawn at each run are the blind part)",
    "address-dependent behaviour (seen only by chance)", "compiler soundness", "performance")


SAN_FLAGS = ("-fsanitize=address,undefined", "-fno-omit-frame-pointer")      # S-B (#236): both sides of the pass
# S-B's run options: halt at a report; allocator_may_return_null keeps the C's own NULL for a request no machine grants
# (r5 erratum E1: graded, not a sanitizer report)
SAN_ENV = {"ASAN_OPTIONS": "detect_leaks=0:abort_on_error=0:halt_on_error=1:allocator_may_return_null=1",
           "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1"}


def c_impl(work, c_dir, private, pattern=False, san=False):
    """The rule's section 2 C object from c_dir's stb_image.h, in the box. Returns its path. san: S-B's ASan and UBSan
    form of the zero build (#236)."""
    work = pathlib.Path(work)
    work.mkdir(parents=True, exist_ok=True)
    out = work / ("stb_impl_pattern.o" if pattern else "stb_impl_san.o" if san else "stb_impl.o")
    argv = [engine._cc(), *FLAGS, "-ftrivial-auto-var-init=" + ("pattern" if pattern else "zero"),
            *(["-DVMC_PATTERN"] if pattern else []), *(SAN_FLAGS if san else ()), f"-I{c_dir}", "-c", str(IMPL),
            "-o", str(out)]
    r = runner.run(box.command(private, work, argv, {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"},
                               writable=[work], readonly=[IMPL.parent, pathlib.Path(c_dir)]),
                   600, work / f"{out.stem}.out", work / f"{out.stem}.err")
    if r["outcome"] != "returned" or r["exit"] != 0 or not out.exists():
        raise RuntimeError(f"FAIL [stb-build] the C object did not build ({work / (out.stem + '.err')})")
    return out


ALLOC_NULL = "the C's allocator returned NULL"      # rule r5 section 3


# The recorded-only fields leave both sides by one definition, used by the separate comparison process (S-A, T-B13)
# and here for the two C builds' own marks (the pattern build's uninitialised reads, r5's allocator NULLs).
graded = reduce.stb


LEAK_DETAIL = re.compile(r"^step \d+ <end>: obs\.live_blocks$")
C_LEAK = "C leak on an error path"      # r5 erratum E2 (DECISIONS #260)


def _end_obs(case):
    return next((obs for call, obs in case["steps"].values() if call == "<end>"), {})


def leak_rule(res, o, p):
    """r5 erratum E2 (DECISIONS #260, Lance's yes 2026-12-18T09:01:01Z). A case whose only difference is <end>'s
    live_blocks (compare_case's first divergence there, so every step before it was SAME), which holds a call that
    failed on both sides with the same ret and reason (a step recording "fr"), and where the port's live_blocks is
    below the C's (the port frees what the C leaks): recorded as a divergence, C_LEAK, and graded SAME. The port above
    the C stays DIFFERENT, as does a case with no failed call. Changes res in place; returns [(case, C, port)]."""
    out = []
    for i, (v, d) in list(res["verdicts"].items()):
        if v != records.DIFFERENT or not LEAK_DETAIL.match(str(d)) or i not in o or i not in p:
            continue
        c_lb, p_lb = _end_obs(o[i]).get("live_blocks"), _end_obs(p[i]).get("live_blocks")
        failed = any(isinstance(obs, dict) and "fr" in obs and call != "stbi_failure_reason"
                     for call, obs in o[i]["steps"].values())
        if isinstance(c_lb, int) and isinstance(p_lb, int) and p_lb < c_lb and failed:
            res["verdicts"][i] = (records.SAME, f"{C_LEAK} (r5 E2): C live_blocks {c_lb}, port {p_lb}")
            out.append((i, c_lb, p_lb))
    return out


def mark_alloc_null(res, o, q):
    """Rule r5 section 3: a case where the C's allocator returned NULL (in the zero build o or the pattern build q) is
    OUT_OF_DOMAIN with ALLOC_NULL. Returns how many cases it marked."""
    n = 0
    for i, (v, _) in list(res["verdicts"].items()):
        if v != records.OUT_OF_DOMAIN and (o.get(i, {}).get("alloc_null", 0) > 0 or q.get(i, {}).get("alloc_null", 0) > 0):
            res["verdicts"][i] = (records.OUT_OF_DOMAIN, ALLOC_NULL)
            n += 1
    return n


def _side(worker, sc, out, priv, side, keys, other, timeouts=None):
    r = engine.run_worker(worker, sc, out, priv, timeouts=timeouts)
    if r.get("exit") != 0:
        err = pathlib.Path(str(out) + ".err")
        tail = err.read_text(errors="replace").strip().splitlines()[-1:] if err.exists() else []
        raise RuntimeError(f"the {side} worker exited {r.get('exit')} ({report.esc(' '.join(tail), 160)})")
    try:
        return records.load(out, side, *keys, forbidden_canaries=(other,))[0]
    except records.RecordError as e:
        raise RuntimeError(f"the {side} record does not load ({e})")


def run(c_dir, seeds, cases=1000, families=("zlib_png",), port_c_dir=None, port_objects=None, corpus_root=None,
        work=None, log=print, port_san_objects=None, port_cov=None, unreachable=None, port_shim=None, extra_jobs=(),
        dev=None):
    """port_san_objects: S-B's ASan and UBSan build of the port's objects. When the port side is a C build here
    (port_c_dir, or c_dir), the check makes it; for given port_objects without it, the sanitizer pass is NOT RUN.
    port_cov (S-C, #238): {"crate": the port's Rust crate dir (a staticlib), "lib": its library's file name, "wraps":
    the stb symbols it takes over through the linker's --wrap (the stand-in), or [] (a port that defines them)};
    unreachable: stb's unreachable list (function, text, occurrence, reason) for the Rust core's regions.
    port_shim (texts b r1, b3 r2): {"core_root": the pinned core unpacked (core/Cargo.toml, core/src/lib.rs),
    "core_sums": its core_SHA256SUMS}: the port side is that core behind the hybrid shim (ports/stb_shim.py).
    extra_jobs: [(where, script, cases)] compared after the seeds and the corpus (S-E's judge only; never generated
    seeds or corpus, so HF-H3's exercised count does not include them)."""
    c_dir = pathlib.Path(c_dir).resolve()
    tmp = None
    if work is None:
        tmp = tempfile.mkdtemp(prefix="vmc-stb-")
        work = tmp
    w = pathlib.Path(work).resolve()
    priv = w / "private"
    priv.mkdir(parents=True, exist_ok=True)
    try:
        return _run(c_dir, seeds, cases, families, port_c_dir, port_objects, corpus_root, w, priv, log, port_san_objects,
                    port_cov, unreachable, port_shim, extra_jobs, dev)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def _run(c_dir, seeds, cases, families, port_c_dir, port_objects, corpus_root, w, priv, log, port_san_objects=None,
         port_cov=None, unreachable=None, port_shim=None, extra_jobs=(), dev=None):
    t0 = time.monotonic()
    fails = []
    c_sha = canary.sha256_file(c_dir / "stb_image.h")
    log(f"stb_image check; your C {c_dir} (stb_image.h sha256 {c_sha})")
    if port_shim is not None and not port_shim.get("core_sums"):      # the reviewer's condition on 64b403d
        fails.append("FAIL [stb-port] no core_SHA256SUMS given: the check runs only on the pinned core, checked "
                     "against its sums (S-D's mutant copies never come through here)")
        return _result(fails, 0, 0, seeds, "not built", c_dir, c_sha, log, dev=dev)
    try:
        oz = c_impl(w / "oracle", c_dir, priv)
        op = c_impl(w / "oracle_p", c_dir, priv, pattern=True)
        pdir = None
        libs = ()
        if port_shim is not None:
            from .ports import stb_shim
            stb_shim.prepare(port_shim["core_root"], port_shim["core_sums"], w / "port", log=log)
            port_objects, libs = stb_shim.build(w / "port", c_dir, priv)
            if port_san_objects is None:      # S-B for the shim: c_fallback under the sanitizers, the Rust as built
                port_san_objects = [stb_shim.build_san(w / "port", c_dir, priv), port_objects[1]]
            log(f"the port side: the pinned core behind the hybrid shim; its native libs (the toolchain's own): {' '.join(libs)}")
        elif port_objects is None:
            pdir = pathlib.Path(port_c_dir or c_dir).resolve()
            port_objects = [c_impl(w / "port", pdir, priv)]
            log(f"the port side: a C build from {pdir} (stb_image.h sha256 {canary.sha256_file(pdir / 'stb_image.h')})")
    except RuntimeError as e:
        fails.append(str(e))
        return _result(fails, 0, 0, _shown(seeds, dev), "not built", c_dir, c_sha, log, dev=dev)
    port_sha = canary.sha256_file(port_objects[0])
    ko, kq, kp = (canary.new_canary(), c_sha), (canary.new_canary(), c_sha), (canary.new_canary(), port_sha)
    oracle_w = engine.build_worker(w / "oracle", "oracle", c_dir, [oz], *ko, priv, driver=DRIVER)
    pattern_w = engine.build_worker(w / "oracle_p", "oracle", c_dir, [op], *kq, priv, driver=DRIVER)
    port_w = engine.build_worker(w / "port", "port", c_dir, port_objects, *kp, priv, driver=DRIVER, libs=libs)
    tested = f"sha256 {port_sha}"
    if port_shim is not None:      # the smoke run's finding 1: the linked worker, with both halves named
        tested = (f"sha256 {canary.sha256_file(port_w)} (the linked port worker; the shim's staticlib sha256 "
                  f"{canary.sha256_file(port_objects[1])}, c_fallback.o sha256 {port_sha})")
    shim_counts = collections.Counter()
    if dev and dev.get("draw_seeds"):      # texts b r1 §b6, as #257 §4 item 4: drawn after the builds, logged at once
        seeds = [secrets.randbits(63) for _ in range(dev["draw_seeds"])]
        log(f"seeds drawn after the build (secrets.randbits(63)): {', '.join(str(x) for x in seeds)}")
    by_fn, ood_fn = collections.Counter(), collections.Counter()      # graded / OUT_OF_DOMAIN cases per claimed fn
    leak_total = [0]
    counted = [f for f in CLAIMED if not (port_shim is not None and f in KEPT_C)]
    total, generated, first, by = 0, 0, None, collections.Counter()
    exercised = set()      # HF-H3 (merge of review-fix-p1): claimed functions with a graded generated case
    jobs = [(f"seed {s}", gen_stb.generate(s, cases, families), cases * len(families)) for s in seeds]
    if corpus_root:
        ins = gen_stb.corpus_inputs(corpus_root)
        jobs.append(("corpus", gen_stb.corpus_script(ins), len(ins)))
    jobs += list(extra_jobs)
    for where, text, n in jobs:
        sd = w / where.replace(" ", "_")
        sd.mkdir()
        sc = sd / "script.txt"
        sc.write_text(text)
        try:
            o = graded(_side(oracle_w, sc, sd / "oracle.jsonl", priv, "oracle", ko, kp[0]))
            tf = sd / "timeouts.txt"
            engine.timeouts_from(o, tf)
            q = graded(_side(pattern_w, sc, sd / "oracle_p.jsonl", priv, "oracle", kq, kp[0], timeouts=tf))
            p = graded(_side(port_w, sc, sd / "port.jsonl", priv, "port", kp, ko[0], timeouts=tf))
        except RuntimeError as e:
            fails.append(f"FAIL INCONCLUSIVE ({where}): {e}")
            continue
        res = engine.compare_files(sd / "oracle.jsonl", sd / "port.jsonl", ko, kp, n, reduction="stb")      # S-A, T-B13
        if res["inconclusive"]:
            fails.append(f"FAIL INCONCLUSIVE ({where}): {res['inconclusive']}")
            continue
        anull = mark_alloc_null(res, o, q)      # rule r5 section 3
        leaks = leak_rule(res, o, p)      # rule r5 erratum E2
        if leaks:
            log(f"{C_LEAK} (r5 erratum E2; recorded, not graded), {where}: {len(leaks)} case(s): "
                + ", ".join(f"case {i} (C live_blocks {c}, port {q_})" for i, c, q_ in leaks))
            leak_total[0] += len(leaks)
        uninit = 0
        for i, (v, d) in list(res["verdicts"].items()):      # rule 2: the C's answer depends on uninitialised memory
            if v != records.OUT_OF_DOMAIN and i in q and records.compare_case(o[i], q[i])[0] != records.SAME:
                res["verdicts"][i] = (records.OUT_OF_DOMAIN, "the C reads uninitialised memory")
                uninit += 1
        c = collections.Counter(v[0] for v in res["verdicts"].values())
        by.update(c)
        if dev is not None and not where.startswith("fuzz "):      # HF-H3, per seed and the corpus; per function
            fails.extend(_ood_share(res, where, dev["ood"], log))
            for i, (v, _) in res["verdicts"].items():
                calls = {call for call, _ in o[i]["steps"].values() if call in counted} if i in o else set()
                for call in calls:
                    if v in (records.SAME, records.DIFFERENT):
                        by_fn[call] += 1
                    elif v == records.OUT_OF_DOMAIN:
                        ood_fn[call] += 1
        total += c[records.SAME] + c[records.DIFFERENT]
        if where.startswith("seed "):
            generated += c[records.SAME] + c[records.DIFFERENT]
            for i, (v, _) in res["verdicts"].items():
                if v in (records.SAME, records.DIFFERENT):
                    exercised.update(call for call, _ in o[i]["steps"].values()
                                     if call in CLAIMED and not (port_shim is not None and call in KEPT_C))
        diff = [(i, d) for i, (v, d) in sorted(res["verdicts"].items()) if v == records.DIFFERENT]
        unc = [(i, d) for i, (v, d) in sorted(res["verdicts"].items()) if v == records.INCONCLUSIVE]
        if unc:
            fails.append(f"FAIL INCONCLUSIVE ({where}): {len(unc)} case(s); first case {unc[0][0]}: {report.esc(unc[0][1], 120)}")
        if diff and first is None:
            first = (diff[0][1], f"{where} case {diff[0][0]} (the script: {sc})")
        if port_shim is not None:
            shim_events(pathlib.Path(str(sd / "port.jsonl") + ".err"), where, fails, shim_counts)
        log(f"{where}: {n} cases: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items()))
            + (f" ({uninit} OUT_OF_DOMAIN because the C reads uninitialised memory)" if uninit else "")
            + (f" ({anull} OUT_OF_DOMAIN because {ALLOC_NULL})" if anull else ""))
    log(f"{C_LEAK} (r5 erratum E2), every pass: {leak_total[0]} case(s), recorded, not graded")
    if shim_counts:
        log("the shim's events: " + ", ".join(f"{k} {v}" for k, v in sorted(shim_counts.items())))
    if dev is not None:
        log("graded cases per claimed function (every graded pass): " + ", ".join(f"{f} {by_fn[f]}" for f in counted))
        log("OUT_OF_DOMAIN cases per claimed function (every pass): " + ", ".join(f"{f} {ood_fn[f]}" for f in counted))
        for f in counted:
            if by_fn[f] == 0:
                fails.append(f"FAIL [HF-H3] {f}: 0 graded cases")
            elif dev.get("n_min") and dev["n_min"] > 0 and by_fn[f] < dev["n_min"]:
                fails.append(f"FAIL [N] {f}: {by_fn[f]} of {dev_common._num(dev['n_min'])} graded cases")
    not_run = []
    if seeds:
        _san_pass(w, c_dir, c_sha, pdir, port_san_objects, seeds[0], priv, log, fails, not_run, libs=libs,
                  rust_uninstrumented=port_shim is not None)
        _coverage(w, c_dir, c_sha, seeds, priv, log, fails, port_cov, unreachable,
                  shim={"work": w / "port", "c_fallback": port_objects[0], "libs": libs} if port_shim is not None else None)
    log(f"wall time: {time.monotonic() - t0:.0f} s")
    return _result(fails, total, generated, seeds, tested, c_dir, c_sha, log, first, len(exercised),
                   not_run, kept=KEPT_C if port_shim is not None else (), dev=dev)


def shim_events(err, where, fails, counts):
    """The driver's `vmc case <n> shim: …` lines (texts b r1, b3 r2): a `FAIL …` event is `FAIL [S-shim] …` (the case
    also crashed on the port side, so it is DIFFERENT as well); every other event is counted by its first word and
    function: `notpng (<fn>)` (the fallback per function, the corpus control's numbers) and `c_png<C>_port_<port> (<fn>)`
    (the C's PNG step's answer beside the port's, so the C-said-yes, port-said-no residual is a number)."""
    if not err.exists():
        return
    for line in err.read_text(errors="replace").splitlines():
        if not line.startswith("vmc case ") or " shim: " not in line:
            continue
        head, ev = line.split(" shim: ", 1)
        case = head[len("vmc case "):]
        if ev.startswith("FAIL "):
            fails.append(f"FAIL [S-shim] {ev[5:]} ({where} case {case})")
            counts["FAIL"] += 1
        else:
            words = ev.split()      # e.g. `notpng (stbi_load_from_memory)`, `c_png1_port_failed (stbi_info_from_file)`
            counts[" ".join(words[:1] + [w for w in words if w.startswith("(")])] += 1


SAN_TIMEOUT_FACTOR = 10      # S-B's own per-case budget (the reviewer's ruling, 2026-12-18): sanitizer builds run slower
COV_TIMEOUT_FACTOR = 10      # S-C's own per-case budget (DECISIONS #263, Lance's yes 2026-12-19T01:12:31Z): coverage builds run slower


def scale_timeouts(src, dst, factor):
    """S-B's per-case timeouts: the plain seed's (engine.timeouts_from, one `<case> <seconds>` line each) times factor,
    the same for both sides. Returns dst."""
    out = []
    for line in pathlib.Path(src).read_text().splitlines():
        if line.strip():
            c, sec = line.split()
            out.append(f"{c} {float(sec) * factor:.3f}\n")
    pathlib.Path(dst).write_text("".join(out))
    return dst


def _san_pass(w, c_dir, c_sha, pdir, port_san_objects, s0, priv, log, fails, not_run, libs=(), rust_uninstrumented=False):
    """S-B (#236): both sides rebuilt with ASan and UBSan, re-run on the first seed's script with its timeouts, and
    compared in the separate process. A C-side report is OUT_OF_DOMAIN (records.compare_case checks the C first), named
    and counted per kind on this pass's own line, never charged to the port and not in HF-H3's share. A port report,
    crash or timeout where the C returned is DIFFERENT: a named FAIL. The graded runs above keep the plain C."""
    sd0 = w / f"seed_{s0}"
    sc, tf = sd0 / "script.txt", sd0 / "timeouts.txt"
    if not sc.exists() or not tf.exists():
        not_run.append(f"NOT RUN [S-B] the sanitizer pass: seed {s0} did not run its C side")
        return
    if port_san_objects is None and pdir is None:
        not_run.append("NOT RUN [S-B] the sanitizer pass: no sanitizer build of the port was given")
        return
    sd = w / "san"
    try:
        sd.mkdir(parents=True, exist_ok=True)
        tf_san = scale_timeouts(tf, sd / "timeouts_san.txt", SAN_TIMEOUT_FACTOR)
        oz = c_impl(sd / "oracle", c_dir, priv, san=True)
        port_san = list(port_san_objects) if port_san_objects is not None else [c_impl(sd / "port", pdir, priv, san=True)]
        ko = (canary.new_canary(), c_sha)
        kp = (canary.new_canary(), canary.sha256_file(port_san[0]))
        flags = ["-DVMC_ASAN", *SAN_FLAGS]
        ow = engine.build_worker(sd / "oracle", "oracle", c_dir, [oz], *ko, priv, driver=DRIVER, extra_flags=flags)
        pw = engine.build_worker(sd / "port", "port", c_dir, port_san, *kp, priv, driver=DRIVER, extra_flags=flags,
                                 libs=libs)
        for wk, out in ((ow, sd / "oracle.jsonl"), (pw, sd / "port.jsonl")):
            # the run-level outcome is "sanitizer" whenever a case was (the parent names it on its stderr): the
            # per-case outcomes are what is graded; a worker that exits non-zero is a FAIL
            r = engine.run_worker_env(wk, sc, out, priv, SAN_ENV, timeouts=tf_san)
            if r.get("exit") != 0:
                raise RuntimeError(f"a sanitizer-pass worker exited {r.get('exit')} ({out}.err)")
    except (RuntimeError, OSError) as e:
        fails.append(f"FAIL [S-B] the sanitizer pass did not run: {report.esc(str(e), 200)}")
        return
    res = engine.compare_files(sd / "oracle.jsonl", sd / "port.jsonl", ko, kp, None, reduction="stb")
    if res["inconclusive"]:
        fails.append(f"FAIL INCONCLUSIVE (the sanitizer pass): {res['inconclusive']}")
        return
    c = collections.Counter(v[0] for v in res["verdicts"].values())
    kinds = san_kinds(sd / "oracle.jsonl.err")
    log(f"sanitizer pass (ASan and UBSan, both sides, seed {s0}; per-case timeouts {SAN_TIMEOUT_FACTOR}x the plain seed's"
        + ("; the port's Rust core linked uninstrumented, its C half instrumented" if rust_uninstrumented else "")
        + "): " + ", ".join(f"{k} {n}" for k, n in sorted(c.items()))
        + f"; the C's reports (OUT_OF_DOMAIN, not in HF-H3's share): {sum(kinds.values())}"
        + "".join(f"\n  the C: {n} x {k}" for k, n in kinds.most_common(20)))
    pk = san_kinds(sd / "port.jsonl.err")
    for k, n in pk.most_common(20):
        log(f"  the port: {n} x {k}")
    d = [(i, x) for i, (v, x) in sorted(res["verdicts"].items()) if v == records.DIFFERENT]
    if d:
        fails.append(f"FAIL [S-B] the sanitizer pass, seed {s0}: {len(d)} case(s) where the C returned and the port "
                     f"differed or tripped a sanitizer; first case {d[0][0]}: {report.esc(d[0][1], 160)}")


FIXED = "/vmc-build"      # the path the port's crate is built at in the box (as BV1's glue)


def build_rust_cov(crate, work, private, lib):
    """S-C (#238): cargo build of the port's Rust crate with -C instrument-coverage, offline, in the box, the work dir
    bound at FIXED (as ports.bundle.build). Returns (the staticlib, the crate's src dir here, its path in the build)."""
    work = pathlib.Path(work)
    shutil.copytree(crate, work / "crate", dirs_exist_ok=True)
    for d in ("home", "cargo_home"):
        (work / d).mkdir(parents=True, exist_ok=True)
    e = {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "HOME": f"{FIXED}/home",
         "CARGO_HOME": f"{FIXED}/cargo_home", "CARGO_TARGET_DIR": f"{FIXED}/target_cov", "CARGO_NET_OFFLINE": "true",
         "CARGO_INCREMENTAL": "0", "RUSTFLAGS": "-C instrument-coverage"}
    argv = ["cargo", "build", "--release", "--offline", "--manifest-path", f"{FIXED}/crate/Cargo.toml"]
    r = runner.run(box.command(private, "/", argv, e, binds=[(work, FIXED)]), 1800, work / "cargo_cov.out",
                   work / "cargo_cov.err")
    a = work / "target_cov" / "release" / lib
    if r["exit"] != 0 or not a.exists():
        raise RuntimeError(f"the port's crate did not build with coverage ({work / 'cargo_cov.err'})")
    return a, work / "crate" / "src", f"{FIXED}/crate/src"


def _coverage(w, c_dir, c_sha, seeds, priv, log, fails, port_cov, unreachable, shim=None):
    """S-C (#238). Over every seed's script concatenated (case numbers kept apart; each seed's per-case timeouts times
    COV_TIMEOUT_FACTOR, as S-B's: the coverage builds run slower, and a killed case writes no profile; the
    corpus is not in it, as in BV1): the C's per-function branch coverage and static-callee closures, recorded in
    c_coverage.json, not graded; and, with port_cov, the Rust core's regions under BV1.16, with stb's unreachable list
    keyed by (function, text, occurrence), and a list entry matching no region refused."""
    from . import check      # read_unreachable and bv1_16, BV1's own
    allsc = w / "coverage_script.txt"
    base = 0
    with open(allsc, "w") as out, open(engine.timeouts_path(allsc), "w") as tout:
        for s in seeds:
            sd = w / f"seed_{s}"
            if not (sd / "script.txt").exists():
                continue
            n = 0
            for line in (sd / "script.txt").read_text().splitlines():
                if line.startswith("C "):
                    n = max(n, int(line[2:]) + 1)
                    out.write(f"C {int(line[2:]) + base}\n")
                else:
                    out.write(line + "\n")
            if (sd / "timeouts.txt").exists():
                for line in (sd / "timeouts.txt").read_text().splitlines():
                    c, sec = line.split()
                    tout.write(f"{int(c) + base} {float(sec) * COV_TIMEOUT_FACTOR:.3f}\n")
            base += n
    cflags = ["-fwrapv", "-ftrivial-auto-var-init=zero"]
    # ---- the C, recorded
    try:
        cw = engine.build_coverage_worker(w / "cov_c", "oracle", c_dir, [IMPL], canary.new_canary(), c_sha, priv,
                                          extra_flags=cflags, driver=DRIVER)
        prof = engine.run_coverage(cw, allsc, w / "cov_c_run", priv)
        ccov = engine.coverage_by_function(cw, prof, c_dir / "stb_image.h", w / "cov_c_run")
        try:
            src = w / "closure_src"
            src.mkdir(exist_ok=True)
            shutil.copyfile(IMPL, src / IMPL.name)
            shutil.copyfile(c_dir / "stb_image.h", src / "stb_image.h")
            cl = {k: sorted(v) for k, v in engine.static_closures(src, IMPL.name, cflags, w / "closure", priv).items()}
        except RuntimeError as e:
            cl = {}
            log(f"C closure not measured (recorded only): {e}")
        rec = {fn: {k: v for k, v in d.items() if k != "sides"} | {"closure": cl.get(fn, [])} for fn, d in ccov.items()}
        (w / "c_coverage.json").write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n")
        tb = sum(d["branches"] for d in ccov.values())
        tc = sum(d["covered"] for d in ccov.values())
        log(f"C branch coverage of stb_image.h (recorded, not graded; clang source-based): {tc}/{tb} over {len(ccov)} "
            f"functions; written to {w / 'c_coverage.json'}")
    except RuntimeError as e:
        log(f"C coverage not measured (recorded only): {e}")
    # ---- the Rust core, graded
    if port_cov is None and shim:      # S-C on the real core, behind the shim (plan condition 4)
        _coverage_shim(w, c_dir, c_sha, allsc, cflags, priv, log, fails, unreachable, shim)
        return
    elif port_cov is None:
        log("Rust core coverage (S-C): not measured: the port side has no Rust crate here (a C build)")
        return
    try:
        lib, src_dir, alias = build_rust_cov(port_cov["crate"], w / "cov_rust", priv, port_cov["lib"])
        wraps = [f"-Wl,--wrap={s}" for s in port_cov.get("wraps", [])]
        pw = engine.build_coverage_worker(w / "cov_p", "port", c_dir, [IMPL, lib], canary.new_canary(), c_sha, priv,
                                          extra_flags=[*cflags, *wraps, "-lpthread", "-ldl"], driver=DRIVER)
        prof = engine.run_coverage(pw, allsc, w / "cov_p_run", priv)
        res = engine.coverage_regions(pw, prof, src_dir, w / "cov_p_run", alias=alias)
    except (RuntimeError, OSError) as e:
        fails.append(f"FAIL [S-C] the Rust core's coverage was not measured: {report.esc(str(e), 200)}")
        return
    listed = check.read_unreachable(unreachable) if unreachable else None
    lines, fl = check.bv1_16(res, listed)
    log(f"Rust core coverage (S-C): {res['covered']}/{res['regions']} regions")
    for line in lines:
        log(line)
    fails += fl
    if listed:
        everything = [(*k, res["names"][k]) for k in sorted(res["counts"])]
        known = set(engine.region_keys(everything, src_dir, res["counts"], res["names"]))
        uncovered = set(res["keys"])
        for k in sorted(listed):
            if k not in known:
                fails.append(f"FAIL [S-C] an unreachable-list entry matches no region of the core: {k[0]}: "
                             f"{report.esc(k[1], 60)} #{k[2]}")
            elif k not in uncovered:
                log(f"unreachable-list entry for a region the cases now reach (reported, not a FAIL): {k[0]}: "
                    f"{report.esc(k[1], 60)} #{k[2]}")


def exclude_given(res, lib_text):
    """Plan condition 4: the core's regions inside the given region (BEGIN through END, by stb_shim.given_region's
    definition, the same one whose sha256 prepare checks against the pin) leave the coverage result before BV1.16.
    Returns (the result without them, how many left, the regions that straddle a marker line: each is a FAIL)."""
    from .ports import stb_shim
    b, e, _ = stb_shim.given_region(lib_text)
    lo, hi = b + 1, e + 1      # 1-based, inclusive
    best, names, n, straddle = {}, {}, 0, []
    for k, v in res["counts"].items():
        f, l1, _, l2, _ = k
        if f == "lib.rs" and (lo <= l1 <= hi or lo <= l2 <= hi or (l1 < lo and l2 > hi)):
            if not (lo <= l1 <= hi and lo <= l2 <= hi):
                straddle.append(k)
            n += 1
            continue
        best[k], names[k] = v, res["names"][k]
    unc = [(*k, names[k]) for k, v in sorted(best.items()) if v == 0]
    out = dict(res, regions=len(best), covered=len(best) - len(unc), uncovered=unc, counts=best, names=names,
               keys=engine.region_keys(unc, res["src_dir"], best, names))
    return out, n, straddle


def _coverage_shim(w, c_dir, c_sha, allsc, cflags, priv, log, fails, unreachable, shim):
    """S-C on the real core (plan condition 4): the core and the shim built with coverage over the prepared tree, the
    port's coverage worker (the driver, c_fallback, the staticlib) run over the seeds' script; the core's regions,
    the given region excluded by its markers (its pin checked by prepare), graded under BV1.16 with stb's unreachable
    list; the shim's own regions reported, not graded."""
    from . import check      # read_unreachable and bv1_16, BV1's own
    from .ports import stb_shim
    try:
        lib, csrc, calias, ssrc, salias = stb_shim.build_cov(shim["work"], priv)
        pw = engine.build_coverage_worker(w / "cov_p", "port", c_dir, [shim["c_fallback"], lib], canary.new_canary(),
                                          c_sha, priv, extra_flags=[*cflags, *shim["libs"]], driver=DRIVER)
        prof = engine.run_coverage(pw, allsc, w / "cov_p_run", priv)
        res = engine.coverage_regions(pw, prof, csrc, w / "cov_p_run", alias=calias)
        (w / "cov_p_run_shim").mkdir(exist_ok=True)
        sres = engine.coverage_regions(pw, prof, ssrc, w / "cov_p_run_shim", alias=salias)
        lib_text = (csrc / "lib.rs").read_text(encoding="utf-8")
    except (RuntimeError, OSError) as e:
        fails.append(f"FAIL [S-C] the Rust core's coverage was not measured: {report.esc(str(e), 200)}")
        return
    res, n_given, straddle = exclude_given(res, lib_text)
    for k in straddle:
        fails.append(f"FAIL [S-C] a core region straddles a given-region marker line: {k[0]}:{k[1]}:{k[2]}-{k[3]}:{k[4]}")
    log(f"Rust core coverage (S-C, the real core behind the shim): {res['covered']}/{res['regions']} regions outside "
        f"the given region; {n_given} region(s) inside it excluded by its markers (sha256 {stb_shim.GIVEN_SHA256}, as "
        f"pinned)")
    listed = check.read_unreachable(unreachable) if unreachable else None
    lines, fl = check.bv1_16(res, listed)
    for line in lines:
        log(line)
    fails += fl
    log(f"the shim's own regions (reported, not graded): {sres['covered']}/{sres['regions']}")
    if listed:
        everything = [(*k, res["names"][k]) for k in sorted(res["counts"])]
        known = set(engine.region_keys(everything, csrc, res["counts"], res["names"]))
        uncovered = set(res["keys"])
        for k in sorted(listed):
            if k not in known:
                fails.append(f"FAIL [S-C] an unreachable-list entry matches no region of the core: {k[0]}: "
                             f"{report.esc(k[1], 60)} #{k[2]}")
            elif k not in uncovered:
                log(f"unreachable-list entry for a region the cases now reach (reported, not a FAIL): {k[0]}: "
                    f"{report.esc(k[1], 60)} #{k[2]}")


def san_kinds(err_path):
    """S-B (#236): the driver's parent's naming lines, `vmc case <n> sanitizer: <report line>`, counted per report."""
    k = collections.Counter()
    p = pathlib.Path(err_path)
    if p.exists():
        for line in p.read_text(errors="replace").splitlines():
            if line.startswith("vmc case ") and " sanitizer: " in line:
                k[line.split(" sanitizer: ", 1)[1].strip()] += 1
    return k


def _result(fails, total, generated, seeds, tested, c_dir, c_sha, log, first=None, exercised=0, not_run=(), kept=(),
            dev=None):
    """dev (the stb-dev path, texts b r1 §b6): {"gate": {"not_graded", "against"}, ...}: the line names what it was
    graded against and stb's own does-not-cover clause, and a would-be PASS with a floor off is NOT GRADED (exit 3)."""
    for f in fails:
        log(f)
    for n in not_run:
        log(n)
    gate = (dev or {}).get("gate")
    line = report.result_line(fails=fails, c_path=str(c_dir), c_sha256=c_sha, cases=total,
                              claimed=[f for f in CLAIMED if f not in kept], exercised=exercised, kept=list(kept),
                              seeds=seeds, tested_build=tested,
                              coverage="coverage not measured (dev check)" + (f"; graded against: {gate['against']}"
                                                                               if gate else ""),
                              mode=f"stb_image (dev); C compiler: {c_compiler()}", first_divergence=first, not_run=not_run,
                              not_graded=gate["not_graded"] if gate else (),
                              does_not_cover=STB_DOES_NOT_COVER if gate else None)
    if total != generated:
        line = line.replace(f"{total} generated cases", f"{total} cases ({generated} generated, {total - generated} from the corpus)", 1)
    log(line)
    return 0 if line.startswith("RESULT: PASS") else 3 if line.startswith("RESULT: NOT GRADED") else 1


def c_compiler():
    """The C compiler that builds the C (the oracle's zero and pattern builds and the shim's c_fallback, all through
    engine._cc(): VMC_CC or cc), named in the RESULT line with its version (the reviewer's ruling, 2026-12-18): its path
    and the first line of `<cc> --version`, read now."""
    import subprocess
    try:
        cc = engine._cc()
    except RuntimeError as e:
        return f"unknown ({report.esc(str(e), 80)})"
    try:
        r = subprocess.run([cc, "--version"], capture_output=True, text=True, timeout=30)
        first = (r.stdout.splitlines() or ["(no version line)"])[0].strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        first = f"version not read ({report.esc(str(e), 60)})"
    return f"{cc} ({report.esc(first, 100)})"


def _shown(seeds, dev):
    """The RESULT line's seeds: the list, or, when they were to be drawn but the run stopped first, a note saying so."""
    if not seeds and dev and dev.get("draw_seeds"):
        return ["not drawn (the run stopped before the build)"]
    return seeds


def _ood_share(res, where, ood_max, log):
    from . import check      # HF-H3's share, bundle mode's own
    return check.ood_share(res, where, ood_max, log)


def check_inputs(c_dir, c_sums=None, lock_sha256=None):
    """#252 for stb (texts b r1 §b6): before anything is built, the C's dir against its sums and the shim crate's
    Cargo.lock against its sha256, each only when given (the core's own sums are stb_shim.prepare's). Returns (log
    lines, FAIL lines); any FAIL line means nothing may be built."""
    from .ports import stb_shim
    logs, fails = [], []
    if c_sums:
        try:
            d = pins.differences(c_dir, c_sums)
        except (OSError, ValueError) as e:
            d = None
            fails.append(f"FAIL [stb-c] the C could not be checked against the pinned sums ({c_sums}): "
                         f"{report.esc(str(e), 160)}")
        if d:
            fails.append(f"FAIL [stb-c] the C differs from the pinned sums ({len(d)} path(s)): "
                         + "; ".join(report.esc(x, 120) for x in d[:3]))
        elif d == []:
            logs.append(f"the C matches the pinned sums: {len(pins.read_sums(c_sums))} entries, sums file sha256 "
                        f"{pins.sha256(c_sums)} (#252)")
    if lock_sha256:
        lock = stb_shim.SHIM / "Cargo.lock"
        got = pins.sha256(lock) if lock.is_file() else None
        if got != lock_sha256:
            fails.append(f"FAIL [stb-port] the shim crate's Cargo.lock is not the pinned one: sha256 {got}, pinned "
                         f"{lock_sha256}")
        else:
            logs.append(f"the shim crate's Cargo.lock matches the pinned sha256 {lock_sha256} (#252)")
    return logs, fails


def dev_run(c_dir, seeds, core_root, core_sums, cases=1000, corpus_root=None, work=None, log=print, unreachable=None,
            c_sums=None, lock_sha256=None, n_min=None, budget_min=None, ood_max=None, require_floors=False,
            draw_seeds=None):
    """The stb-dev path (texts b r1 §b6): the gates first (HF-H3's limit, HF-H4's floors), then the pins, then the
    body (run() with the shim), then one _result. core_sums is required (the reviewer's condition on 64b403d).
    Exit: 0 PASS, 1 FAIL or NOT RUN, 3 NOT GRADED."""
    from . import check      # ood_limit, bundle mode's own (HF-H3)
    if draw_seeds is not None and seeds:
        raise ValueError("--seeds and --draw-seeds are exclusive")
    if draw_seeds is not None and draw_seeds < 1:
        raise ValueError("--draw-seeds needs at least 1")
    if not core_sums:
        raise ValueError("--core-sums is required")
    seeds = list(seeds or [])
    c_dir = pathlib.Path(c_dir).resolve()
    c_sha = canary.sha256_file(c_dir / "stb_image.h") if (c_dir / "stb_image.h").is_file() else None
    ood, line, loose = check.ood_limit(STB_OOD, "stb_image", ood_max)
    log(line)
    floors = {"corpus_root": corpus_root, "unreachable": unreachable, "n_min": n_min, "budget_min": budget_min,
              "c_sums": c_sums, "port_sums": core_sums, "lock_sha256": lock_sha256}
    off = dev_common.floors_off(STB_FLOORS, floors)
    for f in off:
        log(f"NOTE [HF-H4] floor off: {f}")
    gate = {"not_graded": ([loose] if loose else []) + off,
            "against": dev_common.graded_against(floors, ood, gen_stb.CORPUS_SUMS)}
    dev = {"gate": gate, "ood": ood, "n_min": n_min, "draw_seeds": draw_seeds}
    if require_floors and gate["not_graded"]:
        return _result([], 0, 0, _shown(seeds, dev), "not built", c_dir, c_sha, log, kept=KEPT_C, dev=dev,
                       not_run=[f"NOT RUN [HF-H4] floors off under --require-floors: {'; '.join(gate['not_graded'])}"])
    pin_logs, pin_fails = check_inputs(c_dir, c_sums, lock_sha256)
    for x in pin_logs:
        log(x)
    if pin_fails:
        return _result(pin_fails, 0, 0, _shown(seeds, dev), "not built", c_dir, c_sha, log, kept=KEPT_C, dev=dev)
    t0 = time.monotonic()
    engine.set_deadline(t0 + 60 * budget_min if budget_min and budget_min > 0 else None)      # HF erratum E2.1
    try:
        rc = run(c_dir, seeds, cases=cases, corpus_root=corpus_root, work=work, log=log, unreachable=unreachable,
                 port_shim={"core_root": core_root, "core_sums": core_sums}, dev=dev)
    except engine.BudgetOut:
        return _result([f"FAIL [budget] the budget of {budget_min:g} min ran out"], 0, 0, _shown(seeds, dev),
                       "stopped", c_dir, c_sha, log, kept=KEPT_C, dev=dev)
    finally:
        engine.set_deadline(None)
    took = time.monotonic() - t0
    if budget_min and budget_min > 0 and took > 60 * budget_min and rc == 0:
        log(f"FAIL [budget] the check took {took / 60:.1f} min, over the budget of {budget_min:g} min")
        return 1
    return rc
