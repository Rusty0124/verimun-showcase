"""`verimun-check check`: the whole of BV1 v1 for one bundle, in bundle mode (cJSON or the toy).

Order: intake and rules (prepare), the layout (cJSON), the tested build and a second build (RD4-4: reproducible or not,
recorded), the probe on a hidden seed (amendment 1 (3)), --expect (QB7), the oracle and the port workers (one compiler,
one flag set; the link map), then per seed: a generated script, the C, the port twice (RD4-9; the second with the heap
shift), the comparison; the corpus (RD4-7); the ASan pass on both sides; the allocator contract (O8, cJSON); the
comma-decimal run (A1, recorded only); coverage of the core and of the C (RD4-7, recorded against the given minimums);
then the report and the RESULT line. Seeds are drawn after the build (T-B7) unless given.
"""
import collections
import json
import pathlib
import re
import shutil
import tempfile
import time

from . import VERSION, box, canary, engine, gen_cjson, gen_toy, headercheck, records, report, toolchain
from .ports import bundle

LIBS = {
    "cjson": {"src": "cJSON.c", "header": "cJSON.h", "driver": engine.DRIVER, "glue": "vmc_cjson_glue",
              "all": bundle.ALL, "data": bundle.DATA, "gen": gen_cjson.generate,
              "floors": ("n_min", "unreachable", "c_file_min", "c_unreachable", "unobserved", "corpus", "budget_min")},
    "toy": {"src": "toy.c", "header": "toy.h", "driver": engine.TOY_DRIVER, "glue": "vmc_toy_glue",
            "all": bundle.TOY_ALL, "data": bundle.TOY_DATA, "gen": gen_toy.generate,
            # HF-H4 Q1: the toy has no corpus, and its observation table has no partial entry (nothing to exempt)
            # HF-H4 Q6: --budget-min is a floor for every library
            "floors": ("n_min", "unreachable", "c_file_min", "c_unreachable", "budget_min")},
}


# HF-H3: the OUT_OF_DOMAIN limit, in percent, when a library's own pre-registration or amendment sets none. A library
# that sets one adds "ood_max": (value, "where it is set, with its reasons") to its LIBS entry; neither does yet.
OOD_MAX_DEFAULT = 5.0


def ood_limit(L, lib, cli):
    """HF-H3, the reviewer's ruling on its first code (2026-12-17): the limit comes from the library, not from the person
    running the check. A command-line value stricter than (or equal to) the library's is used; a looser one is used too,
    but the run can't PASS: it is NOT GRADED (exit 3), as HF-H4 treats a floor that is off. Returns (value, the log line,
    the NOT GRADED reason or None)."""
    lv, src = L.get("ood_max", (OOD_MAX_DEFAULT, f"the default: the {lib} library sets none"))
    if cli is None:
        return lv, f"HF-H3: the OUT_OF_DOMAIN limit is {lv:g}% of a seed's, and of the corpus's, cases ({src})", None
    if cli <= lv:
        return cli, (f"HF-H3: the OUT_OF_DOMAIN limit is {cli:g}% of a seed's, and of the corpus's, cases (--ood-max, "
                     f"stricter than the library's {lv:g}%: {src})"), None
    why = f"--ood-max {cli:g}% (looser than the library's {lv:g}%: {src})"
    return cli, (f"NOTE [HF-H3] the OUT_OF_DOMAIN limit is {cli:g}% from {why}; a run that would pass is NOT GRADED"), why


# HF-H4: each floor's flag, and whether it is a number (at or below 0 counts as off, clarification Q2) or a list
FLOOR_FLAGS = {"n_min": ("--n-min", True), "unreachable": ("--unreachable", False), "c_file_min": ("--c-file-min", True),
               "c_unreachable": ("--c-unreachable", False), "unobserved": ("--unobserved", False),
               "corpus": ("--corpus", False), "budget_min": ("--budget-min", True)}


def floors_off(L, values):
    """HF-H4: the floors that apply to the library (its "floors") and are off: not given, or a number at or below 0.
    A floor that doesn't apply is never off (clarification Q1). Returns ["--corpus (not given)", ...]."""
    off = []
    for f in L["floors"]:
        flag, numeric = FLOOR_FLAGS[f]
        v = values.get(f)
        if v is None:
            off.append(f"{flag} (not given)")
        elif numeric and v <= 0:
            off.append(f"{flag} (given as {v:g})")
    return off


STEP_ERRORS = (records.RecordError, box.BoxError, RuntimeError, OSError, ValueError)


def _named(step, e):
    """HF-M3: a step that could not be graded (a record that does not load or was cut at the cap, a worker that did not
    run, a box that would not start) is a named FAIL, never a traceback."""
    return f"FAIL [HF-M3] {step}: {report.esc(str(e), 200)}"


def _load(path, side, keys, other):
    over = box.record_over_cap(path)      # HF erratum E1: cut off at the worker cap, named (HF-M3 makes it a FAIL line)
    if over:
        raise records.RecordError(f"[HF-M1] the {side} {over}")
    cases, end = records.load(path, side, *keys, forbidden_canaries=(other,))
    if "stopped" in end:      # HF erratum E2.2: the driver's parent stopped this port-side run after K timeouts
        raise records.PortStopped(engine.stopped_text(end))
    return cases


def run(bundle_dir, c_dir, lib="cjson", seeds=None, n_seeds=5, cases=1000, expect=None, cflags=(), corpus=None,
        work=None, n_min=None, c_file_min=None, log=print, unreachable=None, c_unreachable=None,
        budget_min=None, observation=None, unobserved=None, export=None, ood_max=None, require_floors=False):
    """observation, unobserved, export: BV1-I1. The observation table (BV1's, per library), the list of core regions
    only a partial call can reach, and a directory for the per-region counts (I1.6). Without `unobserved`, the
    observed measure is recorded only, as BV1.16 is without `unreachable`."""
    L = LIBS[lib]
    c_dir = pathlib.Path(c_dir).resolve()
    tmp = None
    if work is None:
        tmp = tempfile.mkdtemp(prefix="vmc-check-")
        work = tmp
    w = pathlib.Path(work).resolve()
    priv = w / "private"
    priv.mkdir(parents=True, exist_ok=True)
    cap = box.RECORD_CAP
    try:
        return _run(L, lib, pathlib.Path(bundle_dir).resolve(), c_dir, w, priv, seeds, n_seeds, cases, expect,
                    list(cflags), corpus, n_min, c_file_min, log, unreachable, c_unreachable, budget_min,
                    {"observation": observation, "unobserved": unobserved, "export": export}, ood_max, require_floors)
    except Exception as e:      # HF-M3: an unexpected error in any step still ends in a named FAIL and a RESULT line
        f = f"FAIL [HF-M3] the check stopped: internal error {type(e).__name__}: {report.esc(str(e), 200)}"
        try:
            c_sha = canary.sha256_file(c_dir / L["src"])
        except OSError:
            c_sha = "unknown"
        return _result([f], [], [], c_dir / L["src"], c_sha, 0, list(seeds or []), "not known", "not measured", log, lib, L)
    finally:
        engine.set_deadline(None)      # HF erratum E2.1: the deadline is this check's own
        box.set_record_cap(cap)      # E1's cap is this check's own too: the module's is given back (the reviewer, 2026-12-17)
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


