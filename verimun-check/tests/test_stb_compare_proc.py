"""stb_image S-A (the pre-registration's section 1): the comparison runs in its own process (T-B13), with
the rule's recorded-only reduction (verimun_check.reduce.stb) applied there, on both sides.
  - in the process: case 0, the callback traffic "cb" differs and nothing else: SAME (rule OPEN-I: recorded, not
    graded); case 1, only the port's <end> alloc_null differs: SAME (r5 §3: the port's count is recorded only); case 2,
    ret differs: DIFFERENT;
  - the control, the same files without the reduction: case 0 and case 1 DIFFERENT (so the reduction is what made them
    SAME);
  - an unknown reduction: INCONCLUSIVE, no verdicts (never a comparison without its rule);
  - check_stb.graded is reduce.stb (one definition for the process and the C-side marks).
test_separation covers reduce.py under the static rule and the strace rule. The temp dir is removed after each test.
"""
import json
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import check_stb, engine, records, reduce  # noqa: E402

LOAD = {"ret": 1, "x": "32", "y": "32", "comp": "3", "n": 3072, "h": "ab"}


def write(path, side, c, cases):
    with open(path, "w") as f:
        f.write(json.dumps({"vmc": 1, "side": side, "c": c, "b": "b"}) + "\n")
        for i, steps in enumerate(cases):
            for k, (call, obs) in enumerate(steps, 1):
                inner = json.dumps({"step": k, "call": call, "obs": obs}).encode().hex()
                f.write(json.dumps({"c": c, "b": "b", "case": i, "rec": inner}) + "\n")
            f.write(json.dumps({"c": c, "b": "b", "case": i, "done": True, "outcome": "returned", "us": 1}) + "\n")
        f.write(json.dumps({"c": c, "b": "b", "end": True, "cases": len(cases)}) + "\n")


class CompareProcess(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbcmp-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        end = lambda n: ("<end>", {"live_blocks": 0, "alloc_null": n})
        oracle = [[("stbi_load_from_callbacks", {**LOAD, "cb": [3, 0, 1]}), end(0)],
                  [("stbi_load_from_memory", LOAD), end(0)],
                  [("stbi_load_from_memory", LOAD), end(0)]]
        port = [[("stbi_load_from_callbacks", {**LOAD, "cb": [5, 1, 1]}), end(0)],
                [("stbi_load_from_memory", LOAD), end(2)],
                [("stbi_load_from_memory", {**LOAD, "ret": 0}), end(0)]]
        self.o, self.p = self.d / "o.jsonl", self.d / "p.jsonl"
        write(self.o, "oracle", "co", oracle)
        write(self.p, "port", "cp", port)

    def run_cmp(self, reduction):
        return engine.compare_files(self.o, self.p, ("co", "b"), ("cp", "b"), 3, reduction=reduction)

    def test_the_stb_reduction_in_the_process(self):
        res = self.run_cmp("stb")
        self.assertIsNone(res["inconclusive"])
        self.assertEqual([res["verdicts"][i][0] for i in range(3)], [records.SAME, records.SAME, records.DIFFERENT])

    def test_the_control_without_the_reduction(self):
        res = self.run_cmp(None)
        self.assertEqual([res["verdicts"][i][0] for i in range(3)],
                         [records.DIFFERENT, records.DIFFERENT, records.DIFFERENT])

    def test_an_unknown_reduction_is_inconclusive(self):
        res = self.run_cmp("no_such_rule")
        self.assertTrue(res["inconclusive"])
        self.assertEqual(res["verdicts"], {})

    def test_one_definition(self):
        self.assertIs(check_stb.graded, reduce.stb)


if __name__ == "__main__":
    unittest.main()
