"""stb S-D, the mutation sample of the port's core (zlib + PNG; texts b r1 §S-D, plan conditions 5 and 7). DRAFT.
Recorded, not graded (STB.8): the survivors are triaged after the run, and nothing is re-run.

It reuses dev_common's library-neutral steps:
- list_mutants: cargo-mutants (pinned) lists the core crate's mutants in the box, offline, on a fresh checked copy of
  the pinned core; mutants whose line is inside BEGIN/END GIVEN are dropped before the sample (condition 5). The kept
  list is written (mutants_kept.json) and its sha256 is the list sha256 the plan and the report name.
- corpus_sample: a fixed sample of the pinned corpus's files, by seed.
- compare_only (the `stb-mutant` subcommand): one core tree behind the shim (rebuilt against that tree), the C's two
  builds, the comparison on the fixed seed and on the fixed corpus sample, under the rule's own marks (alloc NULL,
  uninitialised reads). No sanitizer pass, no coverage. It prints no RESULT line, only `S-D VERDICT: <class> — <why>`,
  and exits with the class's code (never 0).
- run_sample (the `stb-ld` subcommand): dev_common.run_sample with this library's list, corpus sample and child.

The classes: dev_common's (survived, caught-mismatch, caught-other, unviable, error) plus its own not-graded (no case
was graded: every case OUT_OF_DOMAIN); "not run (budget)" is the runner's. The baseline must survive.
Reading boundary (condition 8): only the two pinned core files; nothing else of the pipeline's.
"""
import collections
import json
import pathlib
import random
import sys

from . import canary, check_stb, dev_common, engine, gen_stb, pins, records, report
from .dev_common import LdError
from .ports import stb_shim

CLASSES = {**dev_common.CLASSES, "not-graded": 15}      # never "survived", never "error"
CORPUS_SAMPLE = 128      # a dev value; the amendment pins it
LABEL = "S-D"
PLAN_WHAT = "S-D (stb_image zlib + PNG): the mutation sample's plan, written before any mutant is applied"


def package_of(port):
    for line in (pathlib.Path(port) / "core" / "Cargo.toml").read_text().splitlines():
        if line.startswith("name = "):
            return line.split('"')[1]
    raise LdError("the core crate's package name was not found")


def _line(m):
    try:
        return int(m["span"]["start"]["line"])
    except (KeyError, TypeError, ValueError):
        raise LdError(f"cargo-mutants gave no start line for {m.get('name')!r}; the given region can't be excluded")


def drop_given(mutants, lib_text):
    """Condition 5: the mutants whose start line is inside the given region (BEGIN through END, 1-based inclusive) go.
    Returns (kept, dropped). A mutant in any file but src/lib.rs is refused (the core is that one file)."""
    b, e, _ = stb_shim.given_region(lib_text)
    kept, dropped = [], []
    for m in mutants:
        if m.get("file") != "src/lib.rs":
            raise LdError(f"a mutant outside core/src/lib.rs: {m.get('file')!r}")
        (dropped if b + 1 <= _line(m) <= e + 1 else kept).append(m)
    return kept, dropped


def list_mutants(pinned, core_sums, work, priv):
    """Returns (the kept list, the kept list's sha256, its path)."""
    work = pathlib.Path(work)
    data, full_sha, _ = dev_common.list_mutants(pinned, core_sums, work, priv, package_of, crate_rel="core")
    kept, dropped = drop_given(data, (pathlib.Path(pinned) / "core" / "src" / "lib.rs").read_text(encoding="utf-8"))
    if not kept:
        raise LdError("no mutant is left outside the given region")
    out = work / "mutants_kept.json"
    out.write_text(json.dumps(kept, indent=1) + "\n")
    (work / "mutants_dropped_given.txt").write_text(
        f"cargo-mutants listed {len(data)} (sha256 {full_sha}); {len(dropped)} inside the given region dropped "
        f"(condition 5); {len(kept)} kept\n" + "".join(m["name"] + "\n" for m in dropped))
    return kept, pins.sha256(out), out


def corpus_sample(corpus_root, seed, n=None):
    """The fixed corpus sample: n (default CORPUS_SAMPLE) of the pinned corpus's files, drawn by seed, in SHA256SUMS
    order; its script (gen_stb.corpus_script). All of them when n is at least the corpus's size."""
    n = CORPUS_SAMPLE if n is None else n
    ins = gen_stb.corpus_inputs(corpus_root)
    idx = sorted(random.Random(seed).sample(range(len(ins)), min(n, len(ins))))
    return [("corpus", i) for i in idx], gen_stb.corpus_script([ins[i] for i in idx])


def n_cases(script):
    return sum(1 for line in script.splitlines() if line.startswith("C "))


def _verdict(cls, why, log):
    log(f"{LABEL} VERDICT: {cls} — {why}")
    return cls


