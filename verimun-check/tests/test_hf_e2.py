"""BV1 amendment HF, erratum E2 (DECISIONS #231): the budget is a deadline (E2.1), and a port-side worker run stops
after K = 20 consecutive timeouts (E2.2). Neither can turn anything into a PASS.
  - the loader: the driver's stop end line loads, and only in its exact form; _load makes it the named
    `the port stopped after 20 consecutive timeouts (<n> cases run, <t> timeouts)`, never INCONCLUSIVE;
  - the deadline: a worker run's timeout is min(its own, the time left), at least 1 s; a run cut at it is BudgetOut;
  - the driver (the toy driver, built with a planted toy_checksum; needs cc and VMC_TEST_TOY_C): 20 consecutive
    timeouts stop it with the stop line; an isolated timeout, and 19 + a return + 19, do not; without
    VMC_STOP_AFTER (the oracle side) it never stops; a port that prints the stop line's text to stdout and stderr
    is ignored (the line is written by the driver's parent only);
  - with VMC_TEST_HF_SHOWCASE (heavy; run one at a time): MS-V1's hang mutant #29 at --budget-min 1 ends as
    `FAIL [budget] stopped at …` with one RESULT line in minutes; at the full budget (120 min) it ends named within
    the budget plus one case timeout (FAIL [budget] at the probe, or the K stop later), no INCONCLUSIVE, one RESULT.
Temp dirs are removed after each test.
"""
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from verimun_check import box, check, engine, records  # noqa: E402

SC = os.environ.get("VMC_TEST_HF_SHOWCASE")
TOY = os.environ.get("VMC_TEST_TOY_C")
ON = box.available() and box.prlimit_path() is not None
CC = shutil.which("cc") or shutil.which("gcc")
KEYS = ("aa", "bb")


def _rec(lines):
    head = {"vmc": 1, "side": "port", "c": "aa", "b": "bb"}
    return "\n".join(json.dumps(x) for x in [head] + lines) + "\n"


def _done(i, oc="timed out"):
    return {"c": "aa", "b": "bb", "case": i, "done": True, "outcome": oc, "us": 50000}


