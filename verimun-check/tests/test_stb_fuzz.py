"""stb S-E (DRAFT): the pure-Python parts. No box, no clang.
  - payloads: only the target's own calls' payloads, deduplicated in order; an empty payload ("B0:-") kept once;
  - judge_script: one case per input with the target's calls, numbered from 1,040,000 (past the corpus's range, under the driver's 1 << 20), in
    the inputs' sorted order; nothing for no input;
  - the fuzz sources: stb_fuzz.c compares as a filter only (it never exits non-zero on a difference) and names no env
    variable but VMC_FUZZ_FLAGGED;
  - run_status (an operator ruling): completed only for libFuzzer's own ends with
    final stats (0 no earlier than its time; 1, 70, 71, 77 with their artifact); a signal (137 through bwrap, -9
    direct), the wall clock, another code, no final stats, an early 0 or a missing artifact is NOT COMPLETED;
  - a fake libFuzzer killed by SIGKILL, run for real (runner, then the box): NOT COMPLETED, "ended by signal 9";
  - the S-E box's CPU limit: run()'s box has --cpu=seconds+600 and every other box keeps 600, read back in a box;
  - run_all end to end with fake libFuzzers in the box (build, seeds and the shim stubbed): one killed by SIGKILL
    gives "S-E RUN: …: NOT COMPLETED" and "STB.7 FUZZ: FAIL", exit 1, and the judge still runs; two that end by
    themselves give STB.7 PASS;
  - the code-review fixes: #4, run()'s argv has -timeout=300, under CPU_OVER; #2, fuzz_target with fake libFuzzers in
    the box: a run that stops on a finding (exit 77 with its artifact) is restarted, seed + k, until the summed time is
    used, every segment logged; past the segment cap, a later segment killed, or a finding with no new artifact (an
    old one only), it is NOT COMPLETED."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, gen_stb, runner, stb_fuzz  # noqa: E402

ON = box.available() and box.prlimit_path() is not None
STATS = ("stat::number_of_executed_units: 7630524\nstat::average_exec_per_sec:     12675\n"
         "stat::new_units_added:          240\nstat::slowest_unit_time_sec:    0\nstat::peak_rss_mb:              720\n")


class Payloads(unittest.TestCase):
    def test_own_calls_only(self):
        a, z = gen_stb.B(b"\x89PNGx"), gen_stb.B(b"\x78\x9c")
        s = "\n".join(["C 0", f"S stbi_load_from_memory {a} I0", f"S stbi_info_from_memory {a}",
                       f"S stbi_zlib_decode_malloc {z}", "S stbi_failure_reason", f"S stbi_loadf_from_memory {z} I0",
                       f"S stbi_is_16_bit_from_memory {gen_stb.B(b'')}"]) + "\n"
        self.assertEqual(stb_fuzz.payloads(s, "png"), [b"\x89PNGx", b""])
        self.assertEqual(stb_fuzz.payloads(s, "zlib"), [b"\x78\x9c"])


class JudgeScript(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfuzz-"))
        self.addCleanup(shutil.rmtree, self.t, True)

    def test_cases(self):
        (self.t / "b.bin").write_bytes(b"\x01")
        (self.t / "a.bin").write_bytes(b"")
        s = stb_fuzz.judge_script([self.t / "b.bin", self.t / "a.bin"], "zlib")
        self.assertEqual(s, "C 1040000\nS stbi_zlib_decode_malloc B0:-\nS stbi_zlib_decode_noheader_malloc B0:-\n"
                            "C 1040001\nS stbi_zlib_decode_malloc B1:01\nS stbi_zlib_decode_noheader_malloc B1:01\n")
        self.assertEqual(stb_fuzz.judge_script([], "png"), "")


class Sources(unittest.TestCase):
    def test_filter_only(self):
        c = (stb_fuzz.FUZZ / "stb_fuzz.c").read_text()
        self.assertNotIn("abort()", c)
        self.assertNotIn("exit(", c)
        self.assertEqual(sorted(set(re.findall(r'getenv\("([A-Z_]+)"\)', c))), ["VMC_FUZZ_FLAGGED"])


class RunStatus(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfuzz-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.stats = STATS.replace("\\n", "\n")

    def st(self, exit, err, wall=1800.5, outcome="returned"):
        return stb_fuzz.run_status({"outcome": outcome, "exit": exit, "wall": wall}, err, self.t, 1800)

    def test_completed(self):
        self.assertEqual(self.st(0, "#1 INITED\n" + self.stats), (True, "exit 0, its time ran out; final stats present"))
        for code, art in ((1, "crash-ab"), (70, "timeout-ab"), (71, "oom-ab"), (77, "crash-cd")):
            (self.t / art).write_bytes(b"x")
            ok, why = self.st(code, self.stats, wall=12.0, outcome="sanitizer" if code == 1 else "returned")
            self.assertTrue(ok, (code, why))

    def test_not_completed(self):
        cases = [
            (dict(exit=137, err="#7630524 REDUCE cov: 165\n"), "ended by signal 9 (exit 137)"),   # the rehearsal's
            (dict(exit=137, err=self.stats), "ended by signal 9 (exit 137)"),
            (dict(exit=-9, err=""), "ended by signal 9 (exit -9)"),
            (dict(exit=-9, err=self.stats, outcome="timed out", wall=2400.0), "killed at the wall-clock limit"),
            (dict(exit=2, err=self.stats), "exit 2, not one of libFuzzer's own"),
            (dict(exit=0, err="#1 INITED\n"), "exit 0 with no final stats"),
            (dict(exit=0, err=self.stats, wall=600.2), "exit 0 after 600.2 s, under the 1800 s set"),
            (dict(exit=1, err=self.stats, wall=3.0), "exit 1 (ASan's report) with no crash-* artifact"),
            (dict(exit=70, err=self.stats, wall=3.0), "exit 70 (a timeout) with no timeout-* artifact"),
            (dict(exit=None, err=self.stats), "no exit code"),
        ]
        for kw, want in cases:
            ok, why = self.st(**kw)
            self.assertFalse(ok, kw)
            self.assertTrue(why.startswith(want), (kw, why))

    def test_an_artifact_older_than_the_segment(self):
        a = self.t / "crash-ab"
        a.write_bytes(b"x")
        os.utime(a, (1000, 1000))
        self.assertFalse(self.st_since(77, 2000.0)[0])
        self.assertTrue(self.st_since(77, 999.0)[0])

    def st_since(self, code, since):
        return stb_fuzz.run_status({"outcome": "returned", "exit": code, "wall": 3.0}, self.stats, self.t, 1800,
                                   since=since)

    def test_an_artifact_of_the_wrong_kind(self):
        (self.t / "slow-unit-ab").write_bytes(b"x")
        self.assertFalse(self.st(71, self.stats, wall=3.0)[0])


def fake_libfuzzer(d, body):
    """A stand-in for a libFuzzer binary: a /bin/sh script."""
    p = pathlib.Path(d) / "fake_fuzz"
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)
    return p


KILLED = "echo '#7630524 REDUCE cov: 165 ft: 733' >&2\nkill -9 $$\n"
SELF_END = "echo '#1 INITED' >&2\nsleep 1.2\nprintf '" + STATS + "' >&2\nexit 0\n"


class KilledFake(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfuzz-"))
        self.addCleanup(shutil.rmtree, self.t, True)

    def test_direct(self):
        f = fake_libfuzzer(self.t, KILLED)
        r = runner.run([str(f)], 60, self.t / "o", self.t / "e")
        self.assertEqual((r["outcome"], r["exit"]), ("crashed", -9))
        ok, why = stb_fuzz.run_status(r, (self.t / "e").read_text(), self.t, 1)
        self.assertEqual((ok, why), (False, "ended by signal 9 (exit -9)"))

    @unittest.skipUnless(ON, "bwrap and prlimit under /usr needed")
    def test_in_the_box_through_run(self):
        f = fake_libfuzzer(self.t, KILLED)
        (self.t / "seeds").mkdir()
        (self.t / "private").mkdir()
        r = stb_fuzz.run(f, self.t / "seeds", self.t / "flagged", self.t / "private", 64, 1, 1)
        self.assertEqual((r["outcome"], r["exit"]), ("crashed", 137))
        ok, why = stb_fuzz.run_status(r, (self.t / "flagged" / "fuzz.0.err").read_text(), self.t / "flagged", 1)
        self.assertEqual((ok, why), (False, "ended by signal 9 (exit 137)"))


ARGS = ('for a in "$@"; do case "$a" in -artifact_prefix=*) P="${a#-artifact_prefix=}";; '
        '-seed=*) S="${a#-seed=}";; esac; done\n')
FINDING = ARGS + ("echo '#1 INITED' >&2\nsleep 0.3\necho x > \"${P}crash-$(date +%s%N)\"\nprintf '" + STATS
                  + "' >&2\nexit 77\n")
FINDING_NO_ART = ARGS + "echo '#1 INITED' >&2\nsleep 0.3\nprintf '" + STATS + "' >&2\nexit 77\n"
# segment 0 finds (seed 7); segment 1 (seed 8) is killed
FIND_THEN_KILLED = ARGS + ('if [ "$S" = 8 ]; then kill -9 $$; fi\n' + FINDING[len(ARGS):])


@unittest.skipUnless(ON, "bwrap and prlimit under /usr needed")
class Segments(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfuzz-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        (self.t / "seeds").mkdir()
        (self.t / "private").mkdir()

    def go(self, body, seconds=2, cap=stb_fuzz.MAX_SEGMENTS):
        f = fake_libfuzzer(self.t, body)
        lines = []
        ok, why = stb_fuzz.fuzz_target("png", f, self.t / "seeds", self.t / "flagged", self.t / "private", 64, seconds,
                                       7, log=lines.append, max_segments=cap)
        return ok, why, lines

    def test_a_finding_is_restarted_until_the_time_is_used(self):
        ok, why, lines = self.go(FINDING)
        self.assertTrue(ok, (why, lines))
        segs = [l for l in lines if l.startswith("S-E png segment ")]
        self.assertGreaterEqual(len(segs), 4, lines)
        for k, l in enumerate(segs):
            self.assertIn(f"segment {k}: libFuzzer seed {7 + k}, ", l)
            self.assertIn("exit 77", l)
            self.assertIn("ended by itself — exit 77, a deadly signal it caught", l)
        used = float(re.search(r"segment\(s\), ([\d.]+) s fuzzed of 2 s", why).group(1))
        self.assertGreaterEqual(used, 2)
        arts = [p for p in (self.t / "flagged").iterdir() if p.name.startswith("crash-")]
        self.assertEqual(len(arts), len(segs))      # every segment's artifact kept, for the judge
        self.assertTrue(all((self.t / "flagged" / f"fuzz.{k}.err").is_file() for k in range(len(segs))))

    def test_the_segment_cap(self):
        ok, why, _ = self.go(FINDING, cap=2)
        self.assertFalse(ok)
        self.assertTrue(why.startswith("the cap of 2 segments reached with "), why)

    def test_a_later_segment_killed(self):
        ok, why, lines = self.go(FIND_THEN_KILLED)
        self.assertFalse(ok)
        self.assertTrue(why.startswith("segment 1: ended by signal 9 (exit 137) ("), why)

    def test_a_finding_with_no_artifact(self):
        ok, why, _ = self.go(FINDING_NO_ART)
        self.assertFalse(ok)
        self.assertTrue(why.startswith("segment 0: exit 77 (a deadly signal it caught) with no crash-* artifact"), why)


class CpuLimit(unittest.TestCase):
    def test_argv(self):
        if not box.prlimit_path():
            self.skipTest("no prlimit under /usr")
        a = box.command("/nonexistent-private", "/", ["/usr/bin/true"], {"PATH": "/usr/bin:/bin"}, asan=True,
                        cpu=1800 + stb_fuzz.CPU_OVER)
        self.assertIn("--cpu=2400", a)
        self.assertNotIn("--cpu=600", a)
        for kw in ({}, {"asan": True}, {"worker": True}):
            b = box.command("/nonexistent-private", "/", ["/usr/bin/true"], {"PATH": "/usr/bin:/bin"}, **kw)
            self.assertIn("--cpu=600", b)
            self.assertEqual(sum(x.startswith("--cpu=") for x in b), 1)
        self.assertEqual(box.limits_for(asan=True, cpu=2400), [x if x != "--cpu=600" else "--cpu=2400"
                                                              for x in box.LIM_NOAS])

    def test_timeout_under_cpu_over(self):
        seen = {}

        def fake_command(private, cwd, argv, *a, **kw):
            seen["argv"] = argv
            return ["/usr/bin/true"]
        t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfuzz-"))
        self.addCleanup(shutil.rmtree, t, True)
        with mock.patch.object(stb_fuzz.box, "command", fake_command), \
                mock.patch.object(stb_fuzz.runner, "run", lambda *a, **k: {}):
            stb_fuzz.run(t / "bin", t / "seeds", t / "flagged", t / "private", 64, 1800, 1)
        self.assertIn("-timeout=300", seen["argv"])
        self.assertLess(stb_fuzz.TIMEOUT_S, stb_fuzz.CPU_OVER)

    def test_run_passes_seconds_plus_600(self):
        seen = {}

        def fake_command(*a, **kw):
            seen.update(kw)
            return ["/usr/bin/true"]
        t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfuzz-"))
        self.addCleanup(shutil.rmtree, t, True)
        with mock.patch.object(stb_fuzz.box, "command", fake_command), \
                mock.patch.object(stb_fuzz.runner, "run", lambda argv, timeout, *a, **k: {"timeout": timeout}):
            r = stb_fuzz.run(t / "bin", t / "seeds", t / "flagged", t / "private", 64, 1800, 1)
        self.assertEqual((seen["cpu"], seen["asan"], r["timeout"]), (2400, True, 2400))

    @unittest.skipUnless(ON, "bwrap and prlimit under /usr needed")
    def test_read_back_in_a_box(self):
        t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfuzz-"))
        self.addCleanup(shutil.rmtree, t, True)
        (t / "private").mkdir()

        def cpu(**kw):
            a = box.command(t / "private", "/", ["/usr/bin/prlimit", "--raw", "--noheadings", "--cpu",
                                                 "--output=SOFT,HARD"], {"PATH": "/usr/bin:/bin"}, asan=True, **kw)
            return subprocess.run(a, capture_output=True, text=True, timeout=60).stdout.split()
        self.assertEqual(cpu(cpu=2400), ["2400", "2400"])
        self.assertEqual(cpu(), ["600", "600"])


@unittest.skipUnless(ON, "bwrap and prlimit under /usr needed")
class RunAllGate(unittest.TestCase):
    """run_all with fake libFuzzers in the real box; the shim, the build, the seeds and the judge's check are stubbed."""
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbfuzz-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        (self.t / "bins").mkdir()

    def go(self, bodies):
        bins = {}
        for tname, body in bodies.items():
            d = self.t / "bins" / tname
            d.mkdir()
            bins[tname] = fake_libfuzzer(d, body)
        judged, lines = [], []

        def fake_judge(flagged, *a, **kw):
            judged.append(sorted(flagged))
            return 0

        def fake_seeds(dst, *a):
            pathlib.Path(dst).mkdir(parents=True)
            return 0
        with mock.patch.object(stb_fuzz.stb_shim, "prepare", lambda *a, **k: None), \
                mock.patch.object(stb_fuzz, "build", lambda *a: bins), \
                mock.patch.object(stb_fuzz, "seeds", fake_seeds), \
                mock.patch.object(stb_fuzz, "judge", fake_judge):
            rc = stb_fuzz.run_all("/c", "/corpus", "/core", "/sums", self.t / "work", 1, 64, log=lines.append,
                                  fuzz_seed=1)
        return rc, lines, judged

    def test_a_killed_run_fails_closed_and_is_still_judged(self):
        rc, lines, judged = self.go({"png": SELF_END, "zlib": KILLED})
        self.assertEqual(rc, 1)
        self.assertTrue(any(l.startswith("S-E RUN: png: completed — 1 segment(s), ") for l in lines), lines)
        self.assertIn("S-E RUN: zlib: NOT COMPLETED — segment 0: ended by signal 9 (exit 137) (0.0 of 1 s fuzzed "
                      "before it)", lines)
        self.assertEqual(judged, [["png", "zlib"]])
        self.assertTrue(lines[-1].startswith("STB.7 FUZZ: FAIL — libFuzzer's run did not complete: zlib (segment 0: "
                                             "ended by signal 9 (exit 137)"), lines[-1])

    def test_both_end_by_themselves(self):
        rc, lines, _ = self.go({"png": SELF_END, "zlib": SELF_END})
        self.assertEqual(rc, 0, lines)
        self.assertTrue(lines[-1].startswith("STB.7 FUZZ: PASS — both runs completed"), lines[-1])


if __name__ == "__main__":
    unittest.main()
