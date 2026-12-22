"""stb's floors (texts b r1 §b6; DRAFT). No box: every case here stops before any build.
  - floors_off names stb's floors, --core-sums among them; a numeric floor at 0 is off;
  - dev_run: --core-sums is required (ValueError; the CLI refuses it missing); --require-floors with a floor off is
    NOT RUN before any build; a lockfile sha256 that isn't the shim crate's is FAIL [stb-port] before any build;
  - _result: a would-be PASS with a floor off is NOT GRADED (exit 3), and the line names what it was graded against
    and stb's own does-not-cover clause; a FAIL stays a FAIL;
  - the does-not-cover wording: no proof/prove/proven/guarantee."""
import contextlib
import io
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import check_stb, cli, dev_common  # noqa: E402


class Tmp(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfloors-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.c = self.t / "c"
        self.c.mkdir()
        (self.c / "stb_image.h").write_text("/* never built here */\n")
        self.out = []

    def dev(self, **kw):
        args = dict(c_dir=self.c, seeds=[1], core_root=self.t / "core", core_sums=self.t / "sums", cases=1,
                    work=self.t / "w", log=self.out.append)
        args.update(kw)
        return check_stb.dev_run(**args)

    def nothing_built(self):
        self.assertFalse((self.t / "w").exists() and any(p.name != "private" for p in (self.t / "w").iterdir()))


class FloorsOff(unittest.TestCase):
    def test_names(self):
        off = dev_common.floors_off(check_stb.STB_FLOORS, {"n_min": 0, "budget_min": 5, "port_sums": None})
        self.assertIn("--core-sums (not given)", off)
        self.assertIn("--n-min (given as 0)", off)
        self.assertNotIn("--budget-min (not given)", off)


class DevGates(Tmp):
    def test_core_sums_required(self):
        with self.assertRaises(ValueError):
            self.dev(core_sums=None)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["stb-dev", "--c", str(self.c), "--core", str(self.t / "core"), "--seeds", "1"])

    def test_require_floors_is_not_run_before_any_build(self):
        rc = self.dev(require_floors=True)
        self.assertEqual(rc, 1)
        # report.result_line adds HF-H3's "no graded case" itself when nothing was graded
        self.assertTrue(self.out[-1].startswith("RESULT: FAIL — 1 named FAIL(s), 1 NOT RUN"), self.out[-1])
        self.assertTrue(any(l.startswith("NOT RUN [HF-H4] floors off under --require-floors") for l in self.out))
        self.nothing_built()

    def test_a_wrong_lockfile_is_a_fail_before_any_build(self):
        rc = self.dev(lock_sha256="0" * 64)
        self.assertEqual(rc, 1)
        self.assertTrue(any(l.startswith("FAIL [stb-port] the shim crate's Cargo.lock is not the pinned one")
                            for l in self.out), self.out)
        self.nothing_built()


class ShimEvents(Tmp):
    """Review findings B and C (2026-12-18): notpng counted per function, c_png by (C, port, function)."""

    def test_per_function_keys(self):
        err = self.t / "port.jsonl.err"
        err.write_text("vmc case 3 shim: notpng (stbi_load_from_memory)\n"
                       "vmc case 4 shim: notpng (stbi_load_from_file)\n"
                       "vmc case 5 shim: notpng (stbi_load_from_memory)\n"
                       "vmc case 6 shim: c_png1_port_failed (stbi_info_from_memory)\n"
                       "vmc case 7 shim: c_png0_port_notpng (stbi_info_from_memory)\n"
                       "vmc case 8 shim: FAIL the port read past the C's PNG step (stbi_info_from_callbacks)\n"
                       "an unrelated line\n")
        fails, counts = [], check_stb.collections.Counter()
        check_stb.shim_events(err, "seed 1", fails, counts)
        self.assertEqual(dict(counts), {"notpng (stbi_load_from_memory)": 2, "notpng (stbi_load_from_file)": 1,
                                        "c_png1_port_failed (stbi_info_from_memory)": 1,
                                        "c_png0_port_notpng (stbi_info_from_memory)": 1, "FAIL": 1})
        self.assertEqual(fails, ["FAIL [S-shim] the port read past the C's PNG step (stbi_info_from_callbacks) "
                                 "(seed 1 case 8)"])

    def test_the_shim_emits_them(self):
        from verimun_check.ports import stb_shim
        src = (stb_shim.SHIM / "src" / "lib.rs").read_text()
        self.assertEqual(src.count('event(&format!("notpng ({func})"));'), 3)
        self.assertEqual(src.count('event(&format!("c_png{c_png}_port_{port} ({func})"));'), 2)
        self.assertNotIn('"notpng {func}"', src)