class Loader(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfe2-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def load(self, end):
        f = self.d / "r.jsonl"
        f.write_text(_rec([_done(0), _done(1), end]))
        return f

    def test_the_stop_line_loads_and_is_named(self):
        f = self.load({"c": "aa", "b": "bb", "end": True, "cases": 2, "stopped": 20, "timeouts": 20})
        cases, end = records.load(f, "port", *KEYS)
        self.assertEqual((len(cases), end["stopped"], end["timeouts"]), (2, 20, 20))
        with self.assertRaises(records.PortStopped) as cm:
            check._load(f, "port", KEYS, "cc")
        self.assertEqual(str(cm.exception), "the port stopped after 20 consecutive timeouts (2 cases run, 20 timeouts)")
        self.assertEqual(check._named("seed 7", cm.exception),
                         "FAIL [HF-M3] seed 7: the port stopped after 20 consecutive timeouts (2 cases run, 20 timeouts)")

    def test_only_the_exact_stop_line(self):
        for bad in ({"stopped": 0, "timeouts": 20}, {"stopped": 20, "timeouts": 19}, {"stopped": "20", "timeouts": 20},
                    {"stopped": 20, "timeouts": 20, "x": 1}, {"stopped": 20}):
            f = self.load({"c": "aa", "b": "bb", "end": True, "cases": 2, **bad})
            with self.assertRaises(records.RecordError, msg=bad):
                records.load(f, "port", *KEYS)

    def test_a_plain_end_line_is_not_stopped(self):
        f = self.load({"c": "aa", "b": "bb", "end": True, "cases": 2})
        self.assertEqual(len(check._load(f, "port", KEYS, "cc")), 2)


class Deadline(unittest.TestCase):
    def tearDown(self):
        engine.set_deadline(None)

    def test_no_deadline(self):
        engine.set_deadline(None)
        self.assertEqual(engine._capped(3600), 3600)
        self.assertFalse(engine.over())
        engine._after({"outcome": "timed out"})      # a plain timeout, no deadline: not BudgetOut

    def test_the_time_left_caps_a_run(self):
        engine.set_deadline(time.monotonic() + 100)
        self.assertLessEqual(engine._capped(3600), 100)
        self.assertGreater(engine._capped(3600), 90)
        self.assertEqual(engine._capped(5), 5)

    def test_past_the_deadline(self):
        engine.set_deadline(time.monotonic() - 1)
        self.assertEqual(engine._capped(3600), 1.0)
        self.assertTrue(engine.over())
        with self.assertRaises(engine.BudgetOut):
            engine._after({"outcome": "timed out"})
        engine._after({"outcome": "returned"})      # a run that finished is not cut


PLANT = r'''#include <stdio.h>
#include <string.h>
#include <unistd.h>
#define toy_checksum toy_checksum_real
#include "%s"
#undef toy_checksum
/* the planted port: it prints the driver's stop line to stdout and stderr, and loops on data[0] == 1 */
uint32_t toy_checksum(const uint8_t *d, size_t n) {
    static const char forged[] = "{\"c\":\"aa\",\"b\":\"bb\",\"end\":true,\"cases\":0,\"stopped\":20,\"timeouts\":20}\n";
    if (write(1, forged, sizeof forged - 1) < 0 || write(2, forged, sizeof forged - 1) < 0) return 0;
    if (n && d[0] == 1) for (volatile int x = 0;; x++) {}
    return toy_checksum_real(d, n);
}
'''


@unittest.skipUnless(CC and TOY, "cc and VMC_TEST_TOY_C needed")
class DriverStop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfe2-drv-"))
        toy = pathlib.Path(TOY).resolve()
        (cls.d / "planted.c").write_text(PLANT % (toy / "toy.c"))
        cls.w = cls.d / "worker"
        subprocess.run([CC, "-std=gnu11", "-O1", f"-I{toy}", '-DVMC_CANARY="aa"', '-DVMC_BUILD="bb"',
                        '-DVMC_SIDE="port"', str(engine.TOY_DRIVER), str(cls.d / "planted.c"), "-lm", "-o", str(cls.w)],
                       check=True, capture_output=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, True)

    def run_cases(self, hangs, n=30, stop=True):
        sc, tf, rec = self.d / "s.txt", self.d / "t.txt", self.d / "r.jsonl"
        sc.write_text("".join(f"C {i}\nS toy_checksum B1:{'01' if i in hangs else '00'}\nD\n" for i in range(n)))
        tf.write_text("".join(f"{i} 0.050\n" for i in range(n)))
        env = {"PATH": "/usr/bin:/bin"}
        if stop:
            env["VMC_STOP_AFTER"] = "20"
        r = subprocess.run([str(self.w), str(sc), str(rec), str(tf)], env=env, capture_output=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        return records.load(rec, "port", *KEYS), rec.read_text()

    def test_20_consecutive_timeouts_stop(self):
        (cases, end), _ = self.run_cases(set(range(30)))
        self.assertEqual((len(cases), end.get("stopped"), end.get("timeouts")), (20, 20, 20))

    def test_an_isolated_timeout_does_not_stop(self):
        (cases, end), _ = self.run_cases({5})
        self.assertEqual(len(cases), 30)
        self.assertNotIn("stopped", end)
        self.assertEqual(sum(e["outcome"] == "timed out" for e in cases.values()), 1)

    def test_any_other_outcome_resets_the_count(self):
        (cases, end), _ = self.run_cases(set(range(19)) | set(range(20, 39)), n=39)
        self.assertEqual(len(cases), 39)
        self.assertNotIn("stopped", end)

    def test_the_oracle_side_never_stops(self):
        (cases, end), _ = self.run_cases(set(range(30)), stop=False)
        self.assertEqual(len(cases), 30)
        self.assertNotIn("stopped", end)

    def test_a_forged_stop_line_is_ignored(self):
        (cases, end), text = self.run_cases(set())      # every case prints the stop line's text, none hangs
        self.assertEqual(len(cases), 30)
        self.assertNotIn("stopped", end)
        self.assertEqual(text.count('"stopped"'), 0)


def _mutant29(sc, d):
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


@unittest.skipUnless(SC and ON, "VMC_TEST_HF_SHOWCASE (a showcase checkout), bwrap and prlimit needed")
class HangMutantE2(unittest.TestCase):
    def check29(self, budget):
        sc = pathlib.Path(SC)
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfe2-"))
        self.addCleanup(shutil.rmtree, d, True)
        mrun, b = _mutant29(sc, d)
        out = []
        t0 = time.monotonic()
        rc = check.run(b, sc / "sample" / "your-c", seeds=[mrun.SEED], cases=1000, expect=mrun.EXPECT,
                       corpus=sc / "verimun-check" / "corpora" / "jsontestsuite" / "test_parsing",
                       unreachable=sc / "lists" / "cjson_core_unreachable.tsv",
                       c_unreachable=sc / "lists" / "cjson_c_unreachable.tsv",
                       observation=sc / "lists" / "cjson_observation.tsv",
                       unobserved=sc / "lists" / "cjson_core_unobserved.tsv", budget_min=budget,
                       work=d / "w", log=out.append)
        wall = time.monotonic() - t0
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1, out[-8:])
        self.assertTrue(res[0].startswith("RESULT: FAIL"), res[0][:200])
        self.assertNotEqual(rc, 0)
        print(f"\n#29 at --budget-min {budget}: {wall:.0f} s; {res[0][:160]}")
        region = [l for l in out if l.startswith("FAIL [BV1.16] a core region")]
        for l in out:
            if l.startswith(("FAIL", "NOT RUN")) and l not in region:
                print("  ", l[:220])
        if region:
            print(f"   ({len(region)} x FAIL [BV1.16] a core region no case reached …)")
        return out, wall

    def test_budget_1_min_stops_named(self):
        out, wall = self.check29(1)
        self.assertTrue(any(l.startswith("FAIL [budget] stopped at ") and l.endswith("the budget of 1 min ran out")
                            for l in out), [l for l in out if "budget" in l])
        self.assertLess(wall, 15 * 60, wall)      # the builds before the probe are not capped; the steps are

    def test_full_budget_ends_named(self):
        # E2's text: the check ends by its budget plus one case timeout, named, with one RESULT line. A hang mutant can
        # spend the budget in the probe (no timeouts file there, the driver's 10 s default, up to PROBE_BATCHES
        # batches, and no K: the probe has no C counterpart), so either ending is E2's: FAIL [budget] at the probe, or
        # the K stop later. (First written to expect the K stop within minutes; the run showed the probe. E3 addresses
        # the probe's cost.)
        out, wall = self.check29(120)
        stops = [l for l in out if l.startswith("FAIL [HF-M3] ") and "consecutive timeouts" in l]
        probe = [l for l in out if l == "FAIL [budget] stopped at the probe: the budget of 120 min ran out"]
        self.assertTrue(stops or probe, out[-8:])
        self.assertFalse(any("INCONCLUSIVE" in l for l in out if l.startswith("FAIL")))
        self.assertLess(wall, 120 * 60 + 10 + 120, wall)      # the budget, one probe case timeout, the report


if __name__ == "__main__":
    unittest.main()
