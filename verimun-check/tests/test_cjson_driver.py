"""The cJSON driver and generator, end to end (slice 2), on the buyer's own C.
Needs VMC_TEST_CJSON_DIR: a directory holding the buyer's cJSON.c and cJSON.h (skipped without it).
  - the same C on both sides: every case SAME (the oracle against itself, two builds with different canaries);
  - a port with one planted change (cJSON_GetArraySize wrong for arrays of exactly 6 items, as RT1's liar): DIFFERENT,
    first seen at a GetArraySize step;
  - the same seed gives the same script; another seed, another script (T-B7's generator half)."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, canary, engine, gen_cjson, records  # noqa: E402

C = os.environ.get("VMC_TEST_CJSON_DIR")


@unittest.skipUnless(C and box.available(), "VMC_TEST_CJSON_DIR not set, or no bwrap")
class Driver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):      # removed when the class ends, even after a failure in setUpClass
            cls.addClassCleanup(shutil.rmtree, cls.t, True)
        cls.priv = cls.t / "private"
        cls.priv.mkdir()
        # E1: this class sets the record cap its 400-case workers need, as check.run would, and gives the module's back;
        # it no longer depends on a cap another test left set (the reviewer's ruling, 2026-12-17)
        cls.addClassCleanup(box.set_record_cap, box.RECORD_CAP)
        box.set_record_cap(box.record_cap("cjson", 400))
        for side in ("o", "h", "p"):
            d = cls.t / side
            d.mkdir()
            shutil.copy(pathlib.Path(C) / "cJSON.h", d)
            src = (pathlib.Path(C) / "cJSON.c").read_text()
            if side == "p":
                old = "CJSON_PUBLIC(int) cJSON_GetArraySize(const cJSON *array)\n{"
                assert src.count(old) == 1
                src = src.replace(old, old + "\n    if (array && array->child && cJSON_GetArrayItem(array, 5) && !cJSON_GetArrayItem(array, 6)) return 5;")
            (d / "cJSON.c").write_text(src)
        cls.script = cls.t / "script.txt"
        cls.script.write_text(gen_cjson.generate(20261209, 400))
        cls.keys = {}
        cls.rec = {}
        for side, d in (("oracle", "o"), ("port", "h"), ("port", "p")):
            c, b = canary.new_canary(), canary.sha256_file(cls.t / d / "cJSON.c")
            w = engine.build_worker(cls.t / f"w_{d}", side, cls.t / d, [cls.t / d / "cJSON.c"], c, b, cls.priv)
            out = cls.t / f"w_{d}" / "records.jsonl"
            r = engine.run_worker(w, cls.script, out, cls.priv)
            assert r["outcome"] == "returned", r
            cls.keys[d] = (c, b)
            cls.rec[d] = out

    def load(self, d, side, other):
        return records.load(self.rec[d], side, *self.keys[d], forbidden_canaries=(self.keys[other][0],))[0]

    def test_same_c_is_same(self):
        o, h = self.load("o", "oracle", "h"), self.load("h", "port", "o")
        res = engine.compare(o, h, 400)
        self.assertIsNone(res["inconclusive"])
        bad = {i: v for i, v in res["verdicts"].items() if v[0] not in (records.SAME, records.OUT_OF_DOMAIN)}
        self.assertEqual(bad, {})
        ood = sum(v[0] == records.OUT_OF_DOMAIN for v in res["verdicts"].values())
        self.assertLess(ood, 20, "too many cases outside the C's domain")

    def test_planted_divergence_found(self):
        o, p = self.load("o", "oracle", "p"), self.load("p", "port", "o")
        res = engine.compare(o, p, 400)
        diff = [(i, v) for i, v in res["verdicts"].items() if v[0] == records.DIFFERENT]
        self.assertTrue(diff, "the planted GetArraySize bug was not found")
        self.assertTrue(any("cJSON_GetArraySize" in v[1] for _, v in diff), diff[:3])

    def test_canaries_kept_apart(self):
        with self.assertRaises(records.RecordError):
            records.load(self.rec["p"], "port", *self.keys["o"])

    def test_seed_determinism(self):
        self.assertEqual(gen_cjson.generate(7, 20), gen_cjson.generate(7, 20))
        self.assertNotEqual(gen_cjson.generate(7, 20), gen_cjson.generate(8, 20))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(C and box.available(), "VMC_TEST_CJSON_DIR not set, or no bwrap")
class ReferencedDelete(unittest.TestCase):
    """The dev run's finding (seed 6451116174036508834, case 4363): a tree whose valuestring a reference shares must not
    be deleted (rule 3). Both orders: the reference made before and after a parsed tree."""

    def run_script(self, lines):
        t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):
            self.addCleanup(shutil.rmtree, t, True)
        (t / "private").mkdir()
        (t / "s.txt").write_text("\n".join(["C 0", *lines, "D"]) + "\n")
        c, b = canary.new_canary(), "b"
        o = engine.c_object(t / "w", C, [], t / "private")
        w = engine.build_worker(t / "w", "oracle", C, [o], c, b, t / "private")
        engine.run_worker(w, t / "s.txt", t / "w" / "r.jsonl", t / "private")
        return records.load(t / "w" / "r.jsonl", "oracle", c, b)[0][0]["steps"]

    def test_string_then_reference_then_delete(self):
        st = self.run_script(["S cJSON_CreateObject", "S cJSON_CreateString S" + b"H<".hex(),
                              "S cJSON_AddItemReferenceToArray H0 H1", "S cJSON_Delete H1"])
        self.assertEqual(st[3][1].get("skip"), "the tree is referenced")

    def test_parse_first_variant(self):
        st = self.run_script(["S cJSON_Parse S" + b'{"a":1}'.hex(), "S cJSON_CreateString S" + b"xyz".hex(),
                              "S cJSON_AddItemReferenceToObject H0 S6b H1", "S cJSON_Delete H1"])
        self.assertEqual(st[3][1].get("skip"), "the tree is referenced")
