"""BV1 amendment HF, HF-H4 (DECISIONS #229) and its clarification note Q1-Q5: a run with any floor off is not a plain
PASS.
  - floors_off: each library's floors (cJSON six, the toy four: Q1; plus --budget-min for both: Q6, #234); not given or a number at or below 0 is off (Q2); an
    empty list file is on;
  - on the toy (VMC_TEST_TOY_C, VMC_TEST_TOY_CORE, bwrap): every toy floor given (empty lists for the two list floors)
    is the plain PASS, exit 0, and no NOTE [HF-H4]; one floor missing is `RESULT: NOT GRADED — it would have passed,
    but these floors were off: --c-file-min (not given)`, exit 3, never a line starting `RESULT: PASS`, with its NOTE
    line (Q4); seed 2759765900995628099 with empty lists names its missed region and C side (the must-fail
    behind COVERING_SEED); --n-min 0 is off (Q2); --require-floors with a floor off, or with a looser --ood-max, is NOT RUN before
    any build (Q3), and with every floor still passes;
  - with VMC_TEST_HF_SHOWCASE (a showcase checkout): mutants/run.py's classify() does not count NOT GRADED as survived;
    and, heavy (about 30 min, run alone), check-sample's full command without --corpus is NOT GRADED naming --corpus,
    exit 3. The plain check-sample PASS (exit 0) is the HF control run, separate.
Temp dirs are removed after each test.
The toy's would-pass controls (a PASS, or a NOT GRADED that needs "would have passed") run at COVERING_SEED, 178299781933759832,
which covers every toy region and C side at 300 cases; a fresh seed can miss one (see COVERING_SEED's comment).
"""
import importlib.util
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, check  # noqa: E402

TC, TCORE = os.environ.get("VMC_TEST_TOY_C"), os.environ.get("VMC_TEST_TOY_CORE")
# The toy's would-pass controls (a PASS, or NOT GRADED, which needs "would have passed") run at one fixed seed that
# covers every toy region and C branch side at 300 cases. A fresh seed can miss one (seed 2759765900995628099 misses
# toy_utf8_valid's lib.rs:69:13 and toy.c 25:9 True), and with the controls' empty lists that is a correct FAIL, so a
# fresh seed made these controls fail now and then (the H4 flake, closed in DEVLOG 2026-12-17). The reviewer's ruling.
COVERING_SEED = 178299781933759832
SC = os.environ.get("VMC_TEST_HF_SHOWCASE")
ON = box.available() and box.prlimit_path() is not None
ALL_CJSON = dict(n_min=600, unreachable="u.tsv", c_file_min=85, c_unreachable="c.tsv", unobserved="o.tsv",
                 corpus="corpus", budget_min=120)


class FloorsOff(unittest.TestCase):
    def test_cjson_all_six(self):
        self.assertEqual(check.floors_off(check.LIBS["cjson"], ALL_CJSON), [])
        self.assertEqual(check.floors_off(check.LIBS["cjson"], {}),
                         ["--n-min (not given)", "--unreachable (not given)", "--c-file-min (not given)",
                          "--c-unreachable (not given)", "--unobserved (not given)", "--corpus (not given)",
                          "--budget-min (not given)"])

    def test_the_toy_four(self):
        self.assertEqual(check.floors_off(check.LIBS["toy"], {}),
                         ["--n-min (not given)", "--unreachable (not given)", "--c-file-min (not given)",
                          "--c-unreachable (not given)", "--budget-min (not given)"])
        self.assertEqual(check.floors_off(check.LIBS["toy"], dict(ALL_CJSON, corpus=None, unobserved=None)), [])

    def test_zero_is_off(self):
        self.assertEqual(check.floors_off(check.LIBS["cjson"], dict(ALL_CJSON, n_min=0, c_file_min=-1.5, budget_min=0)),
                         ["--n-min (given as 0)", "--c-file-min (given as -1.5)", "--budget-min (given as 0)"])

    def test_a_given_list_is_on(self):
        self.assertEqual(check.floors_off(check.LIBS["toy"], dict(n_min=1, c_file_min=1, unreachable="", c_unreachable="x",
                                                                  budget_min=1)),
                         [])


