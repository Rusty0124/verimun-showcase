"""Every NOT RUN line is printed before the RESULT line, which counts them (the reviewer's ruling, 2026-12-17: a buyer has
to see what didn't run, not only a count; HF-M1's NOT RUN lines were written to be printed, and were only counted).
  - _result: the FAIL lines, then the NOT RUN lines in order, then the RESULT line; the RESULT line and the exit code
    are as before;
  - on the toy (VMC_TEST_TOY_C, VMC_TEST_TOY_CORE, bwrap and prlimit): HF-M1's not-enough-temp-space NOT RUN (a record
    cap no disk holds, from --cases 10**9) is printed once, before the one RESULT line, and nothing is built.
Temp dirs are removed after each test.
"""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, check  # noqa: E402

TC, TCORE = os.environ.get("VMC_TEST_TOY_C"), os.environ.get("VMC_TEST_TOY_CORE")
ON = box.available() and box.prlimit_path() is not None


class ResultPrintsNotRun(unittest.TestCase):
    def test_order_and_unchanged_result(self):
        out = []
        rc = check._result(["FAIL [x] a"], ["cJSON_Parse"], [], "your-c/cJSON.c", "0" * 64, 3, [1], "sha256 x",
                           "coverage x", out.append, "cjson", None, not_run=["NOT RUN [y] b", "NOT RUN [z] c"],
                           exercised=1)
        self.assertEqual(out[:3], ["FAIL [x] a", "NOT RUN [y] b", "NOT RUN [z] c"])
        self.assertEqual(len(out), 4)
        self.assertTrue(out[3].startswith("RESULT: FAIL — 1 named FAIL(s), 2 NOT RUN; "), out[3])
        self.assertEqual(rc, 1)


@unittest.skipUnless(TC and TCORE and ON, "VMC_TEST_TOY_C / VMC_TEST_TOY_CORE not set, or no bwrap/prlimit")
class HfM1TempSpace(unittest.TestCase):
    def test_the_temp_space_not_run_is_printed(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-nr-"))
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copytree(pathlib.Path(TCORE) / "src", d / "rust" / "core" / "src")
        out = []
        rc = check.run(d, TC, lib="toy", n_seeds=1, cases=10**9, log=out.append)
        nr = [l for l in out if l.startswith("NOT RUN")]
        self.assertEqual(len(nr), 1, nr)
        self.assertTrue(nr[0].startswith("NOT RUN [HF-M1] not enough temp space for the record cap: "), nr[0])
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1)
        self.assertEqual(out[-1], res[0])
        self.assertLess(out.index(nr[0]), out.index(res[0]))
        # 1 named FAIL: result_line's FAIL nothing claimed (nothing was probed)
        self.assertTrue(res[0].startswith("RESULT: FAIL — 1 named FAIL(s), 1 NOT RUN; "), res[0][:120])
        self.assertFalse([l for l in out if l.startswith("tested build:")], "nothing was built")
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
