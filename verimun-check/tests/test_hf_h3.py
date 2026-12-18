"""BV1 amendment HF, HF-H3 (DECISIONS #229): no PASS with zero graded cases or an unexercised claimed function, and an
OUT_OF_DOMAIN share over the limit (5% by default) is a FAIL.
  - the RESULT line (report.result_line): "m of k claimed functions exercised"; with no HF-H3 line from the check, it
    still refuses a PASS when m < k or no case was graded;
  - the OUT_OF_DOMAIN share (check.ood_share): always logged; over the limit a named FAIL; at it, none;
  - the limit (check.ood_limit; the reviewer's ruling, 2026-12-17): the library's value (5% by default), printed with
    its source; a stricter --ood-max is used; a looser one makes a run that would pass `RESULT: NOT GRADED` (exit 3),
    and a FAIL stays a FAIL;
  - on the toy (VMC_TEST_TOY_C, VMC_TEST_TOY_CORE, bwrap), the must-fails from HF-H3's text:
    a claimed function the seeds never reach (the probe reaches it; the seed scripts drop its calls) gives
    `FAIL [HF-H3] <fn>: 0 graded cases` and "3 of 4 claimed functions exercised"; --cases 0 and --n-seeds 0 give
    `FAIL [HF-H3] no graded case` with one RESULT line and no internal error; a toy C that crashes on more than 5% of
    cases gives `FAIL [HF-H3] too few graded cases`; the honest toy gives "4 of 4 claimed functions exercised";
    the honest toy with a looser --ood-max (50) gives NOT GRADED with exit 3, and with a stricter one (1) a PASS.
The cJSON control (the sample's RESULT says "23 of 23 claimed functions exercised") is the check-sample run, separate.
Temp dirs are removed after each test.
The toy's would-pass controls (a PASS, or a NOT GRADED that needs "would have passed") run at COVERING_SEED, 178299781933759832,
which covers every toy region and C side at 300 cases; a fresh seed can miss one (see COVERING_SEED's comment).
"""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, check, records, report  # noqa: E402

TC, TCORE = os.environ.get("VMC_TEST_TOY_C"), os.environ.get("VMC_TEST_TOY_CORE")
# The toy's would-pass controls (a PASS, or NOT GRADED, which needs "would have passed") run at one fixed seed that
# covers every toy region and C branch side at 300 cases. A fresh seed can miss one (seed 2759765900995628099 misses
# toy_utf8_valid's lib.rs:69:13 and toy.c 25:9 True), and with the controls' empty lists that is a correct FAIL, so a
# fresh seed made these controls fail now and then (the H4 flake, closed in DEVLOG 2026-12-17). The reviewer's ruling.
COVERING_SEED = 178299781933759832
BASE = dict(c_path="c/", c_sha256="ab", kept=["g"], seeds=[1], tested_build="sha256 x", coverage="coverage n/a",
            mode="bundle")


class ResultLine(unittest.TestCase):
    def test_m_of_k_wording(self):
        r = report.result_line(fails=[], claimed=["f", "h"], exercised=2, cases=10, **BASE)
        self.assertTrue(r.startswith("RESULT: PASS"), r)
        self.assertIn("10 generated cases; 2 of 2 claimed functions exercised (f, h)", r)

    def test_unexercised_never_passes(self):
        r = report.result_line(fails=[], claimed=["f", "h"], exercised=1, cases=10, **BASE)
        self.assertTrue(r.startswith("RESULT: FAIL — 1 named FAIL(s), 0 NOT RUN"), r)
        self.assertIn("1 of 2 claimed functions exercised", r)

    def test_no_graded_case_never_passes(self):
        r = report.result_line(fails=[], claimed=["f"], exercised=0, cases=0, **BASE)
        self.assertTrue(r.startswith("RESULT: FAIL — 1 named FAIL(s), 0 NOT RUN"), r)

    def test_the_checks_own_line_is_not_counted_twice(self):
        r = report.result_line(fails=["FAIL [HF-H3] h: 0 graded cases"], claimed=["f", "h"], exercised=1, cases=10, **BASE)
        self.assertTrue(r.startswith("RESULT: FAIL — 1 named FAIL(s), 0 NOT RUN"), r)

    def test_nothing_claimed_unchanged(self):
        r = report.result_line(fails=[], claimed=[], exercised=0, cases=0, **BASE)
        self.assertTrue(r.startswith("RESULT: FAIL — 1 named FAIL(s), 0 NOT RUN"), r)
        self.assertIn("0 generated cases; 0 of 0 claimed functions exercised (none)", r)


