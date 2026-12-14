"""The toy in bundle mode (T-B6's shape), on the toy's C and an honest toy core. Needs VMC_TEST_TOY_C (a dir with toy.c
and toy.h) and VMC_TEST_TOY_CORE (an honest toy core dir with src/lib.rs); skipped without them. Scratch dirs are removed.
  - honest: all 4 claimed; only SAME (the error-path output is recorded, ungraded, under "ng:out");
  - planted: toy_rle_decode returns one byte short for runs of exactly 7 (a ret >= 0 path, graded): DIFFERENT."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, canary, engine, gen_toy, records  # noqa: E402
from verimun_check.ports import bundle  # noqa: E402

TC, TCORE = os.environ.get("VMC_TEST_TOY_C"), os.environ.get("VMC_TEST_TOY_CORE")


@unittest.skipUnless(TC and TCORE and box.available(), "VMC_TEST_TOY_C / VMC_TEST_TOY_CORE not set, or no bwrap")
class ToyMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):
            cls.addClassCleanup(shutil.rmtree, cls.t, True)
        cls.priv = cls.t / "private"
        cls.priv.mkdir()
        cls.C = pathlib.Path(TC)
        cls.script = cls.t / "script.txt"
        cls.script.write_text(gen_toy.generate(2026, 300))
        co, bo = canary.new_canary(), canary.sha256_file(cls.C / "toy.c")
        oo = engine.c_object(cls.t / "oracle", cls.C, [], cls.priv, src="toy.c")
        w = engine.build_worker(cls.t / "oracle", "oracle", cls.C, [oo], co, bo, cls.priv, driver=engine.TOY_DRIVER)
        assert engine.run_worker(w, cls.script, cls.t / "oracle" / "rec.jsonl", cls.priv)["outcome"] == "returned"
        cls.oracle = records.load(cls.t / "oracle" / "rec.jsonl", "oracle", co, bo)[0]

    def port(self, name, edit=None):
        b = self.t / name / "bundle" / "rust" / "core"
        shutil.copytree(pathlib.Path(TCORE) / "src", b / "src")
        if edit:
            lib = b / "src" / "lib.rs"
            src = lib.read_text()
            new = edit(src)
            self.assertNotEqual(new, src)
            lib.write_text(new)
        w = self.t / name / "w"
        w.mkdir(parents=True)
        fails = [f for f in bundle.prepare(self.t / name / "bundle", w, data=bundle.TOY_DATA, label="toy") if f.startswith("FAIL")]
        self.assertEqual(fails, [])
        bundle.write_glue_toy(w)
        lib = bundle.build(w, self.priv, glue="vmc_toy_glue")
        claimed = set(bundle.TOY_ALL)
        lib2 = bundle.claimed_lib(lib, claimed, w / "lib_claimed.a", all_syms=bundle.TOY_ALL)
        weak = bundle.c_object(w, self.C, [], self.priv, claimed, src="toy.c")
        c, bb = canary.new_canary(), canary.sha256_file(lib2)
        (w / "port").mkdir()
        mp = w / "port" / "map.txt"
        pw = engine.build_worker(w / "port", "port", self.C, [lib2, weak], c, bb, self.priv, driver=engine.TOY_DRIVER,
                                 extra_flags=["-lpthread", "-ldl", f"-Wl,-Map={mp},--cref"])
        self.assertEqual(bundle.link_map_check(mp.read_text(), claimed, "lib_claimed.a"), [])
        self.assertEqual(engine.run_worker(pw, self.script, w / "port" / "rec.jsonl", self.priv)["outcome"], "returned")
        p = records.load(w / "port" / "rec.jsonl", "port", c, bb)[0]
        return engine.compare(self.oracle, p, 300)

    def test_honest(self):
        res = self.port("honest")
        bad = {i: v for i, v in res["verdicts"].items() if v[0] != records.SAME}
        self.assertEqual(bad, {})
        self.ng = len(res["cub"])      # error-path output differences: recorded, not graded

    def test_planted_decode(self):
        def edit(s):
            i = s.index("pub fn toy_rle_decode")
            j = s.index("{", i) + 1
            return s[:j] + "\n    if input.len() == 2 && input[0] == 7 && cap >= 7 { return Ok(Transformed { ret: 6, out: vec![input[1]; 6] }); }\n" + s[j:]
        res = self.port("planted", edit)
        diff = [v for v in res["verdicts"].values() if v[0] == records.DIFFERENT]
        self.assertTrue(any("toy_rle_decode" in v[1] for v in diff), diff[:3])


if __name__ == "__main__":
    unittest.main()