PROBE_BATCHES = 20


def _run(L, lib, bdir, c_dir, w, priv, seeds, n_seeds, cases, expect, cflags, corpus, n_min, c_file_min, log,
         unreachable=None, c_unreachable=None, budget_min=None, i1=None, ood_max=None, require_floors=False):
    t_start = time.monotonic()
    engine.set_deadline(t_start + 60 * budget_min if budget_min else None)      # HF erratum E2.1
    i1 = i1 or {}
    fails, notes, not_run = [], [], []
    c_sha = canary.sha256_file(c_dir / L["src"])
    log(f"verimun-check {VERSION}; mode bundle; library {lib}; your C {c_dir / L['src']} (sha256 {c_sha}); "
        f"compiler {engine._cc()} ({engine.cc_kind(engine._cc())}); C flags {' '.join(engine.C_FLAGS + tuple(cflags))}")
    log(f"toolchain (recorded, not pinned; outside review L4): {toolchain.versions()}")
    ood_max, line, loose = ood_limit(L, lib, ood_max)      # HF-H3
    log(line)
    not_graded = [loose] if loose else []
    # ---- HF-H4: a run with a floor off is NOT GRADED, never a PASS; with --require-floors, NOT RUN before any build
    off = floors_off(L, {"n_min": n_min, "unreachable": unreachable, "c_file_min": c_file_min,
                         "c_unreachable": c_unreachable, "unobserved": i1.get("unobserved"), "corpus": corpus,
                         "budget_min": budget_min})
    for f in off:
        log(f"NOTE [HF-H4] floor off: {f}")
    not_graded += off
    if require_floors and not_graded:
        not_run.append(f"NOT RUN [HF-H4] floors off under --require-floors: {'; '.join(not_graded)}")
        return _result([], [], [], c_dir / L["src"], c_sha, 0, [], "not built", "not measured", log, lib, L,
                       not_run=not_run)
    # ---- HF-M1: the box's resource limits, read back from inside a box before any bundle code (fail-closed)
    log(f"NOTE [HF-M1] tasks of this user at start: {box.user_tasks()} (RLIMIT_NPROC {box.LIM_WANT['NPROC']} is counted "
        f"in each box's own user namespace)")
    n_corpus = sum(1 for f in pathlib.Path(corpus).iterdir() if f.is_file()) if corpus else 0
    box.set_record_cap(box.record_cap(lib, cases, n_corpus))      # HF erratum E1
    ok, why = box.limits_ready(priv)
    if not ok:
        not_run.append(f"NOT RUN [HF-M1] no resource limits: {why}")
        return _result([], [], [], c_dir / L["src"], c_sha, 0, [], "not built", "not measured", log, lib, L,
                       not_run=not_run)
    ok, free, need = box.space_ok(w)
    if not ok:
        not_run.append(f"NOT RUN [HF-M1] not enough temp space for the record cap: {free} bytes free, {need} needed; set "
                       f"TMPDIR to a folder on a disk with at least {-(-need // 1_000_000_000)} GB free")
        return _result([], [], [], c_dir / L["src"], c_sha, 0, [], "not built", "not measured", log, lib, L,
                       not_run=not_run)
    log(f"HF-M1: every box drops every capability and runs under RT7-M1's limits (NPROC 448, FSIZE 93827696, CPU 600 s, "
        f"AS 26999472128 except ASan builds, CORE 0), read back in a box; worker runs: FSIZE = the record cap "
        f"{box.RECORD_CAP} bytes (erratum E1); temp space {free} bytes free, {need} needed")
    # ---- intake, rules, pin
    pw = w / "port"
    pw.mkdir(exist_ok=True)
    pre = bundle.prepare(bdir, pw, data=L["data"], label=lib)
    for f in pre:
        log(f)
    fails += [f for f in pre if f.startswith("FAIL")]
    if not fails:
        b4 = headercheck.check(bdir, c_dir, L["header"], cflags, pw / "b4", priv)
        for f in b4:
            log(f)
        fails += b4
        if not b4:
            log("B4: the bundle's API description agrees with your header" if headercheck.described_exports(bdir)[0]
                else "B4: no exports described in the bundle (nothing to check)")
    if fails:
        return _result(fails, [], [], c_dir / L["src"], c_sha, 0, [], "not built", "not measured", log, lib, L)
    # ---- build (the tested build) and a second build for reproducibility
    if lib == "cjson":
        bundle.write_glue(pw, bundle.layout(pw, c_dir, cflags, priv))
    else:
        bundle.write_glue_toy(pw)
    lib_a = bundle.build(pw, priv, glue=L["glue"])
    tested = pw / "tested.a"
    shutil.copyfile(lib_a, tested)
    sha1 = canary.sha256_file(tested)
    shutil.rmtree(pw / "target", ignore_errors=True)
    sha2 = canary.sha256_file(bundle.build(pw, priv, glue=L["glue"]))
    log(f"tested build: {tested} sha256 {sha1}; a second build: {'the same sha256 (reproducible)' if sha1 == sha2 else 'sha256 ' + sha2 + ' (NOT reproducible; the first is the tested build)'}")
    # ---- HF erratum E2.1: from here, each step is started only before the deadline; a run cut at it, or a step not
    # started, is `FAIL [budget] stopped at <step>`, and the check goes to its report and one RESULT line
    claimed, kept, total, first_div, cov_text = set(), sorted(L["all"]), 0, None, "not measured"
    per_fn, skips, ng, ood_all = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    seeds = list(seeds) if seeds else None
    at = ["the probe"]

    def gate(step):
        at[0] = step
        if engine.over():
            raise engine.BudgetOut(step)

    stopped_by_budget = False
    try:
        gate("the probe")
        # ---- the probe, on a hidden seed drawn now
        full = bundle.claimed_lib(tested, set(L["all"]), pw / "full.a", all_syms=L["all"])
        weak_all = bundle.c_object(pw / "probe_c", c_dir, cflags, priv, set(L["all"]), src=L["src"])
        cp, bp = canary.new_canary(), canary.sha256_file(full)
        probe_w = engine.build_worker(pw / "probe", "port", c_dir, [full, weak_all], cp, bp, priv, driver=L["driver"],
                                      extra_flags=["-lpthread", "-ldl"])
        # amendment 1 (3): the probe calls each core function. A call the glue answers itself (a NULL argument) never
        # reaches the core, so the probe draws batches of 80 hidden-seed cases until every pinned core function has been
        # reached (cJSON: the glue records each answer at bits 16+), at most PROBE_BATCHES (the practice dry run 2's finding)
        masks, nb, probe_stop = [], 0, 0
        while True:
            nb += 1
            ps = pw / "probe" / f"script_{nb}.txt"
            ps.write_text(L["gen"](canary.new_seed(), 80))
            # no K stop here (E2.2): the probe has no C run to compare with, so a timeout in it is not already a FAIL
            engine.run_worker_env(probe_w, ps, pw / "probe" / f"rec_{nb}.jsonl", priv, {"VMC_PROBE": "1"})
            pc = records.load(pw / "probe" / f"rec_{nb}.jsonl", "port", cp, bp)[0]
            masks += [o.get("probe_mask", 0) for e in pc.values() for c, o in e["steps"].values() if c == "<end>"]
            unreached = bundle.unreached_from_masks(masks) if lib == "cjson" else []
            # HF erratum E3: a batch where every case timed out ends the probe as NOT RUN (no K stop here, see above)
            if probe_all_timed_out(pc):
                probe_stop = nb
                break
            if not unreached or nb >= PROBE_BATCHES:
                break
        log(f"probe: {80 * nb} hidden-seed cases ({nb} batch{'es' if nb > 1 else ''}); core functions never reached: "
            + (", ".join(unreached) + " (claimed by amendment 1 (3)'s rule; recorded)" if unreached else "none"))
        if lib == "cjson":
            claimed, split = bundle.claimed_from_masks(masks)
            if split:
                grp = list(bundle.PARSE_GROUP) + ["cJSON_GetErrorPtr"]
                not_run.append(f"NOT RUN: coupled group split (the parse group: in Rust {sorted(set(grp) & claimed)} / in C {sorted(set(grp) - claimed)})")
                claimed -= set(grp)
        else:
            claimed = bundle.toy_claimed_from_masks(masks)
        kept = sorted(set(L["all"]) - claimed)
        log(f"claimed (the probe): {len(claimed)}: {', '.join(sorted(claimed)) or 'none'}")
        if probe_stop:
            not_run.append(f"NOT RUN [HF-M3] the probe: every case of batch {probe_stop} timed out (over 10 s each): the "
                           "port hangs or is far slower than expected; see the probe log")
            return _result(fails, claimed, kept, c_dir / L["src"], c_sha, 0, [], f"sha256 {sha1}, built with {toolchain.versions()}", "not measured", log,
                           lib, L, not_run=not_run)
        if expect:
            for f in sorted(set(expect) - claimed):
                fails.append(f"FAIL [QB7] expected function not claimed: {f}")
        if not claimed:
            fails.append("FAIL nothing claimed")
            return _result(fails, [], kept, c_dir / L["src"], c_sha, 0, [], f"sha256 {sha1}, built with {toolchain.versions()}", "not measured", log, lib, L,
                           not_run=not_run)
        # ---- the workers
        lib2 = bundle.claimed_lib(tested, claimed, pw / "lib_claimed.a", all_syms=L["all"])
        weak = bundle.c_object(pw / "hybrid_c", c_dir, cflags, priv, claimed, src=L["src"])
        kp = (canary.new_canary(), canary.sha256_file(lib2))
        (pw / "worker").mkdir(exist_ok=True)
        mp = pw / "worker" / "map.txt"      # inside the build's own writable dir
        port_w = engine.build_worker(pw / "worker", "port", c_dir, [lib2, weak], *kp, priv, driver=L["driver"],
                                     extra_flags=["-lpthread", "-ldl", f"-Wl,-Map={mp},--cref"])
        bad = bundle.link_map_check(mp.read_text(), claimed, "lib_claimed.a")
        if bad:
            fails.append("FAIL [RD4-2] claimed symbols not from BV1's staticlib: " + "; ".join(bad[:5]))
        ow = w / "oracle"
        oo = engine.c_object(ow, c_dir, cflags, priv, src=L["src"])
        ko = (canary.new_canary(), c_sha)
        oracle_w = engine.build_worker(ow, "oracle", c_dir, [oo], *ko, priv, driver=L["driver"])
        # ---- the seeds
        seeds = seeds or [canary.new_seed() for _ in range(n_seeds)]
        # ood_all: the port's outcome where the C did not return (recorded, not graded)
        for s in seeds:
            gate(f"seed {s}")
            sd = w / f"seed_{s}"
            sd.mkdir()
            sc = sd / "script.txt"
            sc.write_text(L["gen"](s, cases))
            if lib == "cjson":      # BV1-I1 I1.5: the fan-out, checked on the script itself
                nt, st, ns, ss = fanout_check(sc.read_text())
                log(f"I1.5 seed {s}: parse texts {nt}, short of the ten forms {st}; Is* sets {ns}, incomplete {ss}")
                if st or ss:
                    fails.append(f"FAIL [I1.5] seed {s}: {st} parse texts short of the ten forms, {ss} Is* sets incomplete")
            try:      # HF-M3: a record that does not load is a named FAIL for this seed, and the check goes on
                engine.run_worker(oracle_w, sc, sd / "oracle.jsonl", priv)
                o = _load(sd / "oracle.jsonl", "oracle", ko, kp[0])
                tf = sd / "timeouts.txt"
                engine.timeouts_from(o, tf)
                engine.run_worker(port_w, sc, sd / "port1.jsonl", priv, timeouts=tf, stop_after=engine.STOP_AFTER)
                engine.run_worker_env(port_w, sc, sd / "port2.jsonl", priv, {"VMC_HEAP_SHIFT": "1"}, timeouts=tf,
                                      stop_after=engine.STOP_AFTER)
                p1 = _load(sd / "port1.jsonl", "port", kp, ko[0])
                p2 = _load(sd / "port2.jsonl", "port", kp, ko[0])
            except STEP_ERRORS as e:
                fails.append(_named(f"seed {s}", e))
                continue
            res = engine.compare_files(sd / "oracle.jsonl", sd / "port1.jsonl", ko, kp, cases)      # its own process (T-B13)
            if res["inconclusive"]:
                fails.append(f"FAIL INCONCLUSIVE (seed {s}): {res['inconclusive']}")
                continue
            fails += ungraded_cases(res, f"seed {s}")      # A07
            fails += ood_share(res, f"seed {s}", ood_max, log)      # HF-H3
            rep = engine.repeat_differences(p1, p2)
            if rep:
                fails.append(f"FAIL [RD4-9] the port's two runs differ (seed {s}): {len(rep)} cases, first case {rep[0][0]}: {report.esc(rep[0][1], 120)}")
            for k, n in records.skip_counts(o).items():
                skips[k] += n
            for path in res["cub"]:
                ng[path.split(".")[1] if "." in path else path] += 1
            for i, (v, d) in sorted(res["verdicts"].items()):
                if v == records.DIFFERENT and first_div is None:
                    mk = re.match(r"step (\d+)", d)      # "step 8 cJSON_Delete: ..." or "step 1: the worker aborted"
                    k = int(mk.group(1)) if mk else 0
                    first_div = (d, f"seed {s} case {i} step {k} (the script: {sc})")
                if v in (records.SAME, records.DIFFERENT):
                    total += 1
                    for call, obs in o[i]["steps"].values():
                        if call in claimed and isinstance(obs, dict) and "skip" not in obs:
                            per_fn[call] += 1
            oc = ood_port_outcomes(res, p1)
            ood_all += oc
            if oc:
                log(ood_line(f"seed {s}", oc))
            dcount = sum(v[0] == records.DIFFERENT for v in res["verdicts"].values())
            _trim_seed(sd, res)
            log(f"seed {s}: {cases} cases: " + ", ".join(f"{k} {n}" for k, n in collections.Counter(v[0] for v in res["verdicts"].values()).items())
                + (f"; {dcount} DIFFERENT" if dcount else ""))
        # ---- the corpus (cJSON: JSONTestSuite)
        if lib == "cjson" and corpus:
            gate("the corpus")
            files = sorted(pathlib.Path(corpus).glob("*.json"))
            sd = w / "corpus"
            sd.mkdir()
            sc = sd / "script.txt"
            sc.write_text(gen_cjson.corpus_script([(f.name, f.read_bytes()) for f in files]))
            try:      # HF-M3: per-case timeouts for the port (RT7 7.37, widened), and a named FAIL on a bad record
                engine.run_worker(oracle_w, sc, sd / "oracle.jsonl", priv)
                o = _load(sd / "oracle.jsonl", "oracle", ko, kp[0])
                tfc = sd / "timeouts.txt"
                engine.timeouts_from(o, tfc)
                engine.run_worker(port_w, sc, sd / "port.jsonl", priv, timeouts=tfc, stop_after=engine.STOP_AFTER)
                p = _load(sd / "port.jsonl", "port", kp, ko[0])
                res = engine.compare(o, p, len(files))
            except STEP_ERRORS as e:
                fails.append(_named("corpus", e))
                res = None
        if lib == "cjson" and corpus and res is not None:
            log(f"corpus {corpus}: {len(files)} files: " + ", ".join(f"{k} {n}" for k, n in collections.Counter(v[0] for v in res["verdicts"].values()).items()))
            oc = ood_port_outcomes(res, p)
            ood_all += oc
            if oc:
                log(ood_line("corpus", oc))
            fails += ood_share(res, "corpus", ood_max, log)      # HF-H3
            cf, cd = corpus_grade(res, [f.name for f in files])
            fails += cf
            if cd and first_div is None:
                first_div = cd
        if total == 0:      # HF-H3: nothing was graded (no seed, 0 cases, or no seed loaded); every later step needs a
            raise NoGraded()  # graded seed's script, so the check goes to its report (FAIL [HF-H3] no graded case)
        # ---- the ASan pass, both sides, on the first seed
        gate("the ASan pass")
        s0 = w / f"seed_{seeds[0]}"
        oo_asan = engine.c_object(ow / "c_asan", c_dir, cflags, priv, src=L["src"], asan=True)
        oa = engine.build_worker(ow / "asan", "oracle", c_dir, [oo_asan], *ko, priv, asan=True, driver=L["driver"])
        weak_asan = bundle.c_object(pw / "hybrid_c_asan", c_dir, cflags, priv, claimed, src=L["src"], asan=True)
        pa = engine.build_worker(pw / "asan", "port", c_dir, [lib2, weak_asan], *kp, priv, asan=True, driver=L["driver"],
                                 extra_flags=["-lpthread", "-ldl"])
        env = {"ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1"}
        tf0 = s0 / "timeouts.txt"      # HF-M3 (RT7 7.37): the first seed's per-case timeouts, from its plain oracle
        tf0 = tf0 if tf0.exists() else None
        try:
            engine.run_worker_env(oa, s0 / "script.txt", s0 / "oracle_asan.jsonl", priv, env, timeouts=tf0)
            engine.run_worker_env(pa, s0 / "script.txt", s0 / "port_asan.jsonl", priv, env, timeouts=tf0,
                                  stop_after=engine.STOP_AFTER)
            av = engine.asan_outcomes(_load(s0 / "oracle_asan.jsonl", "oracle", ko, kp[0]), _load(s0 / "port_asan.jsonl", "port", kp, ko[0]))
        except STEP_ERRORS as e:
            fails.append(_named("the ASan pass", e))
            av = None
        if av is not None:
            ad = [i for i, v in av.items() if v[0] == records.DIFFERENT]
            log(f"ASan pass (both sides, seed {seeds[0]}): {len(ad)} DIFFERENT, {sum(v[0] == records.OUT_OF_DOMAIN for v in av.values())} OUT_OF_DOMAIN")
            if ad:
                fails.append(f"FAIL [RD4-5] the port under ASan, where the C under ASan returned: {len(ad)} cases (first {ad[0]})")
        # ---- O8 (cJSON)
        if lib == "cjson":
            gate("O8")
            o8 = w / "o8.txt"
            o8.write_text(engine.o8_script())
            try:      # HF-M3: the port's O8 run gets timeouts from the C's own O8 run
                engine.run_worker_env(oa, o8, w / "o8_oracle.jsonl", priv, env)
                oo8 = _load(w / "o8_oracle.jsonl", "oracle", ko, kp[0])
                tf8 = w / "o8_timeouts.txt"
                engine.timeouts_from(oo8, tf8)
                engine.run_worker_env(pa, o8, w / "o8_port.jsonl", priv, env, timeouts=tf8, stop_after=engine.STOP_AFTER)
                ov = engine.asan_outcomes(oo8, _load(w / "o8_port.jsonl", "port", kp, ko[0]))
            except STEP_ERRORS as e:
                fails.append(_named("O8", e))
                ov = None
            if ov is not None:
                od = [i for i, v in ov.items() if v[0] == records.DIFFERENT]
                log(f"allocator contract (O8): {'held' if not od else f'{len(od)} cases failed'}")
                if od:
                    fails.append(f"FAIL [O8] Print results freed with libc free failed under ASan in {len(od)} cases")
        # ---- A1 (recorded only)
        loc = engine.comma_locale()
        if lib == "cjson" and loc:
            gate("the comma-decimal run")
            try:      # HF-M3: per-case timeouts; recorded only, so a failure here is a NOTE, not a FAIL
                engine.run_worker_env(oracle_w, s0 / "script.txt", s0 / "oracle_loc.jsonl", priv, {"VMC_LOCALE": loc}, timeouts=tf0)
                engine.run_worker_env(port_w, s0 / "script.txt", s0 / "port_loc.jsonl", priv, {"VMC_LOCALE": loc}, timeouts=tf0,
                                      stop_after=engine.STOP_AFTER)
                lr = engine.compare(_load(s0 / "oracle_loc.jsonl", "oracle", ko, kp[0]), _load(s0 / "port_loc.jsonl", "port", kp, ko[0]), cases)
                notes.append(f"comma-decimal run ({loc}, recorded, not graded): {sum(v[0] == records.DIFFERENT for v in lr['verdicts'].values())} DIFFERENT")
            except STEP_ERRORS as e:
                notes.append(f"NOTE [HF-M3] comma-decimal run ({loc}, recorded, not graded): not made: {report.esc(str(e), 200)}")
        elif lib == "cjson":
            notes.append("comma-decimal run (A1): not made: no comma-decimal locale installed")
        # ---- coverage (RD4-7)
        # coverage over every seed's script (concatenated, case numbers kept apart); the corpus is not in it
        allsc = w / "coverage_script.txt"
        with open(allsc, "w") as out, open(engine.timeouts_path(allsc), "w") as tout:
            base = 0
            for s in seeds:
                for line in (w / f"seed_{s}" / "script.txt").read_text().splitlines():
                    out.write(f"C {int(line[2:]) + base}\n" if line.startswith("C ") else line + "\n")
                tfs = w / f"seed_{s}" / "timeouts.txt"      # HF-M3: the coverage runs get each seed's timeouts, renumbered
                if tfs.exists():
                    for line in tfs.read_text().splitlines():
                        c, sec = line.split()
                        tout.write(f"{int(c) + base} {sec}\n")
                base += cases
        gate("the core coverage runs")
        cov_text = _coverage(L, lib, pw, c_dir, cflags, priv, claimed, allsc, log, unreachable=unreachable, fails=fails,
                             i1=i1)
        # RD4-7 (BV1 amendment 2): the buyer's C's branch sides, over the same cases (the oracle's coverage build).
        # Graded: every side of a claimed function's own body is covered or on BV1's C list (keyed by function, line:col,
        # side); the whole file at least c_file_min percent. Recorded only: each claimed function's static-callee closure.
        clist = read_c_unreachable(c_unreachable) if c_unreachable else set()
        gate("the C coverage run")
        try:
            cw = engine.build_coverage_worker(ow / "cov", "oracle", c_dir, [c_dir / L["src"]], canary.new_canary(), "coverage",
                                              priv, extra_flags=list(cflags), driver=L["driver"])
            space_check(ow, allsc, "the C coverage run", log)
            cprof = engine.run_coverage(cw, allsc, ow / "cov_run", priv)
            ccov = engine.coverage_by_function(cw, cprof, c_dir / L["src"], ow / "cov_run")
            tb = sum(v["branches"] for v in ccov.values())
            tc = sum(v["covered"] for v in ccov.values())
            if tb == 0:
                raise RuntimeError(f"no branch of {L['src']} measured")
            pct = 100 * tc / tb
            low = c_file_min is not None and pct < c_file_min
            log(f"C branch coverage, the whole of {L['src']} (callees included): {tc}/{tb} ({pct:.1f}%)" + ("  (under the floor)" if low else ""))
            if low:
                fails.append(f"FAIL [RD4-7] your C's branch coverage, the whole file: {pct:.1f}%, under the floor {c_file_min}%")
            unl = lambda fn, sides: [(p, sd) for p, sd, hit in sides if not hit and (fn, p, sd) not in clist]
            for fn in sorted(claimed):
                v = ccov.get(fn)
                if v and v["branches"]:
                    miss = unl(fn, v["sides"])
                    log(f"C branch coverage: {v['covered']:4d}/{v['branches']:<4d}  {fn}; uncovered and not on BV1's C list: {len(miss)}")
                    for p, sd in miss:
                        fails.append(f"FAIL [RD4-7] your C's {fn}: branch {p} {sd} not covered and not on BV1's C list")
                else:
                    log(f"C branch coverage:   no branches  {fn}")
            try:      # the static-callee closure: recorded, not graded, in v1 (BV1 amendment 2)
                cl = engine.static_closures(c_dir, L["src"], cflags, ow / "closure", priv)
                for fn in sorted(claimed):
                    mem = cl.get(fn, set())
                    sides = [(m, x) for m in mem if m in ccov for x in ccov[m]["sides"] if (m, x[0], x[1]) not in clist]
                    c = sum(1 for _, x in sides if x[2])
                    log(f"C closure coverage (recorded, not graded): {c:4d}/{len(sides):<4d} sides not on BV1's C list  {fn} ({len(mem)} functions)")
            except RuntimeError as e:
                log(f"C closure coverage not measured (recorded only): {e}")
        except RuntimeError as e:
            log(f"C coverage not measured: {e}")
            fails.append(f"FAIL [RD4-7] your C's branch coverage was not measured: {e}")
    except NoGraded:
        log("HF-H3: no graded case, so the ASan pass, O8, the comma-decimal run and coverage were not run")
    except engine.BudgetOut:
        stopped_by_budget = True
        fails.append(f"FAIL [budget] stopped at {at[0]}: the budget of {budget_min:g} min ran out")
    seeds = seeds or []
    # ---- report
    log(ood_line("seeds and corpus", ood_all) if ood_all else
        "OUT_OF_DOMAIN (seeds and corpus): 0 cases where the C did not return (recorded only, not graded)")
    for line in report.skip_lines(dict(skips))[:40]:
        log(line)
    if ng:
        log("error-path output differs: the C leaves partial output, the translation writes none (the scaffold's API "
            f"defines no output on error): {sum(ng.values())} calls")
    for k in sorted(claimed):
        log(f"cases per function: {per_fn.get(k, 0):7d}  {k}" + ("  (under N)" if n_min and per_fn.get(k, 0) < n_min else ""))
        if n_min and per_fn.get(k, 0) < n_min:
            fails.append(f"FAIL [BV1.2] {k}: {per_fn.get(k, 0)} cases, under N = {n_min}")
        if per_fn.get(k, 0) == 0:      # HF-H3: whatever --n-min is
            fails.append(f"FAIL [HF-H3] {k}: 0 graded cases")
    if claimed and total == 0:
        fails.append("FAIL [HF-H3] no graded case")
    notes.append("raw records: removed after each seed was graded; each seed's verdicts and its first DIFFERENT case's "
                 "records are kept")
    for n in notes:
        log(n)
    took = time.monotonic() - t_start
    log(f"wall time: {took:.0f} s" + (f" (budget {budget_min} min)" if budget_min else ""))
    if budget_min and took > 60 * budget_min and not stopped_by_budget:
        fails.append(f"FAIL [budget] the check took {took / 60:.1f} min, over the budget of {budget_min} min")
    return _result(fails, sorted(claimed), kept, c_dir / L["src"], c_sha, total, seeds, f"sha256 {sha1}, built with {toolchain.versions()}", cov_text, log,
                   lib, L, first_div=first_div, not_run=not_run, exercised=sum(per_fn.get(k, 0) > 0 for k in claimed),
                   not_graded=not_graded)