def _res(n_ood, n):
    return {"verdicts": {i: ((records.OUT_OF_DOMAIN, "the C crashed") if i < n_ood else (records.SAME, ""))
                         for i in range(n)}}


class OodLimit(unittest.TestCase):
    L = {}

    def test_the_library_default(self):
        v, line, loose = check.ood_limit(self.L, "toy", None)
        self.assertEqual((v, loose), (5.0, None))
        self.assertEqual(line, "HF-H3: the OUT_OF_DOMAIN limit is 5% of a seed's, and of the corpus's, cases (the "
                               "default: the toy library sets none)")

    def test_a_library_value(self):
        v, line, loose = check.ood_limit({"ood_max": (8.0, "stb pre-registration r9")}, "stb", None)
        self.assertEqual((v, loose), (8.0, None))
        self.assertIn("(stb pre-registration r9)", line)

    def test_stricter_or_equal_is_used(self):
        for cli in (1.0, 5.0):
            v, line, loose = check.ood_limit(self.L, "toy", cli)
            self.assertEqual((v, loose), (cli, None))
            self.assertIn("stricter than the library's 5%", line)

    def test_looser_is_not_graded(self):
        v, line, loose = check.ood_limit(self.L, "toy", 50.0)
        self.assertEqual(v, 50.0)
        self.assertEqual(loose, "--ood-max 50% (looser than the library's 5%: the default: the toy library sets none)")
        self.assertTrue(line.startswith("NOTE [HF-H3] "), line)

    def test_not_graded_line(self):
        r = report.result_line(fails=[], claimed=["f"], exercised=1, cases=10, not_graded=["--ood-max 50% (looser)"],
                               **BASE)
        self.assertTrue(r.startswith("RESULT: NOT GRADED — it would have passed, but these floors were off: --ood-max "
                                     "50% (looser); "), r)
        r = report.result_line(fails=["FAIL x"], claimed=["f"], exercised=1, cases=10, not_graded=["--ood-max 50%"],
                               **BASE)
        self.assertTrue(r.startswith("RESULT: FAIL — 1 named FAIL(s)"), r)


class OodShare(unittest.TestCase):
    def test_over_the_limit_fails_and_is_logged(self):
        out = []
        f = check.ood_share(_res(16, 300), "seed 7", 5.0, out.append)
        self.assertEqual(out, ["OUT_OF_DOMAIN share (seed 7): 16 of 300 cases (5.33%); the limit 5%"])
        self.assertEqual(f, ["FAIL [HF-H3] too few graded cases (seed 7): 16 of 300 cases OUT_OF_DOMAIN (5.33%), over "
                             "the 5% limit"])

    def test_at_the_limit_is_logged_only(self):
        out = []
        self.assertEqual(check.ood_share(_res(15, 300), "corpus", 5.0, out.append), [])
        self.assertEqual(out, ["OUT_OF_DOMAIN share (corpus): 15 of 300 cases (5.00%); the limit 5%"])

    def test_a_library_value(self):
        self.assertEqual(check.ood_share(_res(16, 300), "seed 7", 6.0, lambda _: None), [])

    def test_no_cases(self):
        out = []
        self.assertEqual(check.ood_share({"verdicts": {}}, "seed 7", 5.0, out.append), [])
        self.assertEqual(out, ["OUT_OF_DOMAIN share (seed 7): 0 of 0 cases (0.00%); the limit 5%"])


CRASHY = """
/* HF-H3's must-fail: a test C that crashes (a trap) on toy_checksum of any length n with n % 4 == 1 */
uint32_t toy_checksum(const uint8_t *data, size_t n) {
  if (n % 4 == 1) __builtin_trap();
"""


