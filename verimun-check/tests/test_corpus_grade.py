"""Pre-audit A01: the corpus block of `check` grades an INCONCLUSIVE comparison as a named FAIL, as the seed loop does.
Pure Python on hand-made records (no build, no bwrap, no scratch dir), through the real engine.compare,
check.corpus_grade and check._result:
  - the port's records miss a corpus case: FAIL INCONCLUSIVE (corpus), RESULT: FAIL;
  - both sides record the same cases but not the expected count: FAIL INCONCLUSIVE (corpus), RESULT: FAIL;
  - a corpus-only DIFFERENT: the first divergence names the corpus file, RESULT: FAIL;
  - the control: identical records give no FAIL and RESULT: PASS, so the three above fail for their own reason;
  - `check`'s run uses corpus_grade on the corpus's result.
"""
import inspect
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import check, engine  # noqa: E402

NAMES = ["y_a.json", "n_b.json", "i_c.json"]


def case(value):
    return {"outcome": "returned", "steps": {1: ("cJSON_Parse", {"ret": value}), 2: ("<end>", {})}}


def records_for(values):
    return {i: case(v) for i, v in enumerate(values)}


def grade(o, p, expected):
    fails, first = check.corpus_grade(engine.compare(o, p, expected), NAMES)
    out = []
    rc = check._result(list(fails), ["cJSON_Parse"], [], "your-c/cJSON.c", "0" * 64, expected, [1], "sha256 x",
                       "coverage x", out.append, "cjson", None, first_div=first,
                       exercised=1)      # HF-H3: the one claimed function has graded cases here
    return fails, first, rc, [l for l in out if l.startswith("RESULT:")][0]


class CorpusGrade(unittest.TestCase):
    def test_control_identical_passes(self):
        o = records_for([1, 2, 3])
        fails, first, rc, line = grade(o, records_for([1, 2, 3]), 3)
        self.assertEqual((fails, first, rc), ([], None, 0))
        self.assertTrue(line.startswith("RESULT: PASS"), line)

    def test_port_misses_a_case_fails(self):
        p = records_for([1, 2, 3])
        del p[2]
        fails, first, rc, line = grade(records_for([1, 2, 3]), p, 3)
        self.assertEqual(len(fails), 1)
        self.assertTrue(fails[0].startswith("FAIL INCONCLUSIVE (corpus): the two sides cover different cases"), fails)
        self.assertIn("only the C: [2]", fails[0])
        self.assertIsNone(first)
        self.assertEqual(rc, 1)
        self.assertTrue(line.startswith("RESULT: FAIL"), line)

    def test_wrong_count_fails(self):
        o, p = records_for([1, 2]), records_for([1, 2])
        fails, first, rc, line = grade(o, p, 3)
        self.assertEqual(fails, ["FAIL INCONCLUSIVE (corpus): 2 cases recorded, 3 expected"])
        self.assertEqual(rc, 1)
        self.assertTrue(line.startswith("RESULT: FAIL"), line)

    def test_corpus_only_different_fails(self):
        fails, first, rc, line = grade(records_for([1, 2, 3]), records_for([1, 9, 3]), 3)
        self.assertEqual(fails, [])
        self.assertEqual(first[1], "corpus file n_b.json")
        self.assertTrue(first[0].startswith("step 1 cJSON_Parse"), first)
        self.assertEqual(rc, 1)
        self.assertTrue(line.startswith("RESULT: FAIL — first divergence"), line)

    def test_run_uses_corpus_grade(self):
        src = inspect.getsource(check._run)
        self.assertIn("cf, cd = corpus_grade(res, [f.name for f in files])", src)
        self.assertIn("fails += cf", src)


if __name__ == "__main__":
    unittest.main()