@unittest.skipUnless(TC and TCORE and box.available(), "VMC_TEST_TOY_C / VMC_TEST_TOY_CORE not set, or no bwrap")
class ToyFloors(unittest.TestCase):
    def tmp(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfh4-"))
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def floors(self):
        d = self.tmp()
        (d / "u.tsv").write_text("# the toy: no core region exempt\n")
        (d / "c.tsv").write_text("# the toy: no C branch side exempt\n")
        return dict(n_min=1, c_file_min=1, unreachable=str(d / "u.tsv"), c_unreachable=str(d / "c.tsv"), budget_min=60,
                    seeds=[COVERING_SEED])      # the fixed seed: see COVERING_SEED

    def go(self, **kw):
        d = self.tmp()
        shutil.copytree(pathlib.Path(TCORE) / "src", d / "rust" / "core" / "src")
        out = []
        rc = check.run(d, TC, lib="toy", n_seeds=1, cases=300, log=out.append, **kw)
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1, out[-6:])
        return rc, out, res[0]

    def test_every_floor_given_is_the_plain_pass(self):
        rc, out, res = self.go(**self.floors())
        self.assertEqual(rc, 0, [l for l in out if l.startswith(("FAIL", "NOTE [HF-H4]", "RESULT"))][:6])
        self.assertTrue(res.startswith("RESULT: PASS — "), res[:200])
        self.assertFalse([l for l in out if l.startswith("NOTE [HF-H4]")])

    def test_one_floor_missing_is_not_graded(self):
        f = self.floors()
        del f["c_file_min"]
        rc, out, res = self.go(**f)
        self.assertEqual(rc, 3, res[:300])
        self.assertTrue(res.startswith("RESULT: NOT GRADED — it would have passed, but these floors were off: "
                                       "--c-file-min (not given); "), res[:300])
        self.assertEqual([l for l in out if l.startswith("NOTE [HF-H4]")], ["NOTE [HF-H4] floor off: --c-file-min (not given)"])
        self.assertFalse([l for l in out if l.startswith("RESULT: PASS")])

    def test_no_budget_is_not_graded(self):      # HF-H4 Q6 (#234)
        f = self.floors()
        del f["budget_min"]
        rc, out, res = self.go(**f)
        self.assertEqual(rc, 3, res[:300])
        self.assertTrue(res.startswith("RESULT: NOT GRADED — it would have passed, but these floors were off: "
                                       "--budget-min (not given); "), res[:300])
        self.assertIn("NOTE [HF-H4] floor off: --budget-min (not given)", out)
        self.assertFalse([l for l in out if l.startswith("RESULT: PASS")])

    def test_a_seed_that_misses_a_region_fails_named(self):      # the must-fail control behind COVERING_SEED
        rc, out, res = self.go(**dict(self.floors(), seeds=[2759765900995628099]))
        self.assertEqual(rc, 1, res[:300])
        fails = [l for l in out if l.startswith("FAIL")]
        self.assertIn("FAIL [BV1.16] a core region no case reached and BV1's list does not name: lib.rs:69:13 in "
                      "toy_utf8_valid", fails)
        self.assertTrue([l for l in fails if l.startswith("FAIL [RD4-7] your C's toy_utf8_valid: branch 25:9 True not "
                                                           "covered")], fails)

    def test_n_min_0_is_off(self):
        rc, out, res = self.go(**dict(self.floors(), n_min=0))
        self.assertEqual(rc, 3, res[:300])
        self.assertIn("these floors were off: --n-min (given as 0); ", res)

    def test_require_floors_with_a_floor_off_is_not_run_before_any_build(self):
        f = self.floors()
        del f["unreachable"]
        rc, out, res = self.go(require_floors=True, **f)
        self.assertEqual(rc, 1)
        self.assertEqual([l for l in out if l.startswith("NOT RUN")],
                         ["NOT RUN [HF-H4] floors off under --require-floors: --unreachable (not given)"])
        self.assertFalse([l for l in out if l.startswith(("tested build:", "probe:"))], "nothing was built")
        self.assertTrue(res.startswith("RESULT: FAIL"), res[:200])

    def test_require_floors_with_a_looser_ood_max_is_not_run(self):
        rc, out, res = self.go(require_floors=True, ood_max=50.0, **self.floors())
        self.assertEqual(rc, 1)
        nr = [l for l in out if l.startswith("NOT RUN")]
        self.assertEqual(len(nr), 1, nr)
        self.assertTrue(nr[0].startswith("NOT RUN [HF-H4] floors off under --require-floors: --ood-max 50% (looser"), nr)

    def test_require_floors_with_every_floor_passes(self):
        rc, out, res = self.go(require_floors=True, **self.floors())
        self.assertEqual(rc, 0, [l for l in out if l.startswith(("FAIL", "NOT RUN", "seed ", "RESULT"))][:8])
        self.assertTrue(res.startswith("RESULT: PASS — "))


