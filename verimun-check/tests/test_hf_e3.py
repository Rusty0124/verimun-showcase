"""BV1 amendment HF, erratum E3 (DECISIONS #233): a probe batch where every case timed out ends the probe as NOT RUN.
It can't turn anything into a PASS (a NOT RUN makes the RESULT line FAIL).
  - the rule (planted probe records, loaded as the probe loads them): a batch where every case timed out stops the
    probe; a batch where some cases timed out and one returned does not; an empty batch and a case with no done line
    do not count as all timed out;
  - with VMC_TEST_HF_SHOWCASE and the toy (heavy; run one at a time, about 15 min): a toy core whose every function
    spins ends at the probe's first batch with the exact NOT RUN line and the exact RESULT line (0 generated
    cases; 0 of 4 claimed functions exercised, `1 named FAIL(s), 1 NOT RUN`: E3's erratum note and HF-H3's no graded
    case), with no worker step after it;
  - with VMC_TEST_HF_SHOWCASE (heavy, up to the 120 min budget): MS-V1's hang mutant #29 ends as under E2 (FAIL
    [budget] at the probe, or E2's K stop later; E3's NOT RUN only if a hidden seed gives an all-timeout batch), named,
    one RESULT line. E3 does not, in general, shorten #29 (the reviewer's ruling (b) after this test's first form NOT
    PASSED: 75 of 80 of its probe cases time out, not all).
The honest sample control (unchanged, a plain PASS) is the check-sample command in the HF handoff, run separately.
Temp dirs are removed after each test.
"""
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from verimun_check import box, check, records, report  # noqa: E402

SC = os.environ.get("VMC_TEST_HF_SHOWCASE")
TC, TCORE = os.environ.get("VMC_TEST_TOY_C"), os.environ.get("VMC_TEST_TOY_CORE")
ON = box.available() and box.prlimit_path() is not None
KEYS = ("aa", "bb")
NOT_RUN_1 = ("NOT RUN [HF-M3] the probe: every case of batch 1 timed out (over 10 s each): the port hangs or is far "
             "slower than expected; see the probe log")


def _rec(lines):
    head = {"vmc": 1, "side": "port", "c": "aa", "b": "bb"}
    end = {"c": "aa", "b": "bb", "end": True, "cases": len({x["case"] for x in lines})}
    return "\n".join(json.dumps(x) for x in [head] + lines + [end]) + "\n"


def _done(i, oc):
    return {"c": "aa", "b": "bb", "case": i, "done": True, "outcome": oc, "us": 10_000_000}


