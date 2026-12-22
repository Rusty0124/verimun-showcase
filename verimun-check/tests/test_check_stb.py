"""The stb_image check (DRAFT, dev), end to end in the box, before any translation exists. With VMC_TEST_STB_DIR (the
pinned stb dir), clang and bwrap; each work dir is a temporary dir removed after the test:
  - the self-test: the pinned C on both sides, one seed of 150 zlib_png cases plus the 264-image corpus: RESULT PASS,
    with the corpus cases counted apart from the generated ones;
  - the negative control (the reviewer, 2026-12-16): a copy of the C with one planted line, the PNG average filter
    rounding up instead of down (`>>1` of `prior + left` becomes `(+1)>>1`). It must FAIL with a first divergence
    from the port side. That shows the check can fail before its PASS is trusted.
"""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, check_stb  # noqa: E402

STB = os.environ.get("VMC_TEST_STB_DIR")
SEED = 20261216
PLANT = ("cur[k] = STBI__BYTECAST(raw[k] + ((prior[k] + cur[k-filter_bytes])>>1));",
         "cur[k] = STBI__BYTECAST(raw[k] + ((prior[k] + cur[k-filter_bytes] + 1)>>1));      // PLANTED")


@unittest.skipUnless(STB and shutil.which("clang") and box.available(), "VMC_TEST_STB_DIR, clang and bwrap needed")
class CheckStb(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-chkstb-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def run_check(self, **kw):
        out = []
        rc = check_stb.run(STB, [SEED], cases=150, work=self.d / "w", log=out.append, **kw)
        res = [l for l in out if l.startswith("RESULT:")]
        self.assertEqual(len(res), 1, out[-6:])
        return rc, res[0], out

    def test_self_test_passes(self):
        rc, res, out = self.run_check(corpus_root=STB)
        self.assertEqual(rc, 0, out[-8:])
        self.assertTrue(res.startswith("RESULT: PASS"), res)
        self.assertIn("generated, ", res)
        self.assertIn("from the corpus)", res)
        self.assertTrue(any(l.startswith("corpus: 264 cases:") for l in out), out[-8:])

    def test_planted_c_fails(self):
        p = self.d / "planted"
        p.mkdir()
        t = (pathlib.Path(STB) / "stb_image.h").read_text()
        self.assertEqual(t.count(PLANT[0]), 1)
        (p / "stb_image.h").write_text(t.replace(PLANT[0], PLANT[1]))
        rc, res, out = self.run_check(port_c_dir=p)
        self.assertNotEqual(rc, 0)
        self.assertTrue(res.startswith("RESULT: FAIL"), res)
        self.assertIn("first divergence", res)
        self.assertTrue(any("DIFFERENT" in l for l in out if l.startswith("seed ")), out[-8:])


if __name__ == "__main__":
    unittest.main()
