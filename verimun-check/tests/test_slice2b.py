"""Slice 2b on the buyer's own C (needs VMC_TEST_CJSON_DIR; skipped without it), each with a must-see control:
  - the ASan pass on both sides: the same C gives no DIFFERENT; a port whose strdup allocates one byte short does;
  - the repeat (RD4-9): the same C twice gives no difference; a port whose GetArraySize depends on the clock does;
  - the allocator contract (O8): Print results freed with libc free pass on the C; a port whose Print returns a pointer
    inside its block (not the block's start) is reported;
  - escaping and skip lines (no C needed)."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, canary, engine, gen_cjson, records, report  # noqa: E402

C = os.environ.get("VMC_TEST_CJSON_DIR")
PLANTS = {
    "short": ("    length = strlen((const char*)string) + sizeof(\"\");\n    copy = (unsigned char*)hooks->allocate(length);",
              "    length = strlen((const char*)string) + sizeof(\"\");\n    copy = (unsigned char*)hooks->allocate(length > 1 ? length - 1 : length);"),
    "clock": ("CJSON_PUBLIC(int) cJSON_GetArraySize(const cJSON *array)\n{",
              "CJSON_PUBLIC(int) cJSON_GetArraySize(const cJSON *array)\n{\n    { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); if (array && ((ts.tv_nsec / 1000) & 1)) return -7; }"),
    "interior": ("CJSON_PUBLIC(char *) cJSON_PrintUnformatted(const cJSON *item)\n{\n    return (char*)print(item, false, &global_hooks);",
                 "CJSON_PUBLIC(char *) cJSON_PrintUnformatted(const cJSON *item)\n{\n    char *s = (char*)print(item, false, &global_hooks); return s && *s ? s + 1 : s;"),
}


@unittest.skipUnless(C and box.available(), "VMC_TEST_CJSON_DIR not set, or no bwrap")
class Slice2b(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):      # removed when the class ends, even after a failure in setUpClass
            cls.addClassCleanup(shutil.rmtree, cls.t, True)
        cls.priv = cls.t / "private"
        cls.priv.mkdir()
        for name in ("o", "h", *PLANTS):
            d = cls.t / name
            d.mkdir()
            shutil.copy(pathlib.Path(C) / "cJSON.h", d)
            src = (pathlib.Path(C) / "cJSON.c").read_text()
            if name in PLANTS:
                old, new = PLANTS[name]
                assert src.count(old) == 1, name
                src = src.replace(old, new)
                if name == "clock":
                    src = "#define _POSIX_C_SOURCE 199309L\n#include <time.h>\n" + src
            (d / "cJSON.c").write_text(src)
        cls.script = cls.t / "script.txt"
        cls.script.write_text(gen_cjson.generate(31337, 150))
        cls.o8 = cls.t / "o8.txt"
        cls.o8.write_text(engine.o8_script())

    def build(self, name, side, asan=False):
        c, b = canary.new_canary(), canary.sha256_file(self.t / name / "cJSON.c")
        w = engine.build_worker(self.t / f"w_{name}_{side}_{int(asan)}", side, self.t / name, [self.t / name / "cJSON.c"],
                                c, b, self.priv, asan=asan)
        return w, (c, b)

    def run_load(self, w, keys, side, script, tag, asan=False):
        out = pathlib.Path(w).parent / f"rec_{tag}.jsonl"
        env = {"ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1"} if asan else {}
        r = engine.run_worker_env(w, script, out, self.priv, env)
        self.assertEqual(r["outcome"], "returned", r)
        return records.load(out, side, *keys)[0]

    def test_asan_both_sides(self):
        wo, ko = self.build("o", "oracle", asan=True)
        o = self.run_load(wo, ko, "oracle", self.script, "a", asan=True)
        wh, kh = self.build("h", "port", asan=True)
        h = self.run_load(wh, kh, "port", self.script, "a", asan=True)
        self.assertEqual([v for v in engine.asan_outcomes(o, h).values() if v[0] == records.DIFFERENT], [])
        ws, ks = self.build("short", "port", asan=True)
        s = self.run_load(ws, ks, "port", self.script, "a", asan=True)
        self.assertTrue([v for v in engine.asan_outcomes(o, s).values() if v[0] == records.DIFFERENT],
                        "the one-byte-short strdup was not reported by the ASan pass")

    def test_repeat(self):
        wh, kh = self.build("h", "port")
        a, b = self.run_load(wh, kh, "port", self.script, "r1"), self.run_load(wh, kh, "port", self.script, "r2")
        self.assertEqual(engine.repeat_differences(a, b), [])
        wa, ka = self.build("clock", "port")
        found = False
        for k in range(3):      # clock-dependent: two runs differ with near certainty
            a, b = self.run_load(wa, ka, "port", self.script, f"a{k}a"), self.run_load(wa, ka, "port", self.script, f"a{k}b")
            if engine.repeat_differences(a, b):
                found = True
                break
        self.assertTrue(found, "the clock-dependent GetArraySize was not seen by the repeat")

    def test_o8_contract(self):
        wo, ko = self.build("o", "oracle", asan=True)
        o = self.run_load(wo, ko, "oracle", self.o8, "o8", asan=True)
        self.assertTrue(all(e.get("outcome") == "returned" for e in o.values()))
        wi, ki = self.build("interior", "port", asan=True)
        p = self.run_load(wi, ki, "port", self.o8, "o8", asan=True)
        self.assertTrue([v for v in engine.asan_outcomes(o, p).values() if v[0] == records.DIFFERENT],
                        "freeing an interior pointer with libc free was not reported")


class Text(unittest.TestCase):
    def test_esc(self):
        self.assertEqual(report.esc(b"a\\b\x00\xff"), "a\\\\b\\x00\\xff")
        self.assertTrue(report.esc(b"x" * 500).endswith("...(500 bytes)"))
        r = report.result_line(fails=[], claimed=["f"], first_divergence=("f", b"\n\x1b[2J" + b"y" * 400), c_path="c",
                               c_sha256="s", cases=1, exercised=1, kept=[], seeds=[1], tested_build="t", coverage="c", mode="m")
        self.assertNotIn("\n", r)
        self.assertNotIn("\x1b", r)

    def test_skip_lines(self):
        self.assertEqual(report.skip_lines({("f", "x"): 2, ("g", "y"): 5})[0], "skipped      5  g: y")


if __name__ == "__main__":
    unittest.main()
