"""Pre-audit A04: runner.run keeps only the last 1 MiB of stderr (and of a worker's stdout, given stdout_cap), in
memory and on disk, and never reads the whole output back. Small output is kept byte for byte, so an honest run's
outcome and files do not change. Each test removes its own scratch dir.
  - 5 MiB to stderr: the file holds a first line naming the dropped bytes, then the last 1 MiB; outcome returned;
  - a sanitizer mark after 5 MiB of noise is still found (it is in the tail);
  - a few bytes to stderr and stdout: the files hold exactly them;
  - stdout without a cap: 3 MiB kept whole; with stdout_cap: the last 1 MiB;
  - a timeout with a child still holding the pipes: the group is killed and run returns.
"""
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import runner  # noqa: E402

MIB = 1 << 20


class RunnerCap(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.o, self.e = self.d / "o", self.d / "e"

    def py(self, code, **kw):
        return runner.run([sys.executable, "-I", "-c", code], 60, self.o, self.e, **kw)

    def test_stderr_flood_keeps_tail(self):
        r = self.py("import sys; w = sys.stderr.buffer.write\nfor i in range(5): w(bytes([65 + i]) * (1 << 20))")
        self.assertEqual(r["outcome"], "returned")
        data = self.e.read_bytes()
        first, rest = data.split(b"\n", 1)
        self.assertEqual(first, b"[verimun-check: the first %d bytes of this output were dropped; the last %d are kept]"
                         % (4 * MIB, MIB))
        self.assertEqual(rest, b"E" * MIB)

    def test_sanitizer_mark_after_flood(self):
        r = self.py("import sys; w = sys.stderr.buffer.write; w(b'x' * (5 << 20)); w(b'ERROR: AddressSanitizer: y\\n')")
        self.assertEqual(r["outcome"], "sanitizer")

    def test_small_output_unchanged(self):
        r = self.py("import sys; sys.stdout.write('out\\n'); sys.stderr.write('err\\n')", stdout_cap=runner.TAIL)
        self.assertEqual(r["outcome"], "returned")
        self.assertEqual(self.o.read_bytes(), b"out\n")
        self.assertEqual(self.e.read_bytes(), b"err\n")

    def test_stdout_uncapped_by_default(self):
        self.py("import sys; sys.stdout.buffer.write(b'z' * (3 << 20))")
        self.assertEqual(self.o.stat().st_size, 3 * MIB)

    def test_stdout_cap(self):
        self.py("import sys; sys.stdout.buffer.write(b'a' * (2 << 20) + b'b' * (1 << 20))", stdout_cap=runner.TAIL)
        first, rest = self.o.read_bytes().split(b"\n", 1)
        self.assertIn(b"the first %d bytes" % (2 * MIB), first)
        self.assertEqual(rest, b"b" * MIB)

    def test_timeout_with_child_holding_pipes(self):
        r = runner.run(["sh", "-c", "sleep 100 & echo started >&2; sleep 100"], 0.5, self.o, self.e)
        self.assertEqual(r["outcome"], "timed out")
        self.assertLess(r["wall"], 30)
        self.assertEqual(self.e.read_bytes(), b"started\n")


if __name__ == "__main__":
    unittest.main()
