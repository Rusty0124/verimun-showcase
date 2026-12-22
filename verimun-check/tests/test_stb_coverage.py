"""stb S-C: coverage, against the stand-in (tests/fixtures/stb_standin: a fixture written fresh, not
a port; it tests the plumbing, and S-C's numbers come from the real port later). With VMC_TEST_STB_DIR, clang, cargo
and bwrap, two check runs (seed 7, 60 cases), each with the stand-in's Rust coverage:
  - an empty unreachable list: the region the generator never reaches (size_class's initial_size == 0 arm; rule r3
    §3 puts 0 outside the domain) is `FAIL [BV1.16] … lib.rs:19:9 in size_class`;
  - a list naming that region (exempt, its reason printed, no BV1.16 FAIL), an entry matching no region (`FAIL [S-C]
    an unreachable-list entry matches no region of the core`), and an entry for a region the cases reach (reported,
    not a FAIL);
  - in both: the C's coverage record c_coverage.json is written, with branch counts, and closures for some functions.
The temp dir is removed after the tests.
"""
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from verimun_check import box, check_stb  # noqa: E402

STB = os.environ.get("VMC_TEST_STB_DIR")
STANDIN = {"crate": str(HERE / "tests" / "fixtures" / "stb_standin"), "lib": "libstbstand_core.a",
           "wraps": ["stbi_zlib_decode_malloc_guesssize", "stbi_failure_reason"]}


@unittest.skipUnless(STB and shutil.which("clang") and shutil.which("cargo") and box.available(),
                     "VMC_TEST_STB_DIR, clang, cargo and bwrap needed")
class Coverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbcov-"))
        cls.addClassCleanup(shutil.rmtree, cls.d, True)
        (cls.d / "empty.tsv").write_text("# stb's unreachable list: none\n")
        (cls.d / "list.tsv").write_text(
            "# function\ttext\toccurrence\treason\n"
            "size_class\t1\t0\trule r3 §3: zlib initial_size 0 is outside the domain\n"
            "size_class\tno such text\t0\ta stale entry\n"
            "size_class\t2\t0\tlisted, but the cases reach it\n")
        cls.runs = {}
        for name in ("empty", "list"):
            out = []
            # seed 1: its first 60 cases hold guesssize with initial_size -1 and with a positive size (generator r3;
            # seed 7 held both under r1), so size_class's negative and positive arms are reached and the zero arm isn't
            rc = check_stb.run(STB, [1], cases=60, work=cls.d / name, log=out.append, port_cov=STANDIN,
                               unreachable=str(cls.d / f"{name}.tsv"))
            cls.runs[name] = (rc, out)

    def test_an_unreached_region_is_named(self):
        rc, out = self.runs["empty"]
        self.assertEqual(rc, 1)
        self.assertIn("FAIL [BV1.16] a core region no case reached and BV1's list does not name: lib.rs:19:9 in "
                      "size_class", out)

    def test_the_list_exempts_refuses_and_reports(self):
        rc, out = self.runs["list"]
        fails = [l for l in out if l.startswith("FAIL")]
        self.assertFalse([l for l in fails if l.startswith("FAIL [BV1.16]")], fails)
        self.assertTrue([l for l in out if l.startswith("core region uncovered, exempt by BV1's list: lib.rs:19:9")
                         and "rule r3" in l], out[-12:])
        self.assertIn("FAIL [S-C] an unreachable-list entry matches no region of the core: size_class: no such text #0",
                      fails)
        self.assertIn("unreachable-list entry for a region the cases now reach (reported, not a FAIL): size_class: 2 #0",
                      out)
        self.assertEqual(rc, 1)      # the stale entry's FAIL

    def test_the_c_coverage_record_is_written(self):
        for name in ("empty", "list"):
            rec = json.loads((self.d / name / "c_coverage.json").read_text())
            self.assertGreater(len(rec), 100, name)
            self.assertGreater(sum(v["branches"] for v in rec.values()), 0, name)
            self.assertGreater(sum(v["covered"] for v in rec.values()), 0, name)
            self.assertTrue(any(v["closure"] for v in rec.values()), name)
            self.assertTrue([l for l in self.runs[name][1] if l.startswith("C branch coverage of stb_image.h")], name)


if __name__ == "__main__":
    unittest.main()
