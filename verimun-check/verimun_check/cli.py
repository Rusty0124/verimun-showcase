"""verimun-check's command line. Slice 1: the engine only (box probe, record check, version).
The check command itself arrives with the driver (slice 2) and bundle mode (slice 3)."""
import argparse
import json
import sys
import tempfile

from . import VERSION, box, records


def main(argv=None):
    ap = argparse.ArgumentParser(prog="verimun-check")
    ap.add_argument("--version", action="version", version=f"verimun-check {VERSION}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("box-probe", help="can a box start here?")
    rc = sub.add_parser("compare-records", help="compare an oracle and a port record file (engine self-test)")
    rc.add_argument("oracle"), rc.add_argument("port"), rc.add_argument("--keys", required=True,
                                                                         help="JSON: {oracle:[canary,build], port:[canary,build]}")
    cv = sub.add_parser("coverage-c", help="measure the buyer's C's coverage under BV1's generator (dev; not a check)")
    cv.add_argument("--c", required=True, help="a directory with the buyer's cJSON.c and cJSON.h")
    cv.add_argument("--seed", type=int, required=True)
    cv.add_argument("--cases", type=int, default=1000)
    cv.add_argument("--work", required=True)
    ck = sub.add_parser("coverage-core", help="measure a bundle core's region coverage under BV1's generator (dev; not a check)")
    ck.add_argument("--bundle", required=True)
    ck.add_argument("--c", required=True)
    ck.add_argument("--seed", type=int, required=True)
    ck.add_argument("--cases", type=int, default=3000)
    ck.add_argument("--keep", help="keep the work dir here (else a temporary dir, removed)")
    ch = sub.add_parser("check", help="check a bundle's Rust against your C (bundle mode)")
    ch.add_argument("--bundle", required=True, help="the bundle's directory (only rust/core/src is read)")
    ch.add_argument("--c", required=True, help="the directory of your C (cJSON.c and cJSON.h, or toy.c and toy.h)")
    ch.add_argument("--lib", choices=("cjson", "toy"), default="cjson")
    ch.add_argument("--seeds", type=int, nargs="*", help="seeds (default: drawn after the build)")
    ch.add_argument("--n-seeds", type=int, default=5)
    ch.add_argument("--cases", type=int, default=1000, help="cases per seed")
    ch.add_argument("--expect", nargs="*", help="the C functions you contracted for: each must be claimed (QB7)")
    ch.add_argument("--cflags", nargs="*", default=[], help="your C's flags, the same for both sides")
    ch.add_argument("--corpus", help="a corpus directory of .json files (cJSON), e.g. corpora/jsontestsuite/test_parsing")
    ch.add_argument("--n-min", type=int, help="the minimum cases per claimed function (BV1.2's N)")
    ch.add_argument("--c-file-min", type=float, help="the floor for your C file's whole branch coverage, in percent (RD4-7)")
    ch.add_argument("--c-unreachable", help="BV1's list of your C's branch sides no input reaches (RD4-7): function, line:col, side, reason")
    ch.add_argument("--budget-min", type=float, help="the check's time budget in minutes; over it is a FAIL")
    ch.add_argument("--ood-max", type=float,
                    help="HF-H3: the most OUT_OF_DOMAIN cases a seed or the corpus may have, in percent. The library's "
                         "value (5 unless its pre-registration sets one) applies by default; a stricter value is used; "
                         "a looser one makes a run that would pass NOT GRADED (exit 3)")
    ch.add_argument("--require-floors", action="store_true",
                    help="HF-H4: a floor that is off (or a looser --ood-max) is NOT RUN before any build, never a PASS "
                         "(off by default: a run with a floor off is then NOT GRADED, exit 3)")
    ch.add_argument("--keep", help="keep the work dir here (else a temporary dir, removed)")
    ch.add_argument("--unreachable", help="BV1's list of core regions no input reaches (BV1.16): function, text, occurrence, reason")
    ch.add_argument("--observation", help="BV1-I1: BV1's observation table for the library (which calls drop an output)")
    ch.add_argument("--unobserved", help="BV1-I1: BV1's list of core regions only a partial call can reach (I1.4)")
    ch.add_argument("--export", help="BV1-I1 I1.6: a directory for the per-region counts, executed and observed")
    a = ap.parse_args(argv)
    if a.cmd == "box-probe":
        with tempfile.TemporaryDirectory() as d:
            ok = box.probe(d)
        print(f"box: {'starts' if ok else 'cannot start (bwrap missing or not allowed)'}")
        return 0 if ok else 1
    if a.cmd == "compare-records":
        k = json.loads(a.keys)
        o, _ = records.load(a.oracle, "oracle", *k["oracle"], forbidden_canaries=(k["port"][0],))
        p, _ = records.load(a.port, "port", *k["port"], forbidden_canaries=(k["oracle"][0],))
        why = records.case_sets(o, p)
        if why:
            print(f"{records.INCONCLUSIVE}: {why}")
            return 1
        worst = 0
        for i in sorted(o):
            v, d = records.compare_case(o[i], p.get(i, {"steps": {}}), "returned" if o[i]["done"] else "crashed",
                                        "returned" if p.get(i, {}).get("done") else "crashed")
            print(f"case {i}: {v}{(': ' + d) if d else ''}")
            worst = max(worst, v != records.SAME and v != records.OUT_OF_DOMAIN)
        return int(worst)
    if a.cmd == "coverage-c":
        import pathlib
        from . import canary, engine, gen_cjson
        w = pathlib.Path(a.work).resolve()
        (w / "private").mkdir(parents=True, exist_ok=True)
        c = pathlib.Path(a.c).resolve()
        script = w / "script.txt"
        script.write_text(gen_cjson.generate(a.seed, a.cases))
        wk = engine.build_coverage_worker(w / "build", "oracle", c, [c / "cJSON.c"], canary.new_canary(), "coverage", w / "private")
        prof = engine.run_coverage(wk, script, w / "run", w / "private")
        cov = engine.coverage_by_function(wk, prof, c / "cJSON.c", w / "run")
        tb = sum(v["branches"] for v in cov.values()); tc = sum(v["covered"] for v in cov.values())
        for name, v in sorted(cov.items(), key=lambda kv: (kv[1]["covered"] / kv[1]["branches"]) if kv[1]["branches"] else 2):
            if v["branches"]:
                print(f"{v['covered']:5d}/{v['branches']:<5d} {100 * v['covered'] / v['branches']:6.1f}%  {name}")
        print(f"TOTAL branches {tc}/{tb} ({100 * tc / max(tb, 1):.1f}%)")
        return 0
    if a.cmd == "check":
        from . import check
        return check.run(a.bundle, a.c, lib=a.lib, seeds=a.seeds, n_seeds=a.n_seeds, cases=a.cases, expect=a.expect,
                         cflags=a.cflags, corpus=a.corpus, work=a.keep, n_min=a.n_min, c_file_min=a.c_file_min, ood_max=a.ood_max, require_floors=a.require_floors, unreachable=a.unreachable,
                     c_unreachable=a.c_unreachable, budget_min=a.budget_min, observation=a.observation,
                         unobserved=a.unobserved, export=a.export)
    if a.cmd == "coverage-core":
        import pathlib
        import tempfile
        from . import canary, engine, gen_cjson
        from .ports import bundle
        def go(t):
            t = pathlib.Path(t)
            w, priv = t / "w", t / "private"
            w.mkdir(parents=True, exist_ok=True)
            priv.mkdir(exist_ok=True)
            c = pathlib.Path(a.c).resolve()
            fails = [f for f in bundle.prepare(pathlib.Path(a.bundle).resolve(), w) if f.startswith("FAIL")]
            if fails:
                print("\n".join(fails))
                return 1
            bundle.write_glue(w, bundle.layout(w, c, [], priv))
            lib = bundle.build(w, priv, coverage=True)
            lib2 = bundle.claimed_lib(lib, set(bundle.ALL), w / "lib_cov.a")
            weak = bundle.c_object(w, c, [], priv, set(bundle.ALL))
            wk = engine.build_coverage_worker(w / "cov", "port", c, [lib2, weak], canary.new_canary(), "coverage", priv,
                                              extra_flags=["-lpthread", "-ldl"])
            sc = w / "script.txt"
            sc.write_text(gen_cjson.generate(a.seed, a.cases))
            prof = engine.run_coverage(wk, sc, w / "run", priv)
            res = engine.coverage_regions(wk, prof, w / "rust" / "core" / "src", w / "run", alias=f"{bundle.FIXED}/rust/core/src")
            for u in res["uncovered"]:
                print(f"uncovered {u[0]}:{u[1]}:{u[2]}-{u[3]}:{u[4]}  {u[5]}")
            print(f"TOTAL core regions {res['covered']}/{res['regions']} ({100 * res['covered'] / max(res['regions'], 1):.1f}%)")
            return 0
        if a.keep:
            return go(a.keep)
        with tempfile.TemporaryDirectory(prefix="vmc-cov-") as t:
            return go(t)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