def _coverage(L, lib, pw, c_dir, cflags, priv, claimed, script, log, unreachable=None, fails=None, i1=None):
    fails = fails if fails is not None else []
    i1 = i1 or {}
    try:
        space_check(pw, script, "the core coverage runs", log)
        lib_cov = bundle.build(pw, priv, coverage=True, glue=L["glue"])
        lc = bundle.claimed_lib(lib_cov, claimed, pw / "lib_cov_claimed.a", all_syms=L["all"])
        weak = bundle.c_object(pw / "cov_c", c_dir, cflags, priv, claimed, src=L["src"])
        rr = toolchain.rust_runtime_for_port()      # A1: clang's LLVM is not rustc's; rustc's profile runtime is used
        if rr:
            log(f"A1: clang's LLVM {toolchain.clang()[1]} is not rustc's ({toolchain.rust()['llvm_major']}): the core's "
                "coverage worker uses rustc's profile runtime; its driver is not instrumented")
        wk = engine.build_coverage_worker(pw / "cov", "port", c_dir, [lc, weak], canary.new_canary(), "coverage", priv,
                                          extra_flags=["-lpthread", "-ldl"], driver=L["driver"], rust_runtime=rr)
        t0 = time.monotonic()
        prof = engine.run_coverage(wk, script, pw / "cov_run", priv, stop_after=engine.STOP_AFTER, llvm="rust")
        t_plain = time.monotonic() - t0
        res = engine.coverage_regions(wk, prof, pw / "rust" / "core" / "src", pw / "cov_run", alias=f"{bundle.FIXED}/rust/core/src")
        lines, fl = bv1_16(res, read_unreachable(unreachable) if unreachable else None)
        for line in lines:
            log(line)
        fails += fl
        observed = _observed(lib, wk, script, pw, priv, res, t_plain, log, fails, i1)
        return f"Rust core region coverage {res['covered']}/{res['regions']}" + (f"; observed {observed}" if observed else "")
    except records.PortStopped as e:      # HF erratum E2.2
        fails.append(f"FAIL [HF-M3] the core coverage runs: {e}")
        return "coverage not measured (the port stopped)"
    except RuntimeError as e:
        log(f"coverage not measured: {e}")
        fails.append(f"FAIL [BV1.16] the core's region coverage was not measured: {e}")
        return "coverage not measured"


