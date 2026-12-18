"""Pre-audit A07: a case the rule could not grade (records.compare_case's INCONCLUSIVE) is a named FAIL, in the seed
loop and in the corpus, never part of a PASS. Pure Python on hand-made records (no build, no bwrap, no scratch dir),
through the real engine.compare, check.ungraded_cases, check.corpus_grade and check._result:
  - the two workers ran different calls in one case: FAIL INCONCLUSIVE, RESULT: FAIL (seed and corpus);
  - the port has a step the C does not: FAIL INCONCLUSIVE, RESULT: FAIL;
  - the control: identical records give no FAIL and RESULT: PASS;
  - `check`'s run grades every seed with ungraded_cases.
"""
import inspect
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import check, engine, records  # noqa: E402

NAMES = ["y_a.json", "n_b.json", "i_c.json"]


def case(value, call="cJSON_Parse", extra=False):
    steps = {1: (call, {"ret": value}), 2: ("<end>", {})}
    if extra:
        steps[3] = ("cJSON_GetArraySize", {"ret": 0})
    return {"outcome": "returned", "steps": steps}


def recs(*cases):
    return dict(enumerate(cases))


def result(fails, first=None):
    out = []
    rc = check._result(list(fails), ["cJSON_Parse"], [], "your-c/cJSON.c", "0" * 64, 3, [1], "sha256 x",
                       "coverage x", out.append, "cjson", None, first_div=first,
                       exercised=1)      # HF-H3: the one claimed function has graded cases here
    return rc, [l for l in out if l.startswith("RESULT:")][0]


class UngradedCases(unittest.TestCase):
    def setUp(self):
        self.o = recs(case(1), case(2), case(3))

    def test_control_identical_passes(self):
        res = engine.compare(self.o, recs(case(1), case(2), case(3)), 3)
        self.assertEqual(check.ungraded_cases(res, "seed 7"), [])
        fails, first = check.corpus_grade(res, NAMES)
        self.assertEqual((fails, first), ([], None))
        self.assertEqual(result(fails)[0], 0)

    def test_seed_different_calls_fails(self):
        res = engine.compare(self.o, recs(case(1), case(2, call="cJSON_ParseWithOpts"), case(3)), 3)
        self.assertIsNone(res["inconclusive"])
        self.assertEqual(res["verdicts"][1][0], records.INCONCLUSIVE)
        fails = check.ungraded_cases(res, "seed 7")
        self.assertEqual(len(fails), 1)
        self.assertTrue(fails[0].startswith("FAIL INCONCLUSIVE (seed 7): 1 case(s) the rule could not grade; first case 1:"),
                        fails)
        self.assertIn("different calls", fails[0])
        rc, line = result(fails)
        self.assertEqual(rc, 1)
        self.assertTrue(line.startswith("RESULT: FAIL"), line)

    def test_corpus_extra_step_fails(self):
        res = engine.compare(self.o, recs(case(1), case(2), case(3, extra=True)), 3)
        fails, first = check.corpus_grade(res, NAMES)
        self.assertIsNone(first)
        self.assertEqual(len(fails), 1)
        self.assertTrue(fails[0].startswith("FAIL INCONCLUSIVE (corpus): 1 case(s) the rule could not grade; first file i_c.json:"),
                        fails)
        self.assertIn("steps the C does not", fails[0])
        rc, line = result(fails, first)
        self.assertEqual(rc, 1)
        self.assertTrue(line.startswith("RESULT: FAIL"), line)

    def test_run_grades_every_seed(self):
        src = inspect.getsource(check._run)
        self.assertIn('fails += ungraded_cases(res, f"seed {s}")', src)


if __name__ == "__main__":
    unittest.main()