def compare_only(core_root, c_dir, seed, cases, sample_script, work, log=print):
    """Returns the class. Prints `S-D VERDICT: <class> — <why>` and never a RESULT line."""
    work = pathlib.Path(work).resolve()
    priv = work / "private"
    priv.mkdir(parents=True, exist_ok=True)
    c_dir = pathlib.Path(c_dir).resolve()
    try:
        c_sha = canary.sha256_file(c_dir / "stb_image.h")
        oz = check_stb.c_impl(work / "oracle", c_dir, priv)
        op = check_stb.c_impl(work / "oracle_p", c_dir, priv, pattern=True)
        stb_shim.prepare(core_root, None, work / "port", log=log, mutant_copy=True)
    except (RuntimeError, OSError) as e:
        return _verdict("error", f"before the port's build: {report.esc(str(e), 300)}", log)
    try:
        objs, libs = stb_shim.build(work / "port", c_dir, priv)
    except RuntimeError as e:
        return _verdict("unviable", report.esc(str(e), 300), log)
    try:
        kp = (canary.new_canary(), canary.sha256_file(objs[0]))
        ko, kq = (canary.new_canary(), c_sha), (canary.new_canary(), c_sha)
        oracle_w = engine.build_worker(work / "oracle", "oracle", c_dir, [oz], *ko, priv, driver=check_stb.DRIVER)
        pattern_w = engine.build_worker(work / "oracle_p", "oracle", c_dir, [op], *kq, priv, driver=check_stb.DRIVER)
        port_w = engine.build_worker(work / "port", "port", c_dir, objs, *kp, priv, driver=check_stb.DRIVER, libs=libs)
    except (RuntimeError, OSError) as e:
        return _verdict("error", f"the workers did not build: {report.esc(str(e), 300)}", log)
    jobs = [(f"seed {seed}", gen_stb.generate(seed, cases), cases),
            ("corpus sample", sample_script, n_cases(sample_script))]
    passes, by, shim_counts, fails = [], collections.Counter(), collections.Counter(), []
    timeouts = 0      # a code-review fix: the port's per-case timeouts (dev_common reads them)
    for where, text, n in jobs:
        sd = work / where.replace(" ", "_")
        sd.mkdir()
        sc = sd / "script.txt"
        sc.write_text(text)
        try:
            o = check_stb.graded(check_stb._side(oracle_w, sc, sd / "oracle.jsonl", priv, "oracle", ko, kp[0]))
        except RuntimeError as e:
            return _verdict("error", f"{where}: the C side did not run: {report.esc(str(e), 200)}", log)
        tf = sd / "timeouts.txt"
        engine.timeouts_from(o, tf)
        try:
            q = check_stb.graded(check_stb._side(pattern_w, sc, sd / "oracle_p.jsonl", priv, "oracle", kq, kp[0],
                                                 timeouts=tf))
        except RuntimeError as e:
            return _verdict("error", f"{where}: the C's pattern build did not run: {report.esc(str(e), 200)}", log)
        try:
            pr = check_stb.graded(check_stb._side(port_w, sc, sd / "port.jsonl", priv, "port", kp, ko[0], timeouts=tf))
        except RuntimeError as e:
            passes.append((where, f"the port side: {report.esc(str(e), 160)}"))
            continue
        timeouts += port_timeouts(sd / "port.jsonl")
        check_stb.shim_events(pathlib.Path(str(sd / "port.jsonl") + ".err"), where, fails, shim_counts)
        try:
            res = engine.compare_files(sd / "oracle.jsonl", sd / "port.jsonl", ko, kp, n, reduction="stb")
        except (records.RecordError, RuntimeError) as e:
            passes.append((where, f"not compared: {report.esc(str(e), 160)}"))
            continue
        if not res["inconclusive"]:      # the rule's C-only marks, as check_stb makes them
            check_stb.mark_alloc_null(res, o, q)
            check_stb.leak_rule(res, o, pr)      # r5 erratum E2, as in the check
            for i, (v, _) in list(res["verdicts"].items()):
                if v != records.OUT_OF_DOMAIN and i in q and records.compare_case(o[i], q[i])[0] != records.SAME:
                    res["verdicts"][i] = (records.OUT_OF_DOMAIN, "the C reads uninitialised memory")
            by.update(v for v, _ in res["verdicts"].values())
        passes.append((where, res))
        log(f"{where}: {n} cases")
    for f in fails:
        log(f)
    expected = sum(n for _, _, n in jobs)
    cls, why = dev_common.classify(passes, expected)
    if cls == "caught-other" and by and by[records.SAME] == 0 and by[records.DIFFERENT] == 0 \
            and by[records.OUT_OF_DOMAIN] == expected:
        cls, why = "not-graded", f"no case graded: all {expected} OUT_OF_DOMAIN"
    return _verdict(cls, f"{why}; shim FAIL events {shim_counts['FAIL']}; port per-case timeouts {timeouts}", log)


def port_timeouts(path):
    """The port side's cases that ended "timed out" in its record (0 if there is no record)."""
    try:
        with open(path, "rb") as pf:
            return sum(1 for line in pf if b'"done":true' in line and b'"outcome":"timed out"' in line)
    except OSError:
        return 0


def run_sample(pinned_core, core_sums, c_dir, corpus_root, k, cases, budget_min, work, seed=None, corpus_seed=None,
               log=print, mutant_argv=None):
    """The whole sample (dev_common.run_sample). Returns the report's lines. mutant_argv: the command that runs
    stb-mutant (tests may pass their own); the default is this Python on verimun-check's own bin."""
    base = mutant_argv or [sys.executable, "-I", str(pathlib.Path(__file__).resolve().parents[1] / "bin" / "verimun-check"),
                           "stb-mutant"]

    def child(port, keep, w, s):
        return base + ["--core", str(port), "--keep", str(keep), "--c", str(c_dir), "--seed", str(s), "--cases",
                       str(cases), "--corpus-sample", str(w / "corpus_sample_script.txt")]

    return dev_common.run_sample(pinned_core, core_sums, k, cases, budget_min, work,
                                 list_fn=lambda *a: list_mutants(*a), corpus_fn=lambda s: corpus_sample(corpus_root, s),
                                 child_argv=child, plan_what=PLAN_WHAT, label=LABEL, child_name="stb-mutant",
                                 seed=seed, corpus_seed=corpus_seed, log=log, timeout_factor=dev_common.TIMEOUT_FACTOR,
                                 timeout_min=dev_common.TIMEOUT_MIN, crate_rel="core", classes=CLASSES)
