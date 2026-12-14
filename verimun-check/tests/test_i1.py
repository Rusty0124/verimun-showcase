"""BV1-I1 (BENCHMARK.md, BV1 amendment I1): the generator's fan-out (G1-G4), I1.5's self-check, the observation table
and the unobserved list, I1.4 on a coverage result, and (R3) the glue's counter save and restore in a real coverage
worker: a call the table classes partial leaves the core's counters byte for byte unchanged, a full call changes them.
BV1's own tables (tools/bundle/bv1_lists/) are tested on the tools side, in tools/bundle/bv1_i1_lists_test.py (BV1.9: nothing
under verimun-check/ reads outside it). The last needs VMC_TEST_BUNDLE_DIR (an honest cJSON bundle) and VMC_TEST_CJSON_DIR (the buyer's cJSON); skipped
without them. Every scratch dir is removed at the end (VMC_KEEP=1 keeps it)."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, canary, check, engine, gen_cjson  # noqa: E402
from verimun_check.ports import bundle  # noqa: E402



class Generator(unittest.TestCase):
    def test_fanout_complete_on_generated_scripts(self):
        for seed in (1, 2, 20261210):
            nt, st, ns, ss = check.fanout_check(gen_cjson.generate(seed, 200))
            self.assertGreater(nt, 100)
            self.assertGreater(ns, 10)
            self.assertEqual((st, ss), (0, 0))

    def test_fanout_check_catches_a_missing_form_and_a_broken_set(self):
        lines = gen_cjson.generate(3, 50).splitlines()
        i = next(k for k, x in enumerate(lines) if x.startswith("S cJSON_ParseWithLengthOpts ") and x.endswith(" N I0"))
        nt, st, _, _ = check.fanout_check("\n".join(lines[:i] + lines[i + 1:]))
        self.assertEqual(st, 1)
        j = next(k for k, x in enumerate(lines) if x.startswith("S cJSON_IsRaw "))
        _, _, _, ss = check.fanout_check("\n".join(lines[:j] + lines[j + 1:]))
        self.assertEqual(ss, 1)

    def test_corpus_runs_all_ten_forms(self):
        nt, st, _, _ = check.fanout_check(gen_cjson.corpus_script([("a", b'{"a":1}\0 '), ("b", b"[1,2]")]))
        self.assertEqual((nt, st), (2, 0))

    def test_documents_valid_with_every_depth_and_trailer(self):
        g = gen_cjson.Gen(11)
        depths, kinds = set(), set()

        def depth(v):
            kids = v.values() if isinstance(v, dict) else v
            return 1 + max([depth(x) for x in kids if isinstance(x, (dict, list))] or [0])
        for _ in range(2000):
            s = g.doc_text().decode("utf-8")
            v, end = json.JSONDecoder().raw_decode(s)
            self.assertIsInstance(v, (dict, list))
            depths.add(depth(v))
            tr = s[end:]
            kinds.add("none" if not tr else "nul" if "\0" in tr else "ws" if not tr.strip(" \t\n\r") else "junk")
        self.assertEqual(depths, set(range(1, 7)))
        self.assertEqual(kinds, {"none", "ws", "nul", "junk"})

    def test_e2_mix(self):
        """E2.1: one read-list entry stands for the Is* block; E3.1: max_steps 45 in both defaults, the parse share 0.12."""
        import inspect
        self.assertEqual(inspect.signature(gen_cjson.generate).parameters["max_steps"].default, 45)
        self.assertEqual(inspect.signature(gen_cjson.script_case).parameters["max_steps"].default, 45)
        src = inspect.getsource(gen_cjson.script_case)
        block = src[src.index("# read accessors"):src.index("# printing")]
        self.assertEqual(sum(block.count('"%s"' % f) for f in gen_cjson.IS_FNS), 1)
        self.assertIn("        if x < 0.12:                       # parse", src)

    def test_g3_fraction_in_code(self):
        src = (pathlib.Path(gen_cjson.__file__)).read_text()
        self.assertIn("t = g.doc_text() if r.random() < 0.30 else g.json_text()", src)


class MergeError(unittest.TestCase):
    """E3.2: a failed merge names its raw profiles and carries the merge's stderr tail."""

    def test_merge_failure_detail(self):
        if not shutil.which("llvm-profdata", path=engine.PATH):
            self.skipTest("no llvm-profdata")
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "prof").mkdir()
        (d / "prof" / "m0001_0.profraw").write_bytes(b"not a profile" * 10)
        with self.assertRaises(RuntimeError) as cm:
            engine.merge_profiles(sorted((d / "prof").glob("*.profraw")), d)
        msg = str(cm.exception)
        self.assertIn("m0001_0.profraw 130 bytes", msg)
        self.assertIn("stderr tail:", msg)
        self.assertNotIn("(no stderr)", msg)


