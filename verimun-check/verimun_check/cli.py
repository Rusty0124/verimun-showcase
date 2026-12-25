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
    sub.add_parser("preflight", help="is every tool the cJSON check needs here? Prints the fix for each one missing "
                                     "(exit 4 when one is missing)")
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
    sd = sub.add_parser("stb-dev", help="stb_image zlib + PNG, DRAFT: your C against the pinned port core behind the hybrid shim (dev; not a check)")
    sd.add_argument("--c", required=True, help="the directory holding stb_image.h (your C)")
    sd.add_argument("--core", required=True, help="the pinned port core, unpacked (core/Cargo.toml and core/src/lib.rs only)")
    sd.add_argument("--core-sums", required=True, help="the core's core_SHA256SUMS (required)")
    sdg = sd.add_mutually_exclusive_group(required=True)
    sdg.add_argument("--seeds", type=int, nargs="+")
    sdg.add_argument("--draw-seeds", type=int, help="draw this many seeds with secrets after the builds (the run of record)")
    sd.add_argument("--cases", type=int, default=1000)
    sd.add_argument("--corpus-root", help="the stb source tree, for the pinned corpus (tests/pngsuite, tests/pbm)")
    sd.add_argument("--keep", help="keep the work dir here (else a temporary dir, removed)")
    sd.add_argument("--unreachable", help="S-C: stb's unreachable list for the core's regions (function, text, occurrence, reason)")
    sd.add_argument("--c-sums", help="the pinned sums of every file under --c; a mismatch is FAIL [stb-c] before any build")
    sd.add_argument("--lock-sha256", help="the shim crate's Cargo.lock's pinned sha256; a mismatch is FAIL [stb-port]")
    sd.add_argument("--n-min", type=float, help="HF-H4: N graded cases per claimed function, over every graded pass; under it is FAIL [N]")
    sd.add_argument("--budget-min", type=float, help="HF-H4: the check's time budget in minutes; over it is FAIL [budget]")
    sd.add_argument("--ood-max", type=float, help="HF-H3: the OUT_OF_DOMAIN limit in percent; looser than stb's 5%% makes a would-be PASS NOT GRADED")
    sd.add_argument("--require-floors", action="store_true", help="HF-H4: a floor off is NOT RUN, before any build (else NOT GRADED, exit 3)")
    ss = sub.add_parser("stb-static", help="stb_image zlib + PNG, STB.5: the core's and the shim's safety rules and clippy")
    for f in ("--core", "--core-sums", "--keep"):
        ss.add_argument(f, required=True)
    si = sub.add_parser("stb-interop", help="stb_image zlib + PNG, STB.6: interop/stb/interop.c built against the C and against the port, outputs compared byte for byte over the corpus")
    for f in ("--c", "--corpus-root", "--core", "--core-sums", "--keep"):
        si.add_argument(f, required=True)
    sf = sub.add_parser("stb-fuzz", help="stb_image zlib + PNG, S-E (STB.7): build, fuzz each target for a fixed time, then judge every flagged and artifact input")
    for f in ("--c", "--corpus-root", "--core", "--core-sums", "--keep"):
        sf.add_argument(f, required=True)
    sf.add_argument("--seconds", type=int, required=True, help="time per target")
    sf.add_argument("--max-len", type=int, required=True)
    sm = sub.add_parser("stb-mutant", help="stb S-D: one core tree behind the shim, compare-only, its own verdict "
                        "(no RESULT line; exit 10 survived, 11 caught-mismatch, 12 caught-other, 13 unviable, 14 error, "
                        "15 not-graded)")
    for f in ("--core", "--c", "--corpus-sample", "--keep"):
        sm.add_argument(f, required=True)
    sm.add_argument("--seed", type=int, required=True)
    sm.add_argument("--cases", type=int, required=True)
    sl = sub.add_parser("stb-ld", help="stb S-D: the mutation sample of the port's core (recorded, not graded)")
    for f in ("--core", "--core-sums", "--c", "--corpus-root", "--keep"):
        sl.add_argument(f, required=True)
    sl.add_argument("--k", type=int, required=True, help="the sample size K")
    sl.add_argument("--cases", type=int, required=True, help="generated cases per mutant (one fixed seed)")
    sl.add_argument("--budget-min", type=float, required=True)
    sl.add_argument("--seed", type=int, help="the sample seed (default: drawn fresh)")
    sl.add_argument("--corpus-seed", type=int, help="the corpus-sample seed (default: drawn fresh)")
    sl.add_argument("--rerun", action="store_true",
                    help="a rerun from the client bundle, not of record (tools/stb/stb_rerun.py): cargo-mutants is "
                         "checked by its version, and its sha256 is stated, not enforced")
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
    if a.cmd == "stb-dev":
        from . import check_stb
        return check_stb.dev_run(a.c, a.seeds, a.core, a.core_sums, cases=a.cases, corpus_root=a.corpus_root,
                                 work=a.keep, unreachable=a.unreachable, c_sums=a.c_sums, lock_sha256=a.lock_sha256,
                                 n_min=a.n_min, budget_min=a.budget_min, ood_max=a.ood_max,
                                 require_floors=a.require_floors, draw_seeds=a.draw_seeds)
    if a.cmd == "stb-fuzz":
        from . import stb_fuzz
        return stb_fuzz.run_all(a.c, a.corpus_root, a.core, a.core_sums, a.keep, a.seconds, a.max_len)
    if a.cmd == "stb-static":
        from . import stb_static
        return stb_static.run(a.core, a.core_sums, a.keep)
    if a.cmd == "stb-interop":
        from . import stb_interop
        return stb_interop.run(a.c, a.corpus_root, a.core, a.core_sums, a.keep)
    if a.cmd == "stb-mutant":
        from . import stb_mutant
        cls = stb_mutant.compare_only(a.core, a.c, a.seed, a.cases, open(a.corpus_sample).read(), a.keep)
        return stb_mutant.CLASSES[cls]
    if a.cmd == "stb-ld":
        from . import dev_common, stb_mutant
        dev_common.RERUN = a.rerun
        try:
            stb_mutant.run_sample(a.core, a.core_sums, a.c, a.corpus_root, a.k, a.cases, a.budget_min, a.keep,
                                  seed=a.seed, corpus_seed=a.corpus_seed)
        except (stb_mutant.LdError, OSError, ValueError) as e:
            print(f"stb-ld stopped: {e}")
            return 1
        return 0
    if a.cmd == "preflight":
        from . import preflight
        return preflight.run()
    if a.cmd == "check":
        from . import check, preflight
        if preflight.run(quiet=True) != 0:      # A1: a missing tool is an environment problem, not a result
            return preflight.ENV_EXIT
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
            from . import toolchain
            wk = engine.build_coverage_worker(w / "cov", "port", c, [lib2, weak], canary.new_canary(), "coverage", priv,
                                              extra_flags=["-lpthread", "-ldl"],
                                              rust_runtime=toolchain.rust_runtime_for_port())
            sc = w / "script.txt"
            sc.write_text(gen_cjson.generate(a.seed, a.cases))
            prof = engine.run_coverage(wk, sc, w / "run", priv, llvm="rust")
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
