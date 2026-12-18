"""BV1 amendment HF, HF-M1 (DECISIONS #229): the box drops every capability and runs its program under RT7-M1's
limits, fail-closed. Pure argv tests, then (with bwrap and prlimit) tests in real boxes; each temp dir is removed:
  - the argv: `bwrap --cap-drop ALL …`, then prlimit (under /usr) with LIM, `--`, the program; an ASan box has no --as;
  - erratum E1: the record cap's formula, the free-space pre-flight, and a worker record cut at a tiny cap is named;
  - limits_ready: True here; prlimit read back inside a box prints exactly RT7-M1's set, soft = hard; the ASan form
    has no AS limit; CapEff is 0;
  - fail-closed (must-fail): a prlimit first on PATH outside /usr makes limits_ready refuse and command() raise;
  - NPROC on a busy host: with this user over 448 tasks, a box still forks (the box's own user namespace);
  - must-fail, each a program that must end, not hang or harm the host:
    (a) a fork bomb stops at NPROC (forks fail inside the box);
    (b) a huge allocation fails at AS;
    (c) a write past FSIZE is cut off (SIGXFSZ or EFBIG);
    (d) a CPU spin is killed at CPU 600 s: the cheap form sets a lower limit inside the box (prlimit can only lower
        it), which shows the kill path without waiting 600 s.
  The build.rs forms of (a)-(c) belong where a seller's build.rs runs (libinjection's adapter build): they come when
  HF is brought into li-route-b. Bundle mode runs no seller build script and the core rules ban process, fs and thread.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box  # noqa: E402

ON = box.available() and box.prlimit_path() is not None
PY = "/usr/bin/python3"


class Argv(unittest.TestCase):
    def test_cap_drop_and_limits(self):
        if not box.prlimit_path():
            self.skipTest("no prlimit under /usr")
        a = box.command("/nonexistent-private", "/", ["/usr/bin/true"], {"PATH": "/usr/bin:/bin"})
        self.assertEqual(a[:3], ["bwrap", "--cap-drop", "ALL"])
        i = a.index(box.prlimit_path())
        self.assertEqual(tuple(a[i + 1:i + 1 + len(box.LIM)]), box.LIM)
        self.assertEqual(a[i + 1 + len(box.LIM):], ["--", "/usr/bin/true"])
        b = box.command("/nonexistent-private", "/", ["/usr/bin/true"], {"PATH": "/usr/bin:/bin"}, asan=True)
        self.assertNotIn("--as=26999472128", b)
        self.assertIn("--nproc=448", b)


@unittest.skipUnless(ON, "bwrap and prlimit under /usr needed")
class InTheBox(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-box-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.priv = self.d / "private"
        self.priv.mkdir()
        self.w = self.d / "w"
        self.w.mkdir()

    def run_box(self, code, asan=False, timeout=120):
        argv = box.command(self.priv, self.w, [PY, "-I", "-c", code], {"PATH": "/usr/bin:/bin"}, writable=[self.w],
                           asan=asan)
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)

    def test_limits_read_back_and_no_capabilities(self):
        ok, why = box.limits_ready(self.priv)
        self.assertTrue(ok, why)
        r = self.run_box("import subprocess;print(subprocess.run(['/usr/bin/prlimit','--raw','--noheadings',"
                         "'--output=RESOURCE,SOFT,HARD'],capture_output=True,text=True).stdout);"
                         "print([l for l in open('/proc/self/status') if l.startswith('CapEff')][0])")
        got = {l.split()[0]: l.split()[1:] for l in r.stdout.splitlines() if l.split() and l.split()[0] in box.LIM_WANT}
        self.assertEqual({k: v[0] for k, v in got.items()}, box.LIM_WANT)
        self.assertTrue(all(v[0] == v[1] for v in got.values()))
        self.assertIn("CapEff:\t0000000000000000", r.stdout)
        r2 = self.run_box("import subprocess;print(subprocess.run(['/usr/bin/prlimit','--raw','--noheadings',"
                          "'--output=RESOURCE,SOFT'],capture_output=True,text=True).stdout)", asan=True)
        asl = [l for l in r2.stdout.splitlines() if l.startswith("AS ")]
        self.assertEqual(asl, ["AS unlimited"])

    def test_fail_closed_on_a_prlimit_outside_usr(self):
        fake = self.d / "bin"
        fake.mkdir()
        (fake / "prlimit").write_text("#!/bin/sh\nexit 0\n")
        (fake / "prlimit").chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{fake}:{old}"
        try:
            ok, why = box.limits_ready(self.priv)
            self.assertFalse(ok)
            self.assertIn("not found under /usr", why)
            with self.assertRaises(box.BoxError):
                box.command(self.priv, "/", ["/usr/bin/true"], {"PATH": "/usr/bin:/bin"})
        finally:
            os.environ["PATH"] = old

    def test_forks_on_a_busy_host(self):
        n = box.user_tasks()
        if n is None or n <= 448:
            self.skipTest(f"this user has {n} tasks; the test needs more than 448")
        r = self.run_box("import subprocess;ps=[subprocess.Popen(['/usr/bin/true']) for _ in range(20)];"
                         "print(sum(p.wait()==0 for p in ps))")
        self.assertEqual(r.stdout.strip(), "20", r.stderr)

    def test_a_fork_bomb_stops_at_nproc(self):
        r = self.run_box("import os,time\nok=bad=0\nkids=[]\nfor _ in range(1000):\n"
                         "    try:\n        p=os.fork()\n    except OSError:\n        bad+=1; continue\n"
                         "    if p==0:\n        time.sleep(3); os._exit(0)\n    ok+=1; kids.append(p)\n"
                         "for p in kids: os.waitpid(p,0)\nprint(ok,bad)", timeout=180)
        ok, bad = map(int, r.stdout.split())
        self.assertLessEqual(ok, 448)
        self.assertGreater(bad, 0)

    def test_a_huge_allocation_fails(self):
        r = self.run_box("try:\n    b=bytearray(40<<30)\n    print('allocated')\nexcept MemoryError:\n    print('refused')")
        self.assertEqual(r.stdout.strip(), "refused", r.stderr[-300:])

    def test_a_write_past_fsize_is_cut_off(self):
        r = self.run_box("import signal\nsignal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
                         "f=open('big','wb')\ntry:\n    [f.write(b'x'*(1<<20)) for _ in range(200)]\n    f.flush()\n"
                         "    print('wrote')\nexcept OSError as e:\n    print('cut', e.errno)")
        self.assertTrue(r.stdout.startswith("cut"), r.stdout + r.stderr[-200:])
        self.assertLessEqual((self.w / "big").stat().st_size, 93827696)

    def test_record_cap_formula_and_preflight(self):
        self.assertEqual(box.record_cap("cjson", 3000, 318), 3_600_000_000)
        self.assertEqual(box.record_cap("cjson", 100, 318), 400_000_000)      # the corpus count can raise it
        self.assertEqual(box.record_cap("cjson", 0, 0), box.FSIZE)            # never below RT7-M1's FSIZE
        old = box.RECORD_CAP
        try:
            box.set_record_cap(10**15)
            ok, free, need = box.space_ok(self.w)
            self.assertFalse(ok)
            self.assertEqual(need, 2 * 10**15 + 1_000_000_000)
            box.set_record_cap(1000)
            self.assertTrue(box.space_ok(self.w)[0])
        finally:
            box.set_record_cap(old)

    def test_a_worker_record_at_a_tiny_cap_is_named(self):
        old = box.RECORD_CAP
        try:
            box.set_record_cap(4096)
            ok, why = box.limits_ready(self.priv)
            self.assertTrue(ok, why)      # the worker set reads back FSIZE 4096
            argv = box.command(self.priv, self.w, [PY, "-I", "-c",
                               "import signal\nsignal.signal(signal.SIGXFSZ, signal.SIG_IGN)\nf=open('rec.jsonl','w')\n"
                               "try:\n    [f.write('{\"x\":1}\\n'*100) for _ in range(100)]\n    f.flush()\nexcept OSError:\n    pass"],
                               {"PATH": "/usr/bin:/bin"}, writable=[self.w], worker=True)
            subprocess.run(argv, capture_output=True, timeout=60)
            rec = self.w / "rec.jsonl"
            self.assertEqual(rec.stat().st_size, 4096)
            self.assertEqual(box.record_over_cap(rec), "record over the size cap (4096 bytes)")
            small = self.w / "small.jsonl"
            small.write_text("x\n")
            self.assertIsNone(box.record_over_cap(small))      # the control
        finally:
            box.set_record_cap(old)

    def test_a_cpu_spin_is_killed(self):
        r = self.run_box("import resource,os\nresource.setrlimit(resource.RLIMIT_CPU,(2,2))\n"
                         "while True: pass", timeout=60)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