class ExcludeGiven(unittest.TestCase):
    """Plan condition 4: S-C on the real core drops the given region's regions by its markers; a region straddling a
    marker line is reported for a FAIL."""

    def test_by_the_markers(self):
        from verimun_check.ports import stb_shim
        text = "".join(f"l{i}\n" for i in range(1, 4)) + stb_shim.GIVEN_BEGIN + "\nx\ny\n" + stb_shim.GIVEN_END + "\nz\nw\n"
        # BEGIN is line 4, END line 7
        counts = {("lib.rs", 2, 1, 2, 5): 1, ("lib.rs", 3, 1, 3, 5): 0, ("lib.rs", 5, 1, 6, 2): 0,
                  ("lib.rs", 4, 1, 7, 9): 3, ("lib.rs", 8, 1, 8, 3): 0, ("lib.rs", 6, 1, 9, 1): 1,
                  ("other.rs", 5, 1, 5, 2): 0}
        names = {k: "f" for k in counts}
        res = {"counts": counts, "names": names, "src_dir": "/nonexistent", "regions": len(counts), "covered": 0,
               "uncovered": [], "keys": []}
        real = check_stb.engine.region_keys
        check_stb.engine.region_keys = lambda unc, src, best, nm: [("f", str(u[1]), 0) for u in unc]
        try:
            out, n, straddle = check_stb.exclude_given(res, text)
        finally:
            check_stb.engine.region_keys = real
        self.assertEqual(n, 3)
        self.assertEqual(straddle, [("lib.rs", 6, 1, 9, 1)])
        self.assertEqual(sorted(out["counts"]), [("lib.rs", 2, 1, 2, 5), ("lib.rs", 3, 1, 3, 5), ("lib.rs", 8, 1, 8, 3),
                                                 ("other.rs", 5, 1, 5, 2)])
        self.assertEqual((out["regions"], out["covered"]), (4, 1))


class SameCompiler(Tmp):
    """The reviewer's ruling (2026-12-18): the C oracle's builds and the shim's c_fallback (plain and S-B) are built by
    the same compiler, engine._cc() (VMC_CC or cc), and the RESULT line names it with its version."""

    def test_one_compiler_for_the_c_and_the_fallback(self):
        from verimun_check import box, engine, runner
        from verimun_check.ports import stb_shim
        seen = []
        real_cmd, real_run = box.command, runner.run

        def cmd(priv, cwd, argv, env, **k):
            seen.append(list(argv))
            return ["true"]

        def run(argv, timeout, out, err, *a, **k):
            pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
            pathlib.Path(err).write_text("note: native-static-libs: -lc\n")
            return {"outcome": "returned", "exit": 0}

        w = self.t / "port"
        (w / "target" / "release").mkdir(parents=True)
        (w / "target" / "release" / stb_shim.LIB).write_text("x")
        for o in ("c_fallback.o", "c_fallback_san.o"):
            (w / o).write_text("x")
        (self.t / "o").mkdir()
        (self.t / "o" / "stb_impl.o").write_text("x")
        box.command, runner.run = cmd, run
        try:
            check_stb.c_impl(self.t / "o", self.c, self.t)
            stb_shim.build(w, self.c, self.t)
            stb_shim.build_san(w, self.c, self.t)
        finally:
            box.command, runner.run = real_cmd, real_run
        compilers = [a[0] for a in seen if a and a[0] != "cargo"]
        self.assertEqual(len(compilers), 3, seen)
        self.assertEqual(set(compilers), {engine._cc()})

    def test_the_result_names_the_compiler(self):
        from verimun_check import engine
        check_stb._result([], 1, 1, [1], "sha256 x", self.c, "s", self.out.append, exercised=1)
        self.assertIn(f"C compiler: {engine._cc()} (", self.out[-1])


class SanTimeouts(Tmp):
    """The reviewer's ruling (2026-12-18): S-B's per-case timeouts are 10x the plain seed's, for both sides."""

    def test_scaled(self):
        src = self.t / "timeouts.txt"
        src.write_text("0 1.000\n7 2.500\n\n")
        dst = check_stb.scale_timeouts(src, self.t / "timeouts_san.txt", check_stb.SAN_TIMEOUT_FACTOR)
        self.assertEqual(check_stb.SAN_TIMEOUT_FACTOR, 10)
        self.assertEqual(pathlib.Path(dst).read_text(), "0 10.000\n7 25.000\n")

    def test_the_pass_uses_them(self):
        src = (pathlib.Path(check_stb.__file__)).read_text()
        self.assertIn("timeouts=tf_san)", src)
        self.assertNotIn("SAN_ENV, timeouts=tf)", src)


