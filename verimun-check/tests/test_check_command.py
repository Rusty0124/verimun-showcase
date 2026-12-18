"""The assembled `check` command on the toy (fast), with VMC_TEST_TOY_C and VMC_TEST_TOY_CORE; skipped without them.
  - an honest toy core: RESULT PASS, 4 of 4 claimed, the tested build's sha256 in RESULT;
  - every function NotTranslated (T-B16's shape): FAIL nothing claimed, RESULT not PASS;
  - --expect naming a function the probe leaves unclaimed: FAIL [QB7];
  - amendment 2: the toy's coverage is measured (both the core and the C, with the toy's own driver); a time budget
    exceeded is a FAIL [budget] that stops the run at the deadline (HF erratum E2.1), a C side not covered and not on the C list is a FAIL [RD4-7], the C list's format.
The command's own work dir is a temporary dir it removes.
The toy's would-pass controls (a PASS, or a NOT GRADED that needs "would have passed") run at COVERING_SEED, 178299781933759832,
which covers every toy region and C side at 300 cases; a fresh seed can miss one (see COVERING_SEED's comment).
"""
import io
import os
import pathlib
import re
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


def untranslate(src, names):
    for n in names:
        i = src.index(f"pub fn {n}(")
        j = src.index("{", i) + 1
        src = src[:j] + "\n    if true { return Err(NotTranslated); }\n" + src[j:]
    return src


@unittest.skipUnless(TC and TCORE and box.available(), "VMC_TEST_TOY_C / VMC_TEST_TOY_CORE not set, or no bwrap")
class CheckCommand(unittest.TestCase):
    def bundle(self, names=()):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):
            self.addCleanup(shutil.rmtree, d, True)
        core = d / "rust" / "core"
        shutil.copytree(pathlib.Path(TCORE) / "src", core / "src")
        if names:
            lib = core / "src" / "lib.rs"
            lib.write_text(untranslate(lib.read_text(), names))
        return d

    def toy_floors(self):
        """HF-H4 clarification Q5: a PASS control gives every floor that applies to the toy (the two lists empty)."""
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "u.tsv").write_text("# the toy: no core region exempt\n")
        (d / "c.tsv").write_text("# the toy: no C branch side exempt\n")
        return dict(n_min=1, c_file_min=1, unreachable=str(d / "u.tsv"), c_unreachable=str(d / "c.tsv"), budget_min=60,
                    seeds=[COVERING_SEED])      # the fixed seed: see COVERING_SEED

    def go(self, b, **kw):
        out = []
        rc = check.run(b, TC, lib="toy", n_seeds=1, cases=300, log=out.append, **kw)      # 300: every C side reached at COVERING_SEED, not at every seed
        return rc, out

    def test_honest_pass(self):
        rc, out = self.go(self.bundle(), **self.toy_floors())      # HF-H4 Q5
        result = [l for l in out if l.startswith("RESULT:")][0]
        self.assertEqual(rc, 0, result)
        self.assertTrue(result.startswith("RESULT: PASS"))
        self.assertIn("4 of 4 claimed", result)
        self.assertTrue(re.search(r"tested build: sha256 [0-9a-f]{64}", result))

    def test_nothing_claimed(self):
        rc, out = self.go(self.bundle(["toy_checksum", "toy_utf8_valid", "toy_rle_encode", "toy_rle_decode"]))
        self.assertEqual(rc, 1)
        self.assertIn("FAIL nothing claimed", out)
        self.assertTrue([l for l in out if l.startswith("RESULT: FAIL")])

    def test_expect(self):
        rc, out = self.go(self.bundle(["toy_utf8_valid"]), expect=["toy_utf8_valid", "toy_checksum"])
        self.assertEqual(rc, 1)
        self.assertIn("FAIL [QB7] expected function not claimed: toy_utf8_valid", out)


    # HF erratum E2.1 (DECISIONS #231): split from test_add2_coverage_measured_and_budget, because the budget is now a
    # deadline and a run stops at it before coverage; every assertion of the old test is kept in one of the two
    def test_add2_coverage_measured(self):
        rc, out = self.go(self.bundle(), **dict(self.toy_floors(), c_file_min=85))      # HF-H4 Q5 and Q6 (budget 60)
        self.assertEqual(rc, 0, [l for l in out if l.startswith(("FAIL", "RESULT"))][:5])
        self.assertFalse(any(l.startswith("FAIL [budget]") for l in out))
        self.assertFalse([l for l in out if "not measured" in l], [l for l in out if "not measured" in l])
        self.assertTrue([l for l in out if l.startswith("C branch coverage, the whole of toy.c")])
        self.assertFalse([l for l in out if l.startswith("FAIL [RD4-7]") or l.startswith("FAIL [BV1.16]")])

    def test_budget_stops_named(self):
        rc, out = self.go(self.bundle(), budget_min=0.001, c_file_min=85)
        self.assertEqual(rc, 1)
        self.assertTrue(any(l.startswith("FAIL [budget] stopped at ") and l.endswith("the budget of 0.001 min ran out")
                            for l in out), out[-5:])
        self.assertEqual(len([l for l in out if l.startswith("RESULT:")]), 1, out[-5:])

    def test_add2_c_side_unlisted_fails(self):
        # one case per seed rarely reaches every side of toy_utf8_valid; a side missed and not listed is a FAIL
        out = []
        check.run(self.bundle(), TC, lib="toy", n_seeds=1, cases=1, log=out.append)
        miss = [l for l in out if l.startswith("FAIL [RD4-7] your C's ")]
        self.assertTrue(miss, [l for l in out if "C branch" in l])
        lst = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        self.addCleanup(shutil.rmtree, lst, True)
        rows = []
        for l in miss:
            m = re.match(r"FAIL \[RD4-7\] your C's (\S+): branch (\S+) (True|False) ", l)
            rows.append(f"{m.group(1)}\t{m.group(2)}\t{m.group(3)}\ttest")
        (lst / "c.tsv").write_text("# test\n" + "\n".join(rows) + "\n")
        out2 = []
        check.run(self.bundle(), TC, lib="toy", n_seeds=1, cases=1, log=out2.append, c_unreachable=str(lst / "c.tsv"),
                  seeds=[int(re.search(r"^seed (\d+):", "\n".join(out), re.M).group(1))])
        self.assertFalse([l for l in out2 if l.startswith("FAIL [RD4-7] your C's ")])

    def test_add2_c_list_format(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "bad.tsv").write_text("f\t1:2\tMaybe\treason\n")
        with self.assertRaises(ValueError):
            check.read_c_unreachable(d / "bad.tsv")
        (d / "ok.tsv").write_text("# c\nf\t1:2\tTrue\tguard\n")
        self.assertEqual(check.read_c_unreachable(d / "ok.tsv"), {("f", "1:2", "True")})


if __name__ == "__main__":
    unittest.main()
