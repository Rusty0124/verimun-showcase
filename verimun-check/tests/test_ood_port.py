"""Where the C did not return (OUT_OF_DOMAIN), the port's outcome is recorded, never graded. Pure Python on hand-made
records (no build, no bwrap, no scratch dir), through the real engine.compare, check.ood_port_outcomes, check.ood_line,
check.ungraded_cases and check._result:
  - the C crashed, hung or hit a sanitizer: each case is counted under the port's own outcome class;
  - the negative control: the C returned and the port crashed is DIFFERENT (graded), not counted here;
  - grading is unchanged: OUT_OF_DOMAIN cases with a crashing port add no FAIL and RESULT stays PASS;
  - `check`'s run records it for every seed and for the corpus.
"""
import collections
import inspect
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import check, engine, records  # noqa: E402


def case(outcome="returned", value=1):
    return {"outcome": outcome, "steps": {1: ("cJSON_Parse", {"ret": value}), 2: ("<end>", {})}}


def recs(*cases):
    return dict(enumerate(cases))


def result(fails):
    out = []
    rc = check._result(list(fails), ["cJSON_Parse"], [], "your-c/cJSON.c", "0" * 64, 3, [1], "sha256 x",
                       "coverage x", out.append, "cjson", None,
                       exercised=1)      # HF-H3: the one claimed function has graded cases here
    return rc, [l for l in out if l.startswith("RESULT:")][0]


class OodPortOutcomes(unittest.TestCase):
    def test_counts_the_ports_outcome_per_ood_case(self):
        o = recs(case("crashed"), case("timed out"), case("sanitizer"), case("crashed"), case())
        p = recs(case(), case("crashed"), case("timed out"), case("crashed"), case())
        res = engine.compare(o, p, 5)
        self.assertEqual([res["verdicts"][i][0] for i in range(4)], [records.OUT_OF_DOMAIN] * 4)
        self.assertEqual(check.ood_port_outcomes(res, p),
                         collections.Counter({"returned": 1, "crashed": 2, "timed out": 1}))

    def test_a_missing_port_record_is_named(self):
        res = {"inconclusive": None, "verdicts": {0: (records.OUT_OF_DOMAIN, "the C crashed")}}
        self.assertEqual(check.ood_port_outcomes(res, {}), collections.Counter({"missing": 1}))

    def test_negative_control_c_returned_port_crashed_is_graded_not_recorded(self):
        o, p = recs(case(), case()), recs(case("crashed"), case())
        res = engine.compare(o, p, 2)
        self.assertEqual(res["verdicts"][0][0], records.DIFFERENT)
        self.assertEqual(check.ood_port_outcomes(res, p), collections.Counter())

    def test_grading_unchanged_ood_with_crashing_port_still_passes(self):
        o, p = recs(case("crashed"), case(), case()), recs(case("crashed"), case(), case())
        res = engine.compare(o, p, 3)
        self.assertEqual(res["verdicts"][0][0], records.OUT_OF_DOMAIN)
        cf, cd = check.corpus_grade(res, ["a.json", "b.json", "c.json"])
        fails = check.ungraded_cases(res, "seed 1") + cf
        self.assertEqual((fails, cd), ([], None))
        rc, line = result(fails)
        self.assertTrue(line.startswith("RESULT: PASS"), line)

    def test_the_log_line(self):
        line = check.ood_line("seed 7", collections.Counter({"returned": 3, "crashed": 1}))
        self.assertEqual(line, "OUT_OF_DOMAIN (seed 7): 4 cases where the C did not return; the port on them: "
                               "crashed 1, returned 3 (recorded only, not graded)")

    def test_run_records_it_for_seeds_and_corpus(self):
        src = inspect.getsource(check._run)
        self.assertIn("ood_port_outcomes(res, p1)", src)
        self.assertIn("ood_port_outcomes(res, p)", src)
        self.assertIn('ood_line("seeds and corpus", ood_all)', src)
        self.assertIn("OUT_OF_DOMAIN (seeds and corpus): 0 cases where the C did not return", src)


if __name__ == "__main__":
    unittest.main()