RECORDS_PER_SCRIPT = 5.0      # a coverage run's records file is about 5x its script (E3.3's diagnostic: 6.11 / 1.22 GB)
SPACE_FLOOR = 8 * 2**30


def space_check(where, script, what, log):
    """Logs the temp space before a coverage run, and a WARN (recorded, not a FAIL) when it is under twice the
    expected records file or 8 GiB, whichever is larger: a shortage shows here, not as a failed profile merge."""
    free = shutil.disk_usage(where).free
    expect = RECORDS_PER_SCRIPT * pathlib.Path(script).stat().st_size
    need = max(2 * expect, SPACE_FLOOR)
    log(f"temp space before {what}: {free / 2**30:.1f} GiB free; the records file expected about {expect / 2**30:.1f} GiB")
    if free < need:
        log(f"WARN temp space: {free / 2**30:.1f} GiB free is under {need / 2**30:.1f} GiB (twice the expected records file, "
            f"at least 8 GiB) before {what}; a full temp disk fails the profile merge")
    return free >= need


def _observed(lib, wk, script, pw, priv, res, t_plain, log, fails, i1):
    """BV1-I1 I1.O: the observed run (VMC_OBSERVE=1: a partial call adds no count), I1.4 on it, and the export (I1.6).
    Returns "k/n" or None."""
    table = read_observation(i1["observation"]) if i1.get("observation") else None
    if table is not None:
        part = sorted(k for k, v in table.items() if v["class"] == "partial")
        log(f"I1 observation table: {i1['observation']} ({len(table)} entries; partial: {', '.join(part) or 'none'})")
    if lib != "cjson":
        log("I1.4: the toy's observation table has no partial entry: the observed measure is the plain one")
        _export(i1.get("export"), res, res, log, fails)
        return None
    try:
        secs = engine.prf_sections(wk)
    except RuntimeError as e:
        secs = None
        fails.append(f"FAIL [I1.O] the coverage worker's ELF sections were not read: {e}")
    if secs is not None:
        log("I1.O counter sections (saved and restored around a partial call): "
            + ", ".join(f"{n} {secs[n]} bytes" for n in engine.PRF_COUNTERS if n in secs)
            + "; not counters: " + ", ".join(n for n in sorted(secs) if n in engine.PRF_NOT_COUNTERS))
        for n in sorted(set(secs) - set(engine.PRF_COUNTERS) - set(engine.PRF_NOT_COUNTERS)):
            fails.append(f"FAIL [I1.O] the coverage worker has a profile section BV1 does not handle: {n}")
        if not secs.get("__llvm_prf_cnts"):
            fails.append("FAIL [I1.O] the coverage worker has no counter section")
    t0 = time.monotonic()
    prof = engine.run_coverage(wk, script, pw / "cov_obs_run", priv, extra_env={"VMC_OBSERVE": "1"},
                               stop_after=engine.STOP_AFTER, llvm="rust")
    t_obs = time.monotonic() - t0
    obs = engine.coverage_regions(wk, prof, pw / "rust" / "core" / "src", pw / "cov_obs_run",
                                  alias=f"{bundle.FIXED}/rust/core/src")
    log(f"I1.O coverage worker wall time: plain {t_plain:.0f} s, observed {t_obs:.0f} s "
        f"(the counter copying's slowdown: x{t_obs / max(t_plain, 1e-9):.2f})")
    if obs["regions"] != res["regions"]:
        fails.append(f"FAIL [I1.O] the observed run mapped {obs['regions']} regions, the plain run {res['regions']}")
    listed = read_unobserved(i1["unobserved"], table) if i1.get("unobserved") else None
    exec_only = every_caller_partial(table, bundle.DATA / "core_api.pin") if table is not None else frozenset()
    log(f"I1.4 (E1.1) pinned core functions every caller of which is partial: {', '.join(sorted(exec_only)) or 'none'}")
    lines, fl = i1_4(res, obs, listed, exec_only)
    for line in lines:
        log(line)
    fails += fl
    _export(i1.get("export"), res, obs, log, fails)
    return f"{obs['covered']}/{obs['regions']}"