class CovTimeouts(Tmp):
    """(an operator ruling, 2026-12-19): S-C's per-case timeouts are each seed's plain timeouts times
    COV_TIMEOUT_FACTOR (10), in the concatenated script's case numbers; the coverage builds run slower, and a killed
    case writes no profile."""

    def test_scaled_and_offset(self):
        w = self.t / "w"
        for s, script, tmo in ((5, "C 0\nS a\nC 1\nS b\n", "0 1.000\n1 2.500\n"), (9, "C 0\nS c\n", "0 0.333\n")):
            (w / f"seed_{s}").mkdir(parents=True)
            (w / f"seed_{s}" / "script.txt").write_text(script)
            (w / f"seed_{s}" / "timeouts.txt").write_text(tmo)
        (w / "private").mkdir()
        fails = []
        check_stb._coverage(w, self.c, "s", [5, 9], w / "private", self.out.append, fails, None, None)
        self.assertEqual(check_stb.COV_TIMEOUT_FACTOR, 10)
        self.assertEqual((w / "coverage_script.txt").read_text(), "C 0\nS a\nC 1\nS b\nC 2\nS c\n")
        self.assertEqual((w / "coverage_script_timeouts.txt").read_text(), "0 10.000\n1 25.000\n2 3.330\n")

    def test_the_plain_timeouts_are_unchanged(self):
        src = (pathlib.Path(check_stb.__file__)).read_text()
        self.assertIn("engine.timeouts_from(o, tf)", src)
        self.assertIn("timeouts=tf))", src)


class LeakRule(unittest.TestCase):
    """r5 erratum E2: after a call that failed on both sides with the same ret and reason, the port
    below the C in live_blocks is a recorded divergence, graded SAME; every other live_blocks difference stays
    DIFFERENT. records.compare_case (shared with cJSON's check) is unchanged."""

    def case(self, ret, fr, lb):
        steps = {1: ("stbi_load_16_from_memory", {"ret": ret, **({"fr": fr} if fr else {})}),
                 2: ("<end>", {"live_blocks": lb})}
        return {"steps": steps}

    def run_rule(self, c, p):
        from verimun_check import records
        o, q = {7: c}, {7: p}
        v = records.compare_case(o[7], q[7])
        res = {"verdicts": {7: v}, "inconclusive": None}
        return check_stb.leak_rule(res, o, q), res["verdicts"][7]

    def test_c_leaks_on_a_failure(self):
        out, (v, d) = self.run_rule(self.case(0, "6f75746f666d656d", 1), self.case(0, "6f75746f666d656d", 0))
        self.assertEqual(out, [(7, 1, 0)])
        self.assertEqual(v, "SAME")
        self.assertIn(check_stb.C_LEAK, d)

    def test_port_leaks_stays_different(self):
        out, (v, d) = self.run_rule(self.case(0, "6f75746f666d656d", 0), self.case(0, "6f75746f666d656d", 1))
        self.assertEqual((out, v), ([], "DIFFERENT"))

    def test_a_success_with_a_leak_difference_stays_different(self):
        out, (v, d) = self.run_rule(self.case(1, None, 1), self.case(1, None, 0))
        self.assertEqual((out, v), ([], "DIFFERENT"))

    def test_another_difference_is_untouched(self):
        out, (v, d) = self.run_rule(self.case(0, "6f75746f666d656d", 1), self.case(0, "626164", 0))
        self.assertEqual((out, v), ([], "DIFFERENT"))
        self.assertNotIn("<end>", d)

    def test_the_shared_compare_is_unchanged(self):
        from verimun_check import records
        v, d = records.compare_case(self.case(0, "6f75746f666d656d", 1), self.case(0, "6f75746f666d656d", 0))
        self.assertEqual((v, d), ("DIFFERENT", "step 2 <end>: obs.live_blocks"))
        src = pathlib.Path(records.__file__).read_text()
        self.assertNotIn("leak_rule", src)
        self.assertNotIn("C leak on an error path", src)


class Result(Tmp):
    def gate(self, not_graded):
        return {"gate": {"not_graded": not_graded, "against": "N 10; budget 5 min"}}

    def test_not_graded_and_the_clause(self):
        kept = check_stb.KEPT_C
        n = len(check_stb.CLAIMED) - len(kept)
        rc = check_stb._result([], 10, 10, [1], "sha256 x", self.c, "s", self.out.append, exercised=n, kept=kept,
                               dev=self.gate(["--c-sums (not given)"]))
        self.assertEqual(rc, 3)
        line = self.out[-1]
        self.assertTrue(line.startswith("RESULT: NOT GRADED"), line)
        self.assertIn("graded against: N 10; budget 5 min", line)
        self.assertIn(check_stb.STB_DOES_NOT_COVER[0], line)
        rc = check_stb._result(["FAIL [N] x"], 10, 10, [1], "sha256 x", self.c, "s", self.out.append, exercised=n,
                               kept=kept, dev=self.gate(["--c-sums (not given)"]))
        self.assertEqual(rc, 1)
        self.assertTrue(self.out[-1].startswith("RESULT: FAIL"))

    def test_wording(self):
        text = " ".join(check_stb.STB_DOES_NOT_COVER).lower()
        for w in ("proof", "prove", "guarantee"):
            self.assertNotIn(w, text)


if __name__ == "__main__":
    unittest.main()
