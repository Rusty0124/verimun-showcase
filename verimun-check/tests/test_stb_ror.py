"""stb's run of record, the pure parts (no box):
  - stb_ror_criteria on a synthetic run dir: every step, control and criterion as specified gives PASSED; a known plant
    that PASSes gives NOT PASSED, "a control failed", whatever STB.1-11 say; an unexpected exit code alone gives NOT
    PASSED, "a step's exit code is not the expected one"; each control has its own line in the CONTROLS block;
  - stb_static's planted violations: a dependency, a build key, no forbid, include!, a build.rs, and an unsafe block
    with no SAFETY comment are each found."""
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import stb_ror_criteria as rc, stb_static  # noqa: E402

PASS_LINE = ("RESULT: PASS — the port matched your C (/x/c, sha256 " + "a" * 64 + "); 49325 cases (49061 generated, 264 "
             "from the corpus); 16 of 16 claimed functions exercised (…); seeds 1, 2; mode stb_image (dev); tested build: "
             "sha256 " + "b" * 64 + "; coverage not measured (dev check); graded against: N 2500; it does not cover x")


FUZZ_OK = ("S-E png: 886 seed inputs; libFuzzer returned exit 0; runs 9, 5/s, peak RSS 700 MB; wall 1800.4 s\n"
           "S-E RUN: png: completed — exit 0, its time ran out; final stats present\n"
           "S-E zlib: 285 seed inputs; libFuzzer returned exit 0; runs 9, 5/s, peak RSS 700 MB; wall 1800.3 s\n"
           "S-E RUN: zlib: completed — exit 0, its time ran out; final stats present\n"
           "S-E JUDGEMENT: png: PASS — 1 input(s)\nSTB.7 FUZZ: PASS — both runs completed …\n")


