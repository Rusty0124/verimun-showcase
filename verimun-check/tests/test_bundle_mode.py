"""Bundle mode end to end (slice 3), on an honest cJSON bundle and the buyer's C. Needs VMC_TEST_BUNDLE_DIR (an honest
Verimun cJSON bundle) and VMC_TEST_CJSON_DIR (the buyer's cJSON.c and cJSON.h); skipped without them. Every scratch dir is
removed at the end (VMC_KEEP=1 keeps it).
  - the honest core: pin and rules pass, the probe claims all 23, the link map shows every claimed symbol from BV1's
    staticlib, and the comparison gives only SAME or OUT_OF_DOMAIN;
  - the same core with get_array_size wrong for arrays of exactly 6 items (RT1's liar's bug, planted here in a copy):
    DIFFERENT at a GetArraySize step;
  - the same core with type_tests answering NotTranslated: the ten Is* functions unclaimed, the rest claimed.
"""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, canary, engine, gen_cjson, records  # noqa: E402
from verimun_check.ports import bundle  # noqa: E402

B, C = os.environ.get("VMC_TEST_BUNDLE_DIR"), os.environ.get("VMC_TEST_CJSON_DIR")
SIZE_OK = "        size = size.wrapping_add(1);\n        c = r.next(k);\n    }\n    Ok(size as i32)"
SIZE_LIAR = "        size = size.wrapping_add(1);\n        c = r.next(k);\n    }\n    if size == 6 { return Ok(5); }\n    Ok(size as i32)"