def i1_4(res, obs, listed, exec_only=frozenset()):
    """I1.4: every region the plain run covered is covered by a full call (the observed run), or is on the
    unobserved list (each exemption printed with its table entry and reason). A region no run covered is BV1.16's.
    exec_only (E1.1): pinned core functions every caller of which is partial; a region in the body of one of them (its
    function, by name) is graded by execution only, and printed so. Its helpers are other functions and stay here.
    listed None: recorded only."""
    lines, fails = [], []
    plain_unc = {u[:5] for u in res["uncovered"]}
    for u, k in zip(obs["uncovered"], obs["keys"]):
        if u[:5] in plain_unc:
            continue
        where = f"{u[0]}:{u[1]}:{u[2]}-{u[3]}:{u[4]}  {k[0]}: {report.esc(k[1], 60)} #{k[2]}"
        if k[0] in exec_only:
            lines.append(f"core region executed, not observed: {where}  graded by execution (BV1.16): every caller partial")
            continue
        if listed is not None and k in listed:
            e, why = listed[k]
            lines.append(f"core region executed, not observed, exempt by the unobserved list: {where}  (entry {e}: {why})")
        else:
            lines.append(f"core region executed, not observed: {where}" + ("  (NOT on the unobserved list)" if listed is not None else ""))
            if listed is not None:
                fails.append(f"FAIL [I1.4] a core region no full call reached and the unobserved list does not name: "
                             f"{u[0]}:{u[1]}:{u[2]} in {k[0]}")
    if obs["regions"] == 0:
        fails.append("FAIL [I1.4] the observed run measured no region")
    return lines, fails