@unittest.skipUnless(SC, "VMC_TEST_HF_SHOWCASE (a showcase checkout) needed")
class ShowcaseClassify(unittest.TestCase):
    def test_not_graded_is_not_survived(self):
        spec = importlib.util.spec_from_file_location("vmc_mutants_run", pathlib.Path(SC) / "mutants" / "run.py")
        mrun = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mrun)
        out = "x\nRESULT: NOT GRADED — it would have passed, but these floors were off: --corpus (not given); y\n"
        self.assertNotEqual(mrun.classify(out)[0], "survived")
        self.assertEqual(mrun.classify(out)[0], "not-graded")      # DECISIONS #258: its own class, not "error"
        self.assertEqual(mrun.classify("RESULT: PASS — y\n")[0], "survived")      # the control


EXPECT = ("cJSON_GetArrayItem cJSON_GetArraySize cJSON_GetErrorPtr cJSON_GetNumberValue cJSON_GetObjectItem "
          "cJSON_GetObjectItemCaseSensitive cJSON_GetStringValue cJSON_HasObjectItem cJSON_IsArray cJSON_IsBool "
          "cJSON_IsFalse cJSON_IsInvalid cJSON_IsNull cJSON_IsNumber cJSON_IsObject cJSON_IsRaw cJSON_IsString "
          "cJSON_IsTrue cJSON_Parse cJSON_ParseWithLength cJSON_ParseWithLengthOpts cJSON_ParseWithOpts "
          "cJSON_Version").split()


@unittest.skipUnless(SC and ON, "VMC_TEST_HF_SHOWCASE (a showcase checkout), bwrap and prlimit needed")
class SampleWithoutCorpus(unittest.TestCase):
    def test_check_sample_without_corpus_is_not_graded(self):
        # check-sample.sh's full command (n-seeds 5, cases 3000, every floor) with --corpus left out
        sc = pathlib.Path(SC)
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfh4-"))
        self.addCleanup(shutil.rmtree, d, True)
        out = []
        rc = check.run(sc / "sample" / "cjson-core", sc / "sample" / "your-c", n_seeds=5, cases=3000, n_min=600,
                       unreachable=sc / "lists" / "cjson_core_unreachable.tsv",
                       c_unreachable=sc / "lists" / "cjson_c_unreachable.tsv", c_file_min=85,
                       observation=sc / "lists" / "cjson_observation.tsv",
                       unobserved=sc / "lists" / "cjson_core_unobserved.tsv", budget_min=120, expect=EXPECT,
                       work=d / "w", log=out.append)
        res = [l for l in out if l.startswith("RESULT:")]
        print("\n" + (res[0][:200] if res else "no RESULT"))
        self.assertEqual(len(res), 1, out[-6:])
        self.assertEqual(rc, 3, res[0][:300])
        self.assertTrue(res[0].startswith("RESULT: NOT GRADED — it would have passed, but these floors were off: "
                                          "--corpus (not given); "), res[0][:300])
        self.assertIn("NOTE [HF-H4] floor off: --corpus (not given)", out)


if __name__ == "__main__":
    unittest.main()