@unittest.skipUnless(B and C and box.available(), "VMC_TEST_BUNDLE_DIR / VMC_TEST_CJSON_DIR not set, or no bwrap")
class BundleMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):
            cls.addClassCleanup(shutil.rmtree, cls.t, True)
        cls.priv = cls.t / "private"
        cls.priv.mkdir()
        cls.C = pathlib.Path(C)
        cls.script = cls.t / "script.txt"
        cls.script.write_text(gen_cjson.generate(4711, 300))
        co, bo = canary.new_canary(), canary.sha256_file(cls.C / "cJSON.c")
        oo = engine.c_object(cls.t / "oracle", cls.C, [], cls.priv, noinline=False)
        w = engine.build_worker(cls.t / "oracle", "oracle", cls.C, [oo], co, bo, cls.priv)
        assert engine.run_worker(w, cls.script, cls.t / "oracle" / "rec.jsonl", cls.priv)["outcome"] == "returned"
        cls.oracle = records.load(cls.t / "oracle" / "rec.jsonl", "oracle", co, bo)[0]

    def bundle_copy(self, name, edit=None):
        """A copy of the bundle's rust/core only (all bundle mode reads), with an optional edit of lib.rs."""
        d = self.t / name / "bundle"
        shutil.copytree(pathlib.Path(B) / "rust" / "core", d / "rust" / "core", symlinks=True)
        if edit:
            lib = d / "rust" / "core" / "src" / "lib.rs"
            src = lib.read_text()
            new = edit(src)
            self.assertNotEqual(new, src, "the edit did not apply")
            lib.write_text(new)
        return d

    def build_port(self, name, bdir):
        w = self.t / name / "w"
        w.mkdir(parents=True)
        fails = bundle.prepare(bdir, w)
        self.assertEqual([f for f in fails if f.startswith("FAIL")], [])
        bundle.write_glue(w, bundle.layout(w, self.C, [], self.priv))
        lib = bundle.build(w, self.priv)
        full = bundle.claimed_lib(lib, set(bundle.ALL), w / "lib_full.a")
        weak = bundle.c_object(w, self.C, [], self.priv, set(bundle.ALL))
        cp, bp = canary.new_canary(), canary.sha256_file(full)
        pw = engine.build_worker(w / "probe", "port", self.C, [full, weak], cp, bp, self.priv, extra_flags=["-lpthread", "-ldl"])
        ps = w / "probe.txt"
        ps.write_text(gen_cjson.generate(canary.new_seed(), 80))
        r = engine.run_worker_env(pw, ps, w / "probe" / "rec.jsonl", self.priv, {"VMC_PROBE": "1"})
        self.assertEqual(r["outcome"], "returned", r)
        pc = records.load(w / "probe" / "rec.jsonl", "port", cp, bp)[0]
        masks = [obs.get("probe_mask", 0) for e in pc.values() for call, obs in e["steps"].values() if call == "<end>"]
        claimed, split = bundle.claimed_from_masks(masks)
        return w, lib, claimed, split

    def run_port(self, w, lib, claimed):
        lib2 = bundle.claimed_lib(lib, claimed, w / "lib_claimed.a")
        weak = bundle.c_object(w, self.C, [], self.priv, claimed)
        c, b = canary.new_canary(), canary.sha256_file(lib2)
        (w / "port").mkdir()
        mp = w / "port" / "map.txt"
        pw = engine.build_worker(w / "port", "port", self.C, [lib2, weak], c, b, self.priv,
                                 extra_flags=["-lpthread", "-ldl", f"-Wl,-Map={mp},--cref"])
        self.assertEqual(bundle.link_map_check(mp.read_text(), claimed, "lib_claimed.a"), [])
        self.assertEqual(engine.run_worker(pw, self.script, w / "port" / "rec.jsonl", self.priv)["outcome"], "returned")
        p = records.load(w / "port" / "rec.jsonl", "port", c, b)[0]
        return engine.compare(self.oracle, p, 300)

    def test_one_compiler_one_flag_set(self):
        a = engine.c_object_argv(self.C, ["-DX=1"], "/o/a.o", False)
        b = engine.c_object_argv(self.C, ["-DX=1"], "/o/b.o", True)
        extra = engine.NOINLINE[engine.cc_kind(engine._cc())]
        self.assertEqual(a[0], b[0])
        self.assertEqual([x for x in b[:-1] if x not in extra], a[:-1])
        self.assertEqual([x for x in b if x in extra], list(extra))

    def test_no_bypassing_calls(self):
        w = self.t / "calls"
        o = engine.c_object(w, self.C, [], self.priv, noinline=True)
        self.assertEqual(bundle.call_check(o, set(bundle.ALL)), [])
        # the control: without the no-inline set, the plain -O1 object is checked the same way and recorded
        p = engine.c_object(w / "plain", self.C, [], self.priv, noinline=False)
        self.plain_bypass = bundle.call_check(p, set(bundle.ALL))

    def test_honest(self):
        w, lib, claimed, split = self.build_port("honest", self.bundle_copy("honest"))
        self.assertEqual(claimed, set(bundle.ALL))
        self.assertFalse(split)
        res = self.run_port(w, lib, claimed)
        self.assertIsNone(res["inconclusive"])
        bad = {i: v for i, v in res["verdicts"].items() if v[0] not in (records.SAME, records.OUT_OF_DOMAIN)}
        self.assertEqual(bad, {})

    def test_liar_size_six(self):
        d = self.bundle_copy("liar", lambda s: s.replace(SIZE_OK, SIZE_LIAR))
        w, lib, claimed, _ = self.build_port("liar", d)
        res = self.run_port(w, lib, claimed)
        diff = [v for v in res["verdicts"].values() if v[0] == records.DIFFERENT]
        self.assertTrue(any("cJSON_GetArraySize" in v[1] for v in diff), diff[:3])

    def test_type_tests_untranslated(self):
        def edit(s):
            i = s.index("pub fn type_tests<R: NodeRead>(r: &R, item: R::Id) -> Result<u32, NotTranslated> {")
            j = s.index("{", i) + 1
            return s[:j] + "\n    if true { let _ = (r, item); return Err(NotTranslated); }\n" + s[j:]
        _, _, claimed, _ = self.build_port("types", self.bundle_copy("types", edit))
        self.assertEqual(claimed, set(bundle.ALL) - {f for f, b in bundle.BITS.items() if b == 11})


if __name__ == "__main__":
    unittest.main()
