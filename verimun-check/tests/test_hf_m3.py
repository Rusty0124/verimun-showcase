"""BV1 amendment HF, HF-M3 (DECISIONS #229): every step ends in a named result, and a RESULT line is always printed.
  - a record cut off mid-line is a named "[HF-M1]/[HF-M3]"-style error, never a bare traceback (_load and _named);
  - an unexpected error inside a step still ends in "FAIL [HF-M3] the check stopped: internal error …" and exactly
    one RESULT line, with a non-zero return (a planted error in bundle.prepare; needs bwrap and prlimit);
  - with VMC_TEST_HF_SHOWCASE (a showcase checkout: sample/, lists/, mutants/cjson-core.json): MS-V1's hang mutant #29
    (src/lib.rs:142:25, `+=` to `*=` in Buf::skip_ws; 17,549 s in MS-V1) at mutants.sh's short setting ends as a
    RESULT: FAIL with a RESULT line, well within its budget. Heavy (one check); temp dirs removed after.
"""
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, check, records  # noqa: E402
from verimun_check.ports import bundle  # noqa: E402

SC = os.environ.get("VMC_TEST_HF_SHOWCASE")
CJ = os.environ.get("VMC_TEST_CJSON_DIR")
ON = box.available() and box.prlimit_path() is not None


class Named(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfm3-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_a_cut_record_is_named(self):
        f = self.d / "r.jsonl"
        f.write_text('{"vmc":1,"side":"oracle","c":"aa","b":"bb"}\n{"c":"aa","b":"bb","case":0,"rec":"7b2273')
        with self.assertRaises(records.RecordError) as cm:
            check._load(f, "oracle", ("aa", "bb"), "cc")
        line = check._named("seed 7", cm.exception)
        self.assertTrue(line.startswith("FAIL [HF-M3] seed 7: "), line)


@unittest.skipUnless(ON and CJ, "bwrap, prlimit under /usr and VMC_TEST_CJSON_DIR needed")
class AlwaysAResult(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfm3-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_an_internal_error_still_prints_result(self):
        (self.d / "b" / "rust" / "core" / "src").mkdir(parents=True)
        orig = bundle.prepare

        def boom(*a, **k):
            raise KeyError("planted")
        bundle.prepare = boom
        try:
            out = []
            rc = check.run(self.d / "b", CJ, seeds=[1], cases=10, work=self.d / "w", log=out.append)
        finally:
            bundle.prepare = orig
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1, out[-5:])
        self.assertTrue(res[0].startswith("RESULT: FAIL"), res[0])
        self.assertTrue(any(l.startswith("FAIL [HF-M3] the check stopped: internal error KeyError") for l in out), out[-5:])
        self.assertNotEqual(rc, 0)


@unittest.skipUnless(SC and ON, "VMC_TEST_HF_SHOWCASE (a showcase checkout), bwrap and prlimit needed")
class HangMutant(unittest.TestCase):
    def test_ms_v1_29_ends_with_a_result(self):
        sc = pathlib.Path(SC)
        spec = importlib.util.spec_from_file_location("vmc_mutants_run", sc / "mutants" / "run.py")
        mrun = importlib.util.module_from_spec(spec)      # mutants/run.py: apply_diff and the settings mutants.sh uses
        spec.loader.exec_module(mrun)
        data = json.loads((sc / "mutants" / "cjson-core.json").read_text())
        m = data["mutants"][28]
        self.assertEqual(m["name"], "src/lib.rs:142:25: replace += with *= in Buf<'a>::skip_ws")
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-hfm3-"))
        self.addCleanup(shutil.rmtree, d, True)
        b = d / "m"
        shutil.copytree(sc / "sample" / "cjson-core", b)
        lib = b / "rust" / "core" / "src" / "lib.rs"
        lib.write_text(mrun.apply_diff(lib.read_text(), m["diff"]))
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
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1, out[-8:])
        self.assertTrue(res[0].startswith("RESULT: FAIL"), res[0][:200])
        self.assertNotEqual(rc, 0)
        self.assertLess(wall, 120 * 60, wall)
        print(f"\n#29: {wall:.0f} s; {res[0][:160]}")
        for l in out:
            if l.startswith("FAIL"):
                print("  ", l[:200])


if __name__ == "__main__":
    unittest.main()