class Tmp(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbror-"))
        self.addCleanup(shutil.rmtree, self.t, True)

    def step(self, name, out, code, status=None):
        d = self.t / name
        d.mkdir(exist_ok=True)
        (d / "out.txt").write_text(out)
        (d / "rc.txt").write_text(f"{code}\n")
        if status is not None:
            (d / "status.txt").write_text(status + "\n")

    def good_run(self):
        self.step("make_inputs", "made\n", 0)
        self.step("honest", "Rust core coverage (S-C, the real core behind the shim): 1662/1826\n"
                            "sanitizer pass (ASan and UBSan, …): SAME 9909\n" + PASS_LINE + "\n", 0)
        self.step("plant_a", "RESULT: FAIL — first divergence in step 2 stbi_zlib_decode_noheader_buffer: obs.h on …\n", 1)
        self.step("plant_b", "RESULT: FAIL — first divergence in step 3 stbi_load_16_from_memory: obs.h on …\n", 1)
        self.step("plant_c", "RESULT: FAIL — first divergence in step 2: the port crashed before it (stbi_load_from_file)\n", 1)
        self.step("blind", "RESULT: FAIL — first divergence in step 1 stbi_load_from_memory: obs.h\n", 1, "applied")
        self.step("static", "STB.5 STATIC: PASS — …\n", 0)
        for t in rc.TESTS:
            self.step(t, "Ran 9 tests in 1.0s\n\nOK\n", 0)
        self.step("interop", "STB.6 INTEROP: PASS — 264 corpus files\n", 0)
        self.step("fuzz", FUZZ_OK, 0)
        self.step("sd", "100 of 1318 sampled mutants: survived 10 (10%), …\n", 0)
        self.step("stb9_stb10", "", 0, "copied: STB9_STB10.md, sha256 …")


class Criteria(Tmp):
    def test_passed(self):
        self.good_run()
        t = rc.table(self.t)
        self.assertEqual(t[-1].split(" — ")[0], "VERDICT: PASSED", t)
        ctl = t[t.index("CONTROLS") + 1:t.index("CRITERIA")]
        self.assertEqual(len(ctl), 3 + len(rc.TESTS))
        self.assertTrue(all(": PASSED: " in l for l in ctl), ctl)

    def test_a_control_that_passes_fails_the_run(self):
        self.good_run()
        self.step("plant_b", PASS_LINE + "\n", 0)
        t = rc.table(self.t)
        self.assertEqual(t[-1], "VERDICT: NOT PASSED — a control failed")
        self.assertIn("NOT PASSED", next(l for l in t if "T-S2 (b)" in l))

    def test_an_unexpected_exit_code(self):
        self.good_run()
        (self.t / "sd" / "rc.txt").write_text("1\n")
        t = rc.table(self.t)
        self.assertEqual(t[-1], "VERDICT: NOT PASSED — a step's exit code is not the expected one")
        self.assertIn("step sd: NOT as expected (exit 1, expected 0)", "\n".join(t))


    def stb7(self):
        return next(l for l in rc.table(self.t) if "STB.7 fuzzing" in l)

    def test_stb7_needs_both_runs_completed(self):
        self.good_run()
        self.assertIn("STB.7 fuzzing: PASSED", self.stb7())
        # the rehearsal's shape (c728682): both runs killed at 600 CPU s, no S-E RUN lines, yet "STB.7 FUZZ: PASS"
        self.step("fuzz", "S-E png: 886 seed inputs; libFuzzer crashed exit 137; runs ?, ?/s, peak RSS ? MB\n"
                          "S-E zlib: 285 seed inputs; libFuzzer crashed exit 137; runs ?, ?/s, peak RSS ? MB\n"
                          "S-E JUDGEMENT: png: PASS — 1 input(s); SAME 1; shim FAIL events 0\n"
                          "STB.7 FUZZ: PASS — every flagged and artifact input judged\n", 0)
        self.assertIn("STB.7 fuzzing: NOT PASSED: no S-E RUN line for png; no S-E RUN line for zlib", self.stb7())
        self.assertEqual(rc.table(self.t)[-1], "VERDICT: NOT PASSED — a criterion failed")
        # one target NOT COMPLETED, even with a PASS line
        self.step("fuzz", FUZZ_OK.replace("S-E RUN: zlib: completed — exit 0, its time ran out; final stats present",
                                          "S-E RUN: zlib: NOT COMPLETED — ended by signal 9 (exit 137)"), 0)
        self.assertIn("STB.7 fuzzing: NOT PASSED: S-E RUN: zlib: NOT COMPLETED — ended by signal 9", self.stb7())
        # one target's line missing
        self.step("fuzz", FUZZ_OK.replace("S-E RUN: png: completed — exit 0, its time ran out; final stats present\n",
                                          ""), 0)
        self.assertIn("STB.7 fuzzing: NOT PASSED: no S-E RUN line for png", self.stb7())


    def row(self, name):
        return next(l for l in rc.table(self.t) if l.strip().startswith(name))

    def test_stb1_refuses_a_budget_line(self):
        # a code-review fix: a PASS RESULT, then the after-the-run budget FAIL
        self.good_run()
        honest = (self.t / "honest" / "out.txt").read_text()
        self.step("honest", honest + "FAIL [budget] the check took 21.3 min, over the budget of 20 min\n", 0)
        self.assertIn("STB.1 the check, run of record: NOT PASSED: FAIL [budget]", self.row("STB.1"))

    def test_stb2_refuses_rd4_7_and_no_region(self):
        self.good_run()
        honest = (self.t / "honest" / "out.txt").read_text()
        self.step("honest", honest + "FAIL [RD4-7] no region measured\n", 0)
        self.assertIn("STB.2 coverage (S-C, the list): NOT PASSED: FAIL [RD4-7]", self.row("STB.2"))
        self.step("honest", honest.replace("1662/1826", "0/0"), 0)
        self.assertIn("NOT PASSED: no region measured", self.row("STB.2"))
        self.step("honest", honest, 0)
        self.assertIn("STB.2 coverage (S-C, the list): PASSED", self.row("STB.2"))

    BUDGET_FAIL = ("FAIL [budget] the budget of 20 min ran out\n"
                   "RESULT: FAIL — 1 named FAIL(s), 0 NOT RUN; your C (/x/c, sha256 " + "a" * 64 + "); 0 cases\n")

    def test_a_budget_only_fail_is_not_caught(self):
        # a code-review fix: a cut-off run's RESULT is FAIL through [budget] alone; no plant counts as caught by it
        self.good_run()
        self.step("blind", self.BUDGET_FAIL, 1, "applied")
        self.assertIn("STB.4 the blind plant: NOT PASSED", self.row("STB.4"))
        for n in ("a", "b", "c"):
            self.good_run()
            self.step(f"plant_{n}", self.BUDGET_FAIL, 1)
            self.assertIn("NOT PASSED", self.row(f"control T-S2 ({n})"))
            self.assertEqual(rc.table(self.t)[-1], "VERDICT: NOT PASSED — a control failed")

    def test_stb4_passes_on_a_port_crash(self):
        self.good_run()
        self.step("blind", "RESULT: FAIL — first divergence in step 2: the port crashed before it "
                           "(stbi_load_from_memory) on input seed 1 case 60\n", 1, "applied")
        self.assertIn("STB.4 the blind plant: PASSED", self.row("STB.4"))


class Static(Tmp):
    def core(self, lib, toml, extra=None):
        (self.t / "core" / "src").mkdir(parents=True)
        (self.t / "core" / "src" / "lib.rs").write_text(lib)
        (self.t / "core" / "Cargo.toml").write_text(toml)
        if extra:
            (self.t / "core" / extra).write_text("")
        return stb_static.core_findings(self.t)

    def test_clean(self):
        self.assertEqual(self.core("#![forbid(unsafe_code)]\nfn f() {}\n", "[package]\nname = \"x\"\n[dependencies]\n"), [])

    def test_violations(self):
        f = self.core("#![no_std]\ninclude!(\"x.rs\");\n#[path = \"y.rs\"]\nmod y;\n",
                      "[package]\nname = \"x\"\nbuild = \"build.rs\"\n[dependencies]\nlibc = \"1\"\n", "build.rs")
        text = "\n".join(f)
        for want in ("forbid(unsafe_code)", "include!", "#[path]", "dependency entry", "build script", "build.rs"):
            self.assertIn(want, text)

    def test_unsafe_without_safety(self):
        p = self.t / "lib.rs"
        p.write_text("fn a() {\n    // SAFETY: fine\n    unsafe { x() };\n}\nfn b() {\n    unsafe { y() };\n}\n")
        self.assertEqual(stb_static.shim_findings(p), ["the shim's lib.rs:6: an unsafe block with no // SAFETY: comment"])


if __name__ == "__main__":
    unittest.main()