class ProbeRule(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfe3-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def batch(self, lines):
        f = self.d / "rec_1.jsonl"
        f.write_text(_rec(lines))
        return records.load(f, "port", *KEYS)[0]      # as the probe loop loads it

    def test_every_case_timed_out_stops(self):
        self.assertTrue(check.probe_all_timed_out(self.batch([_done(i, "timed out") for i in range(80)])))

    def test_some_timed_out_one_returned_goes_on(self):
        lines = [_done(i, "timed out") for i in range(79)] + [_done(79, "returned")]
        self.assertFalse(check.probe_all_timed_out(self.batch(lines)))

    def test_other_outcomes_go_on(self):
        for oc in ("returned", "crashed", "sanitizer"):
            lines = [_done(i, "timed out") for i in range(79)] + [_done(79, oc)]
            self.assertFalse(check.probe_all_timed_out(self.batch(lines)), oc)

    def test_an_empty_batch_goes_on(self):
        self.assertFalse(check.probe_all_timed_out({}))

    def test_a_case_with_no_done_line_goes_on(self):
        step = {"c": "aa", "b": "bb", "case": 80,
                "rec": json.dumps({"step": 0, "call": "f", "obs": {}}).encode().hex()}
        lines = [_done(i, "timed out") for i in range(80)] + [step]
        cases = self.batch(lines)
        self.assertNotIn("outcome", cases[80])
        self.assertFalse(check.probe_all_timed_out(cases))


def _mutant29(sc, d):
    """The same mutant as test_hf_e2 (copied here: BV1.9's self-containment check allows no test-to-test import)."""
    spec = importlib.util.spec_from_file_location("vmc_mutants_run", sc / "mutants" / "run.py")
    mrun = importlib.util.module_from_spec(spec)      # mutants/run.py: apply_diff and the settings mutants.sh uses
    spec.loader.exec_module(mrun)
    m = json.loads((sc / "mutants" / "cjson-core.json").read_text())["mutants"][28]
    assert m["name"] == "src/lib.rs:142:25: replace += with *= in Buf<'a>::skip_ws", m["name"]
    b = d / "m"
    shutil.copytree(sc / "sample" / "cjson-core", b)
    lib = b / "rust" / "core" / "src" / "lib.rs"
    lib.write_text(mrun.apply_diff(lib.read_text(), m["diff"]))
    return mrun, b


HANG = "\n    if true { loop { std::hint::spin_loop(); } }\n"


def _hang_all(src, names):
    """Every named pub fn of the toy core spins forever at its first line."""
    for n in names:
        i = src.index(f"pub fn {n}(")
        j = src.index("{", i) + 1
        src = src[:j] + HANG + src[j:]
    return src


@unittest.skipUnless(SC and ON and TC and TCORE, "VMC_TEST_HF_SHOWCASE (the heavy-test switch), VMC_TEST_TOY_C, "
                     "VMC_TEST_TOY_CORE, bwrap and prlimit needed")
class AllHangToyE3(unittest.TestCase):
    # E3's own path, end to end: a toy core whose every function spins, so every probe case of batch 1 times out
    # (80 x the driver's 10 s default). Added when #29 turned out not to reach E3 (75 of 80 cases time out); it pins
    # the exact RESULT line after a first-batch stop (the reviewer's request, 2026-12-17).
    def test_first_batch_all_timeouts_is_not_run(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfe3-"))
        self.addCleanup(shutil.rmtree, d, True)
        core = d / "b" / "rust" / "core"
        shutil.copytree(pathlib.Path(TCORE) / "src", core / "src")
        lib = core / "src" / "lib.rs"
        lib.write_text(_hang_all(lib.read_text(), ["toy_checksum", "toy_utf8_valid", "toy_rle_encode", "toy_rle_decode"]))
        out = []
        t0 = time.monotonic()
        rc = check.run(d / "b", TC, lib="toy", n_seeds=1, cases=300, budget_min=120, work=d / "w", log=out.append)
        wall = time.monotonic() - t0
        print(f"\nthe all-hang toy under E3: {wall:.0f} s")
        for l in out:
            if l.startswith(("FAIL", "NOT RUN", "RESULT", "probe:")):
                print("  ", l[:220])
        self.assertEqual(rc, 1)
        self.assertEqual([l for l in out if l.startswith("NOT RUN")], [NOT_RUN_1])
        self.assertIn("probe: 80 hidden-seed cases (1 batch); core functions never reached: none", out)
        self.assertFalse([l for l in out if l.startswith("FAIL")], "no named FAIL is printed before the RESULT line")
        self.assertFalse([l for l in out if l.startswith(("seed ", "corpus", "ASan", "O8"))], "no later step runs")
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1, out[-8:])
        self.assertEqual(out[-1], res[0], "the RESULT line is the last line")
        c_file = pathlib.Path(TC) / "toy.c"
        tested = re.search(r"^tested build: \S+ sha256 ([0-9a-f]{64});", "\n".join(out), re.M).group(1)
        # E3's erratum note under #233: the masks rule claims every function not seen answering NotTranslated, so after
        # a first-batch stop all 4 are claimed, with 0 cases; the line FAILs on the NOT RUN. Under HF-H3 it reads "0 of 4
        # claimed functions exercised", and result_line adds FAIL [HF-H3] no graded case (counted, not a log line).
        m = re.fullmatch(r"RESULT: FAIL — 1 named FAIL\(s\), 1 NOT RUN; your C \((.+), sha256 ([0-9a-f]{64})\); "
                         r"0 generated cases; 0 of 4 claimed functions exercised \(toy_checksum, toy_rle_decode, "
                         r"toy_rle_encode, toy_utf8_valid\); stays your C: 0 \(none\); seeds ; mode bundle \(toy\); tested build: "
                         r"sha256 ([0-9a-f]{64})(?:, built with [^;]*)?; not measured; it does not cover (.*)", res[0])
        self.assertTrue(m, res[0])
        self.assertEqual(pathlib.Path(m.group(1)).resolve(), c_file.resolve())
        self.assertEqual(m.group(2), hashlib.sha256(c_file.read_bytes()).hexdigest())
        self.assertEqual(m.group(3), tested)
        self.assertEqual(m.group(4), ", ".join(report.DOES_NOT_COVER))
        self.assertLess(wall, 30 * 60, wall)      # the builds plus one batch of 80 x 10 s, far under the budget


@unittest.skipUnless(SC and ON, "VMC_TEST_HF_SHOWCASE (a showcase checkout), bwrap and prlimit needed")
class HangMutantE3(unittest.TestCase):
    # The reviewer's ruling (b), 2026-12-17, after this test's first form NOT PASSED (DEVLOG, e3_m29_full_r2.txt):
    # E3 does not shorten #29. Only 75 of 80 of #29's probe cases time out (5 return in under 2 ms), so no batch is all
    # timeouts and E3 never fires. #29 ends as under E2: FAIL [budget] at the probe (when its hidden-seed batches keep
    # missing a core function), or E2's K stop in the later steps (when the probe reaches them all); and E3's NOT RUN
    # stays possible: another hidden seed can give a batch where all 80 time out, and E3 firing then is correct. So
    # the test asserts what always holds, whichever of the three ends it: a FAIL, exactly one RESULT line, one of the
    # three named endings, no INCONCLUSIVE, within the budget plus one case timeout. E3's own path is AllHangToyE3.
    def test_full_budget_ends_named(self):
        sc = pathlib.Path(SC)
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfe3-"))
        self.addCleanup(shutil.rmtree, d, True)
        mrun, b = _mutant29(sc, d)
        out = []
        t0 = time.monotonic()
        rc = check.run(b, sc / "sample" / "your-c", seeds=[mrun.SEED], cases=1000, expect=mrun.EXPECT,
                       corpus=sc / "verimun-check" / "corpora" / "jsontestsuite" / "test_parsing",
                       unreachable=sc / "lists" / "cjson_core_unreachable.tsv",
                       c_unreachable=sc / "lists" / "cjson_c_unreachable.tsv",
                       observation=sc / "lists" / "cjson_observation.tsv",
                       unobserved=sc / "lists" / "cjson_core_unobserved.tsv", budget_min=120,
                       work=d / "w", log=out.append)
        wall = time.monotonic() - t0
        print(f"\n#29 at --budget-min 120 under E3: {wall:.0f} s")
        for l in out:
            if l.startswith(("FAIL", "NOT RUN", "RESULT", "probe:")):
                print("  ", l[:220])
        self.assertEqual(rc, 1)
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1, out[-8:])
        self.assertTrue(res[0].startswith("RESULT: FAIL"), res[0][:200])
        stops = [l for l in out if l.startswith("FAIL [HF-M3] ") and "consecutive timeouts" in l]
        probe = [l for l in out if l == "FAIL [budget] stopped at the probe: the budget of 120 min ran out"]
        self.assertFalse(any("INCONCLUSIVE" in l for l in out if l.startswith("FAIL")))
        nr = [l for l in out if l.startswith("NOT RUN")]
        self.assertIn(nr, ([], [l for l in out if re.fullmatch(r"NOT RUN \[HF-M3\] the probe: every case of batch \d+ timed "
                                                               r"out \(over 10 s each\): .*", l)]))
        self.assertTrue(stops or probe or nr, out[-8:])
        self.assertLess(wall, 120 * 60 + 10 + 120, wall)      # the budget, one probe case timeout, the report


if __name__ == "__main__":
    unittest.main()