def _export(d, res, obs, log, fails):
    """I1.6: the per-region counts, executed and observed, in the run dir: file, line:col-line:col, function, counts."""
    if not d:
        log("I1.6: the per-region counts were not exported (no export dir given)")
        return
    d = pathlib.Path(d)
    d.mkdir(parents=True, exist_ok=True)
    out = d / "core_regions.tsv"
    with open(out, "w") as f:
        f.write("# file\tregion\tfunction\texecuted\tobserved\n")
        for k in sorted(res["counts"]):
            f.write(f"{k[0]}\t{k[1]}:{k[2]}-{k[3]}:{k[4]}\t{engine._core_fn_cached(res['names'][k])}\t"
                    f"{res['counts'][k]}\t{obs['counts'].get(k, 0)}\n")
    log(f"I1.6: the per-region counts written: {out} ({len(res['counts'])} regions)")


def read_observation(path):
    """BV1-I1's observation table: tab-separated id, glue entry, condition, class (full|partial), dropped output, the
    pinned core function(s) the entry calls (comma-separated; E1.1), reason; '#' lines are comments.
    Returns {id: {...}}."""
    out = {}
    for n, line in enumerate(pathlib.Path(path).read_text().splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        core = [x.strip() for x in f[5].split(",")] if len(f) == 7 else []
        if len(f) != 7 or f[3] not in ("full", "partial") or not f[6].strip() or f[0] in out or not all(core):
            raise ValueError(f"{path}:{n}: want id, entry, condition, full|partial, dropped output, core function(s), reason")
        out[f[0]] = {"entry": f[1], "condition": f[2], "class": f[3], "dropped": f[4], "core": core, "reason": f[6]}
    return out


def every_caller_partial(table, pin_path):
    """E1.1: the pinned core API functions whose every table row is partial (their bodies are graded by execution,
    BV1.16, not by I1.4). Each core function the table names must be a `pub fn` of the pin, or ValueError."""
    import re as _re
    pinned = set(_re.findall(r"^pub fn ([A-Za-z_][A-Za-z0-9_]*)", pathlib.Path(pin_path).read_text(), _re.M))
    classes = {}
    for k, v in table.items():
        for fn in v["core"]:
            if fn not in pinned:
                raise ValueError(f"observation table entry {k}: {fn!r} is not a function of the pinned core API")
            classes.setdefault(fn, set()).add(v["class"])
    return frozenset(fn for fn, c in classes.items() if c == {"partial"})


def read_unobserved(path, table):
    """BV1-I1's unobserved list (the reviewer's R1): function, text, occurrence, the observation table's entry (a
    partial one, whose dropped output is the only thing the region computes), reason.
    Returns {(function, text, occurrence): (entry, reason)}."""
    out = {}
    for n, line in enumerate(pathlib.Path(path).read_text().splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 5 or not f[4].strip():
            raise ValueError(f"{path}:{n}: want function, text, occurrence, table entry, reason")
        if table is None or f[3] not in table or table[f[3]]["class"] != "partial":
            raise ValueError(f"{path}:{n}: {f[3]!r} is not a partial entry of the observation table")
        out[(f[0], f[1], int(f[2]))] = (f[3], f[4])
    return out


PARSE_FORMS = {("cJSON_Parse", None, None), ("cJSON_ParseWithLength", None, None)} | {
    (f, slot, z) for f in ("cJSON_ParseWithOpts", "cJSON_ParseWithLengthOpts") for slot in ("O", "N") for z in (True, False)}
IS_FNS = frozenset(gen_cjson.IS_FNS)


def fanout_check(text):
    """I1.5 on a script: (parse texts, those short of the ten forms, Is* sets, those incomplete). A parse text is keyed
    by its bytes without NUL (Parse and ParseWithOpts take it so), per case; an Is* set is a run of consecutive Is*
    steps on one handle. A NULL text (one step) has no text and is not counted."""
    nt = st = ns = ss = 0

    def end_case(texts, run):
        nonlocal nt, st, ns, ss
        for forms in texts.values():
            nt += 1
            st += forms != PARSE_FORMS
        if run:
            ns += 1
            ss += run[1] != IS_FNS

    texts, run = {}, None
    for line in text.splitlines():
        if line.startswith("C ") or line == "D":
            end_case(texts, run)
            texts, run = {}, None
            continue
        if not line.startswith("S "):
            continue
        f = line.split()
        fn, a = f[1], f[2:]
        if fn in IS_FNS:
            if run and run[0] == a[0] and fn not in run[1]:
                run = (run[0], run[1] | {fn})
            else:
                if run:
                    ns += 1
                    ss += run[1] != IS_FNS
                run = (a[0], frozenset([fn]))
            continue
        if run:
            ns += 1
            ss += run[1] != IS_FNS
            run = None
        if not fn.startswith("cJSON_Parse") or not a or a[0] == "N":
            continue
        t = bytes.fromhex(a[0][1:] if a[0][0] == "S" else a[0].split(":", 1)[1]).replace(b"\0", b"")
        form = (fn, a[-2], a[-1] == "I0") if fn.endswith("Opts") else (fn, None, None)
        texts.setdefault(t, set()).add(form)
    end_case(texts, run)
    return nt, st, ns, ss


def corpus_grade(res, names):
    """The corpus's comparison (engine.compare) -> (FAIL lines, first divergence or None). Two sides that cover
    different cases, or the wrong count, make it INCONCLUSIVE, a named FAIL as in the seed loop (pre-audit A01: it
    used to give no FAIL and no divergence, so the run could PASS). Else the first DIFFERENT file, if any."""
    if res["inconclusive"]:
        return [f"FAIL INCONCLUSIVE (corpus): {res['inconclusive']}"], None
    cdiff = [(i, d) for i, (v, d) in res["verdicts"].items() if v == records.DIFFERENT]
    return (ungraded_cases(res, "corpus", names),
            (cdiff[0][1], f"corpus file {names[cdiff[0][0]]}") if cdiff else None)


def ood_port_outcomes(res, port):
    """For the cases graded OUT_OF_DOMAIN (the C crashed, hung or hit a sanitizer, so the rule does not compare the
    case): what the port did on each, as its record's outcome class (returned, crashed, timed out, sanitizer; "missing"
    if the port has no record of the case). Recorded only, never graded: OUT_OF_DOMAIN stays outside the comparison
    (rule r2), and nothing here adds a FAIL. Returns a Counter {outcome: cases}."""
    out = collections.Counter()
    for i, (v, _) in res["verdicts"].items():
        if v == records.OUT_OF_DOMAIN:
            out[port[i].get("outcome", "returned") if i in port else "missing"] += 1
    return out


def ood_line(where, counts):
    """The log line for ood_port_outcomes' counts. The total says "(seeds and corpus)": the ASan pass and O8 count
    their own OUT_OF_DOMAIN cases on their own log lines, which this total does not include."""
    parts = ", ".join(f"{k} {n}" for k, n in sorted(counts.items()))
    return (f"OUT_OF_DOMAIN ({where}): {sum(counts.values())} cases where the C did not return; the port on them: "
            f"{parts} (recorded only, not graded)")


def ungraded_cases(res, where, names=None):
    """Pre-audit A07: a case the rule could not grade (records.compare_case's INCONCLUSIVE: the two workers ran
    different calls, or the port has steps the C does not) is a named FAIL, never part of a PASS. It used to be only
    counted in the log line. One FAIL line per seed (or for the corpus), naming the count and the first case."""
    bad = [(i, d) for i, (v, d) in sorted(res["verdicts"].items()) if v == records.INCONCLUSIVE]
    if not bad:
        return []
    i, d = bad[0]
    first = f"file {names[i]}" if names else f"case {i}"
    return [f"FAIL INCONCLUSIVE ({where}): {len(bad)} case(s) the rule could not grade; first {first}: {report.esc(d, 120)}"]


def probe_all_timed_out(cases):
    """HF erratum E3: True when a probe batch's record has at least one case and every case's outcome is "timed out".
    A case with no outcome (no done line) does not count as timed out, so such a batch goes on as before."""
    return bool(cases) and all(e.get("outcome") == "timed out" for e in cases.values())


class NoGraded(Exception):
    """HF-H3: the seeds and the corpus graded no generated case; the later steps are skipped."""


def ood_share(res, where, ood_max, log):
    """HF-H3: the share of a seed's, or the corpus's, cases graded OUT_OF_DOMAIN (the C did not return), always
    logged; over ood_max percent it is `FAIL [HF-H3] too few graded cases`: the check can't claim it exercised the C's
    behaviour there."""
    n = len(res["verdicts"])
    k = sum(v[0] == records.OUT_OF_DOMAIN for v in res["verdicts"].values())
    pct = 100 * k / n if n else 0.0
    log(f"OUT_OF_DOMAIN share ({where}): {k} of {n} cases ({pct:.2f}%); the limit {ood_max:g}%")
    if n and pct > ood_max:
        return [f"FAIL [HF-H3] too few graded cases ({where}): {k} of {n} cases OUT_OF_DOMAIN ({pct:.2f}%), over the "
                f"{ood_max:g}% limit"]
    return []


def _result(fails, claimed, kept, c_path, c_sha, cases, seeds, tested, cov, log, lib, L, first_div=None, not_run=(),
            exercised=0, not_graded=()):
    for f in fails:
        log(f)
    for n in not_run:      # each NOT RUN line is printed before the RESULT line, which counts them (the reviewer, 2026-12-17)
        log(n)
    line = report.result_line(fails=fails, c_path=str(c_path), c_sha256=c_sha, cases=cases, claimed=claimed,
                              exercised=exercised, kept=kept,
                              seeds=seeds, tested_build=tested, coverage=cov, mode=f"bundle ({lib})",
                              first_divergence=first_div, not_run=not_run, not_graded=not_graded)
    log(line)
    return 0 if line.startswith("RESULT: PASS") else 3 if line.startswith("RESULT: NOT GRADED") else 1


def read_c_unreachable(path):
    """BV1's C list (amendment 2): tab-separated function, line:col, side (True|False), reason; '#' lines are comments.
    Returns {(function, line:col, side)}."""
    out = set()
    for n, line in enumerate(pathlib.Path(path).read_text().splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 4 or f[2] not in ("True", "False") or not f[3].strip():
            raise ValueError(f"{path}:{n}: want function, line:col, side, reason")
        out.add((f[0], f[1], f[2]))
    return out


def read_unreachable(path):
    """BV1's list: {(function, text, occurrence): reason}."""
    out = {}
    for line in pathlib.Path(path).read_text().splitlines():
        f = line.split("\t")
        if len(f) >= 4 and not line.startswith("#"):
            out[(f[0], f[1], int(f[2]))] = f[3]
    return out


def bv1_16(res, listed):
    """BV1.16 on a coverage result: report lines (every exemption applied, with its reason) and FAIL lines. No region
    measured at all is a FAIL (a broken coverage build). listed None: recorded only, nothing graded."""
    lines, fails = [], []
    if res["regions"] == 0:
        fails.append("FAIL [RD4-7] the core's coverage measured no region (a broken coverage build)")
    for u, k in zip(res["uncovered"], res["keys"]):
        where = f"{u[0]}:{u[1]}:{u[2]}-{u[3]}:{u[4]}  {k[0]}: {report.esc(k[1], 60)} #{k[2]}"
        if listed is not None and k in listed:
            lines.append(f"core region uncovered, exempt by BV1's list: {where}  (reason: {listed[k]})")
        else:
            lines.append(f"core region uncovered: {where}" + ("  (NOT on BV1's list)" if listed is not None else ""))
            if listed is not None:
                fails.append(f"FAIL [BV1.16] a core region no case reached and BV1's list does not name: {u[0]}:{u[1]}:{u[2]} in {k[0]}")
    return lines, fails


def _trim_seed(sd, res):
    """The reviewer's ruling: once a seed is graded, its raw records are removed (they can exceed the temp disk); kept
    are the verdict summary, the first DIFFERENT case's lines from each record file in full, and the script."""
    import json as _json
    summ = {str(i): list(v) for i, v in res["verdicts"].items()}
    (sd / "verdicts.json").write_text(_json.dumps({"inconclusive": res["inconclusive"], "verdicts": summ}) + "\n")
    first = next((i for i, (v, _) in sorted(res["verdicts"].items()) if v == records.DIFFERENT), None)
    for name in ("oracle.jsonl", "port1.jsonl", "port2.jsonl"):
        f = sd / name
        if not f.exists():
            continue
        if first is not None:
            with open(f) as src, open(sd / f"first_different_{name}", "w") as dst:
                for line in src:
                    if f'"case":{first},' in line.replace(" ", "") or line.startswith('{"vmc"'):
                        dst.write(line)
        f.unlink()
    (sd / "RAW_RECORDS_REMOVED").write_text("the raw records were removed after grading (verdicts.json kept)\n")