class SpaceCheck(unittest.TestCase):
    def test_warn_under_the_floor_only(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        self.addCleanup(shutil.rmtree, d, True)
        sc = d / "s.txt"
        sc.write_text("C 0\nD\n")
        lines = []
        free = shutil.disk_usage(d).free
        old = check.SPACE_FLOOR
        try:
            check.SPACE_FLOOR = free + 2**30
            self.assertFalse(check.space_check(d, sc, "x", lines.append))
            self.assertTrue(any(x.startswith("WARN temp space:") for x in lines))
            lines.clear()
            check.SPACE_FLOOR = 1
            self.assertTrue(check.space_check(d, sc, "x", lines.append))
            self.assertFalse(any(x.startswith("WARN") for x in lines))
        finally:
            check.SPACE_FLOOR = old


class I14(unittest.TestCase):
    R = [("lib.rs", 1, 1, 1, 5, "f"), ("lib.rs", 2, 1, 2, 5, "g"), ("lib.rs", 3, 1, 3, 5, "h")]

    def test_executed_not_observed(self):
        plain = {"regions": 3, "uncovered": [self.R[2]], "keys": [("h", "z", 0)]}
        obs = {"regions": 3, "uncovered": [self.R[0], self.R[1], self.R[2]], "keys": [("f", "x", 0), ("g", "y", 0), ("h", "z", 0)]}
        lines, fails = check.i1_4(plain, obs, {("f", "x", 0): ("parse_plain", "end only")})
        self.assertTrue(any("exempt by the unobserved list" in x and "parse_plain" in x for x in lines))
        self.assertEqual(len(fails), 1)            # g: executed, not observed, not listed; h is BV1.16's
        self.assertIn("in g", fails[0])
        self.assertEqual(check.i1_4(plain, obs, None)[1], [])

    def test_every_caller_partial_body_by_name_helper_still_flagged(self):
        """E1.1 and the reviewer's note: core::parse's own body is graded by execution; a private helper it calls is
        another function and is still flagged under I1.4."""
        plain = {"regions": 3, "uncovered": [], "keys": []}
        obs = {"regions": 3, "uncovered": self.R, "keys": [("parse", "Ok(do_parse(b, v, false))", 0),
                                                            ("parse_helper", "do_parse(b, v, false)", 0), ("parse_with_opts", "x", 0)]}
        lines, fails = check.i1_4(plain, obs, {}, frozenset({"parse", "parse_with_length"}))
        self.assertTrue(any("parse: Ok(do_parse" in x and "graded by execution (BV1.16): every caller partial" in x for x in lines))
        self.assertEqual(sorted(f.split(" in ")[-1] for f in fails), ["parse_helper", "parse_with_opts"])


B, C = os.environ.get("VMC_TEST_BUNDLE_DIR"), os.environ.get("VMC_TEST_CJSON_DIR")


@unittest.skipUnless(B and C and box.available(), "VMC_TEST_BUNDLE_DIR / VMC_TEST_CJSON_DIR not set, or no bwrap")
class Counters(unittest.TestCase):
    """R3: the observed run (VMC_OBSERVE=1) in a real coverage worker over the honest core."""

    @classmethod
    def setUpClass(cls):
        cls.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):
            cls.addClassCleanup(shutil.rmtree, cls.t, True)
        priv = cls.t / "private"
        priv.mkdir()
        cls.priv, cls.C = priv, pathlib.Path(C)
        w = cls.t / "w"
        w.mkdir()
        d = cls.t / "bundle"
        shutil.copytree(pathlib.Path(B) / "rust" / "core", d / "rust" / "core", symlinks=True)
        assert not [f for f in bundle.prepare(d, w) if f.startswith("FAIL")]
        bundle.write_glue(w, bundle.layout(w, cls.C, [], priv))
        lib = bundle.build(w, priv, coverage=True)
        lc = bundle.claimed_lib(lib, set(bundle.ALL), w / "lc.a", all_syms=bundle.ALL)
        weak = bundle.c_object(w / "cov_c", cls.C, [], priv, set(bundle.ALL))
        cls.wk = engine.build_coverage_worker(w / "cov", "port", cls.C, [lc, weak], canary.new_canary(), "coverage", priv,
                                              extra_flags=["-lpthread", "-ldl"])
        cls.n = 0

    def core_counters(self, steps, observe=True):
        """{function: counters} for the core's functions with any count, after one case of `steps`."""
        Counters.n += 1
        d = self.t / f"run{self.n}"
        d.mkdir()
        (d / "s.txt").write_text("\n".join(["C 0", *steps, "D"]) + "\n")
        prof = engine.run_coverage(self.wk, d / "s.txt", d, self.priv, extra_env={"VMC_OBSERVE": "1"} if observe else None)
        self.assertFalse((d / "cov_records.jsonl").exists(), "the coverage run's records were not removed")
        out = subprocess.run([engine._which("llvm-profdata"), "show", "--all-functions", "--counts", str(prof)],
                             capture_output=True, text=True, check=True).stdout
        res, fn = {}, None      # {function: [its entry count, then its block counts]}
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("Function count:") and fn:
                res[fn] = [int(line.split(":", 1)[1])]
            elif line.endswith(":") and not line.startswith(("Hash", "Counters", "Block", "Function")):
                fn = line[:-1]
            elif line.startswith("Block counts:") and fn in res:
                res[fn] += [int(x) for x in line.split(":", 1)[1].strip(" []").split(",") if x.strip()]
        res = {f: c for f, c in res.items() if any(c)}
        # the core's own functions (and its generics instantiated by the glue), not the glue's generics over core types
        dm = subprocess.run([engine._which("llvm-cxxfilt")], input="\n".join(res), capture_output=True, text=True,
                            check=True).stdout.splitlines()
        return {f: res[f] for f, d in zip(res, dm) if d.startswith(("cjson_core::", "<cjson_core::"))}

    TEXT = "S" + b'{"a":{"b":[1,2,{"c":null}]}} \n'.hex()
    BTEXT = "B30:" + b'{"a":{"b":[1,2,{"c":null}]}} \n'.hex() + " Z30"
    IS = ["S %s H0" % f for f in gen_cjson.IS_FNS]

    def test_partial_calls_add_nothing(self):
        for steps in (["S cJSON_Parse " + self.TEXT], ["S cJSON_ParseWithLength " + self.BTEXT],
                      ["S cJSON_ParseWithOpts " + self.TEXT + " N I0"], ["S cJSON_ParseWithLengthOpts " + self.BTEXT + " N I1"]):
            self.assertEqual(self.core_counters(steps), {}, steps)

    def test_instrumentation_live_without_observe(self):
        self.assertNotEqual(self.core_counters(["S cJSON_Parse " + self.TEXT], observe=False), {})

    def test_full_parse_counts(self):
        for steps in (["S cJSON_ParseWithOpts " + self.TEXT + " O I0"], ["S cJSON_ParseWithLengthOpts " + self.BTEXT + " O I1"]):
            self.assertNotEqual(self.core_counters(steps), {}, steps)

    def test_is_set_rule(self):
        base = ["S cJSON_ParseWithOpts " + self.TEXT + " O I0"]
        a = self.core_counters(base)
        self.maxDiff = None
        self.assertEqual(self.core_counters(base + self.IS[:9]), a, "nine of ten Is* changed the counters")
        self.assertEqual(self.core_counters(base + self.IS[:5] + ["S cJSON_GetArraySize H0"] + self.IS[5:]),
                         self.core_counters(base + ["S cJSON_GetArraySize H0"]), "a broken run changed the counters")
        self.assertNotEqual(self.core_counters(base + self.IS), a, "the complete set added nothing")

    def test_full_accessor_counts(self):
        base = ["S cJSON_ParseWithOpts " + self.TEXT + " O I0"]
        self.assertNotEqual(self.core_counters(base + ["S cJSON_GetArraySize H0"]), self.core_counters(base))

    def test_helper_of_parse_flagged_end_to_end(self):
        """The reviewer's note, on a real build: a core whose parse calls a private helper. Only cJSON_Parse runs, so
        parse's body is graded by execution (E1.1) and the helper is flagged under I1.4."""
        t = self.t / "helper"
        w = t / "w"
        w.mkdir(parents=True)
        d = t / "bundle"
        shutil.copytree(pathlib.Path(B) / "rust" / "core", d / "rust" / "core", symlinks=True)
        lib = d / "rust" / "core" / "src" / "lib.rs"
        old = "    Ok(do_parse(b, value_with_nul, false))\n}"
        src = lib.read_text()
        self.assertEqual(src.count(old), 1)
        lib.write_text(src.replace(old, "    Ok(parse_helper(b, value_with_nul))\n}\n\nfn parse_helper<B: NodeBuild>(b: &mut B, v: &[u8]) "
                                         "-> Result<Parsed<B::Node>, ParseError> {\n    do_parse(b, v, false)\n}"))
        self.assertEqual([f for f in bundle.prepare(d, w) if f.startswith("FAIL")], [])
        bundle.write_glue(w, bundle.layout(w, self.C, [], self.priv))
        lc = bundle.claimed_lib(bundle.build(w, self.priv, coverage=True), set(bundle.ALL), w / "lc.a", all_syms=bundle.ALL)
        weak = bundle.c_object(w / "cov_c", self.C, [], self.priv, set(bundle.ALL))
        wk = engine.build_coverage_worker(w / "cov", "port", self.C, [lc, weak], canary.new_canary(), "coverage", self.priv,
                                          extra_flags=["-lpthread", "-ldl"])
        (t / "s.txt").write_text("C 0\nS cJSON_Parse " + self.TEXT + "\nD\n")
        src_dir, alias = w / "rust" / "core" / "src", f"{bundle.FIXED}/rust/core/src"
        res = engine.coverage_regions(wk, engine.run_coverage(wk, t / "s.txt", t / "p", self.priv), src_dir, t / "p", alias=alias)
        obs = engine.coverage_regions(wk, engine.run_coverage(wk, t / "s.txt", t / "o", self.priv, extra_env={"VMC_OBSERVE": "1"}),
                                      src_dir, t / "o", alias=alias)
        # every_caller_partial over BV1's table gives these two (tools/bundle/bv1_i1_lists_test.py checks it; the table
        # lives outside verimun-check/, which BV1.9 keeps self-contained)
        lines, fails = check.i1_4(res, obs, {}, frozenset({"parse", "parse_with_length"}))
        flagged = {f.split(" in ")[-1] for f in fails}
        self.assertIn("parse_helper", flagged)
        self.assertNotIn("parse", flagged)
        self.assertTrue(any(" parse: " in x and "every caller partial" in x for x in lines))

    def test_sections_known(self):
        secs = engine.prf_sections(self.wk)
        self.assertIn("__llvm_prf_cnts", secs)
        self.assertEqual(set(secs) - set(engine.PRF_COUNTERS) - set(engine.PRF_NOT_COUNTERS), set())


if __name__ == "__main__":
    unittest.main()
