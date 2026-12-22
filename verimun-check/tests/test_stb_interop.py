"""stb STB.6 interop (DRAFT). Pure: compare() finds a missing file and the first differing byte; identical outputs
pass. With VMC_TEST_STB_CORE, VMC_TEST_STB_CORE_SUMS, VMC_TEST_STB_DIR, cargo, clang and bwrap: the real check over
the pinned corpus PASSes, and a one-byte change to one of the port's outputs is caught (the control)."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, stb_interop  # noqa: E402

CORE = os.environ.get("VMC_TEST_STB_CORE")
SUMS = os.environ.get("VMC_TEST_STB_CORE_SUMS")
STB = os.environ.get("VMC_TEST_STB_DIR")


class Tmp(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbinterop-"))
        self.addCleanup(shutil.rmtree, self.t, True)


class Compare(Tmp):
    def test_compare(self):
        a, b = self.t / "a", self.t / "b"
        a.mkdir(); b.mkdir()
        for i, (x, y) in enumerate(((b"same", b"same"), (b"abcd", b"abXd"))):
            (a / f"{i:06d}.out").write_bytes(x)
            (b / f"{i:06d}.out").write_bytes(y)
        (a / "000002.out").write_bytes(b"only in a")
        d = stb_interop.compare(a, b, 3)
        self.assertEqual([i for i, _ in d], [1, 2])
        self.assertIn("first difference at byte 2", d[0][1])
        self.assertEqual(stb_interop.compare(a, b, 1), [])


@unittest.skipUnless(CORE and SUMS and STB and shutil.which("cargo") and box.available(),
                     "VMC_TEST_STB_CORE, VMC_TEST_STB_CORE_SUMS, VMC_TEST_STB_DIR, cargo and bwrap needed")
class Real(Tmp):
    def test_pass_and_the_control(self):
        out = []
        rc = stb_interop.run(STB, STB, CORE, SUMS, self.t / "w", log=out.append)
        self.assertEqual(rc, 0, out)
        self.assertTrue(out[-1].startswith("STB.6 INTEROP: PASS — 264 corpus files"), out[-1])
        f = self.t / "w" / "out_port" / "000000.out"
        b = bytearray(f.read_bytes())
        b[0] ^= 1
        f.write_bytes(bytes(b))
        self.assertEqual(stb_interop.compare(self.t / "w" / "out_c", self.t / "w" / "out_port", 264)[0][0], 0)


if __name__ == "__main__":
    unittest.main()