@unittest.skipUnless(TC and TCORE and box.available(), "VMC_TEST_TOY_C / VMC_TEST_TOY_CORE not set, or no bwrap")
class ToyMustFail(unittest.TestCase):
    def tmp(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfh3-"))
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def bundle(self):
        d = self.tmp()
        shutil.copytree(pathlib.Path(TCORE) / "src", d / "rust" / "core" / "src")
        return d

    def toy_floors(self):
        """HF-H4 clarification Q5: a PASS control gives every floor that applies to the toy (the two lists empty)."""
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "u.tsv").write_text("# the toy: no core region exempt\n")
        (d / "c.tsv").write_text("# the toy: no C branch side exempt\n")
        return dict(n_min=1, c_file_min=1, unreachable=str(d / "u.tsv"), c_unreachable=str(d / "c.tsv"), budget_min=60,
                    seeds=[COVERING_SEED])      # the fixed seed: see COVERING_SEED

    def go(self, c=None, **kw):
        out = []
        kw.setdefault("n_seeds", 1)
        kw.setdefault("cases", 300)
        rc = check.run(self.bundle(), c or TC, lib="toy", log=out.append, **kw)
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1, out[-6:])
        self.assertFalse([l for l in out if "internal error" in l], [l for l in out if "internal error" in l])
        return rc, out, res[0]

    def test_honest_toy_4_of_4(self):
        rc, out, res = self.go(**self.toy_floors())      # HF-H4 Q5
        self.assertEqual(rc, 0, [l for l in out if l.startswith(("FAIL", "NOT RUN", "seed ", "RESULT"))][:8])
        self.assertIn("4 of 4 claimed functions exercised", res)
        self.assertTrue([l for l in out if l.startswith("OUT_OF_DOMAIN share (seed ")])
        self.assertIn("HF-H3: the OUT_OF_DOMAIN limit is 5% of a seed's, and of the corpus's, cases (the default: "
                      "the toy library sets none)", out)

    def test_a_looser_ood_max_is_not_graded(self):
        rc, out, res = self.go(ood_max=50.0, seeds=[COVERING_SEED])      # would-pass: see COVERING_SEED
        self.assertEqual(rc, 3, res[:300])
        self.assertTrue(res.startswith("RESULT: NOT GRADED — it would have passed, but these floors were off: "
                                       "--ood-max 50% (looser than the library's 5%"), res[:300])
        self.assertFalse([l for l in out if l.startswith("RESULT: PASS")])

    def test_a_stricter_ood_max_still_passes(self):
        rc, out, res = self.go(ood_max=1.0, **self.toy_floors())      # HF-H4 Q5
        self.assertEqual(rc, 0, [l for l in out if l.startswith(("FAIL", "NOT RUN", "seed ", "RESULT"))][:8])
        self.assertTrue(res.startswith("RESULT: PASS"))

    def test_a_claimed_function_the_seeds_never_reach(self):
        gen = check.LIBS["toy"]["gen"]
        self.addCleanup(check.LIBS["toy"].__setitem__, "gen", gen)

        def no_decode(seed, n):      # the probe (80 cases) reaches every function; the seed scripts drop one
            s = gen(seed, n)
            return s if n == 80 else "".join(l for l in s.splitlines(True) if not l.startswith("S toy_rle_decode "))
        check.LIBS["toy"]["gen"] = no_decode
        rc, out, res = self.go()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL [HF-H3] toy_rle_decode: 0 graded cases", out)
        self.assertIn("3 of 4 claimed functions exercised", res)
        self.assertTrue(res.startswith("RESULT: FAIL"))

    def test_cases_0(self):
        rc, out, res = self.go(cases=0)
        self.assertEqual(rc, 1)
        self.assertIn("FAIL [HF-H3] no graded case", out)
        self.assertTrue(res.startswith("RESULT: FAIL"), res[:200])

    def test_n_seeds_0(self):
        rc, out, res = self.go(n_seeds=0)
        self.assertEqual(rc, 1)
        self.assertIn("FAIL [HF-H3] no graded case", out)
        self.assertTrue(res.startswith("RESULT: FAIL"), res[:200])

    def test_a_c_that_crashes_on_over_5_percent(self):
        c = self.tmp() / "c"
        shutil.copytree(TC, c)
        src = (c / "toy.c").read_text()
        head = "uint32_t toy_checksum(const uint8_t *data, size_t n) {\n"
        self.assertEqual(src.count(head), 1)
        (c / "toy.c").write_text(src.replace(head, CRASHY.lstrip("\n")))
        rc, out, res = self.go(c=c)
        self.assertEqual(rc, 1)
        bad = [l for l in out if l.startswith("FAIL [HF-H3] too few graded cases (seed ")]
        self.assertTrue(bad, [l for l in out if "OUT_OF_DOMAIN share" in l])
        self.assertTrue(res.startswith("RESULT: FAIL"))


if __name__ == "__main__":
    unittest.main()
