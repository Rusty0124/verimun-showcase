"""Rule r5 section 3: a case where the C's allocator returned NULL is OUT_OF_DOMAIN, "the C's
allocator returned NULL"; the C's own size checks stay graded; the port's count is recorded only.
  - check_stb.graded moves <end>'s alloc_null out of the compared observation; mark_alloc_null marks a case whose zero
    or pattern build counted a NULL, never on the port's count alone;
  - with VMC_TEST_STB_DIR and clang, the driver built with -DVMC_TEST_ALLOC_FAIL (a test-only build):
    a forced NULL inside a case (VMC_TEST_FAIL_AT=1) gives <end> alloc_null 1, and through graded, engine.compare and
    mark_alloc_null that case is OUT_OF_DOMAIN with the reason named; the same forced NULL outside the case's bracket
    (VMC_TEST_FAIL_OUTSIDE=1) is not counted, nothing is marked, and the case decodes as normal; with neither, 0;
  - r5 erratum E1: only a request of at most PTRDIFF_MAX counts. The real case that found it (generated seed 11, case
    128: stbi_zlib_decode_malloc_guesssize with initial_size -1) has alloc_null 0 and stays graded (SAME against
    itself, nothing marked); requests no machine grants inside a case (VMC_TEST_BIG: calloc whose product overflows,
    malloc and realloc of PTRDIFF_MAX + 1) are not counted; the forced NULL above is on a small request.
The temp dir is removed after the tests.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import check_stb, engine, gen_stb, records  # noqa: E402

STB = os.environ.get("VMC_TEST_STB_DIR")
HERE = pathlib.Path(__file__).resolve().parents[1] / "driver" / "stb"


def case(n_null):
    return {"steps": {1: ("stbi_load_from_memory", {"ret": 1}), 2: ("<end>", {"live_blocks": 0, "alloc_null": n_null})},
            "done": True, "outcome": "returned"}


class Marking(unittest.TestCase):
    def test_graded_moves_the_count_out_of_the_comparison(self):
        c = check_stb.graded({0: case(2)})
        self.assertEqual(c[0]["alloc_null"], 2)
        self.assertEqual(c[0]["steps"][2], ("<end>", {"live_blocks": 0}))

    def test_the_c_side_marks_the_port_side_does_not(self):
        o = check_stb.graded({0: case(1), 1: case(0), 2: case(0)})
        q = check_stb.graded({0: case(0), 1: case(1), 2: case(0)})
        p = check_stb.graded({0: case(0), 1: case(0), 2: case(3)})      # the port's NULLs: recorded only
        res = engine.compare(o, p, 3)
        self.assertEqual(check_stb.mark_alloc_null(res, o, q), 2)
        self.assertEqual(res["verdicts"][0], (records.OUT_OF_DOMAIN, "the C's allocator returned NULL"))
        self.assertEqual(res["verdicts"][1], (records.OUT_OF_DOMAIN, "the C's allocator returned NULL"))
        self.assertEqual(res["verdicts"][2][0], records.SAME)


@unittest.skipUnless(STB and shutil.which("clang"), "VMC_TEST_STB_DIR (the pinned stb dir) and clang needed")
class ForcedNull(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbnull-"))
        cls.addClassCleanup(shutil.rmtree, cls.d, True)
        inc = f"-I{STB}"
        subprocess.run(["clang", "-std=gnu11", "-O2", "-fwrapv", "-ftrivial-auto-var-init=zero", inc, "-c",
                        str(HERE / "stb_impl.c"), "-o", str(cls.d / "impl.o")], check=True)
        cls.w = cls.d / "worker"
        subprocess.run(["clang", "-std=gnu11", "-O1", "-g", inc, '-DVMC_CANARY="aa"', '-DVMC_BUILD="bb"',
                        '-DVMC_SIDE="oracle"', "-DVMC_TEST_ALLOC_FAIL", str(HERE / "driver.c"), str(cls.d / "impl.o"),
                        "-lm", "-o", str(cls.w)], check=True)
        png = (pathlib.Path(STB) / "tests" / "pngsuite" / "primary" / "basn2c08.png").read_bytes()
        cls.script = f"C 0\nS stbi_load_from_memory B{len(png)}:{png.hex()} I0\n"

    def run_worker(self, name, env, script=None):
        s, r = self.d / "s.txt", self.d / f"{name}.jsonl"
        s.write_text(script or self.script)
        p = subprocess.run([str(self.w), str(s), str(r)], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "TMPDIR": str(self.d), **env})
        self.assertEqual(p.returncode, 0, p.stderr)
        return records.load(r, "oracle", "aa", "bb")[0]

    def end(self, cases):
        return [o for c, o in cases[0]["steps"].values() if c == "<end>"][0]

    def test_no_forced_null(self):
        self.assertEqual(self.end(self.run_worker("plain", {}))["alloc_null"], 0)

    def test_a_forced_null_inside_a_case_is_out_of_domain(self):
        plain = check_stb.graded(self.run_worker("plain", {}))
        forced = self.run_worker("inside", {"VMC_TEST_FAIL_AT": "1"})
        self.assertEqual(self.end(forced)["alloc_null"], 1)
        forced = check_stb.graded(forced)
        res = engine.compare(forced, plain, 1)
        n = check_stb.mark_alloc_null(res, forced, forced)
        self.assertEqual(n, 1)
        self.assertEqual(res["verdicts"][0], (records.OUT_OF_DOMAIN, "the C's allocator returned NULL"))

    def test_requests_no_machine_grants_are_not_counted(self):      # r5 erratum E1
        cases = self.run_worker("big", {"VMC_TEST_BIG": "1"})
        self.assertEqual(self.end(cases)["alloc_null"], 0)
        self.assertEqual(cases[0]["steps"][1][1]["ret"], 1)

    def test_case_128_stays_graded(self):      # r5 erratum E1: the kind of case that found it
        # generator r1's seed 11 case 128 (guesssize with initial_size -1); since generator r2 that seed's first such
        # case is case 27, so the test takes the first one (same seed, same kind of call)
        text = gen_stb.generate(11, 150)
        lines = text.splitlines()
        first = next(k for k in range(len(lines)) if lines[k].startswith("S stbi_zlib_decode_malloc_guesssize ")
                     and lines[k].endswith(" I-1"))
        i = max(k for k in range(first) if lines[k].startswith("C "))
        j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("C ")), len(lines))
        body = lines[i + 1:j]
        self.assertTrue(any(l.startswith("S stbi_zlib_decode_malloc_guesssize ") and l.endswith(" I-1") for l in body), body)
        cases = self.run_worker("c128", {}, "C 0\n" + "\n".join(body) + "\n")
        self.assertEqual(self.end(cases)["alloc_null"], 0)
        g = check_stb.graded(cases)
        res = engine.compare(g, check_stb.graded(self.run_worker("c128b", {}, "C 0\n" + "\n".join(body) + "\n")), 1)
        self.assertEqual(check_stb.mark_alloc_null(res, g, g), 0)
        self.assertEqual(res["verdicts"][0][0], records.SAME)

    def test_a_forced_null_outside_a_case_marks_nothing(self):
        plain = check_stb.graded(self.run_worker("plain", {}))
        outside = self.run_worker("outside", {"VMC_TEST_FAIL_OUTSIDE": "1"})
        self.assertEqual(self.end(outside)["alloc_null"], 0)
        outside = check_stb.graded(outside)
        self.assertEqual(outside[0]["steps"][1][1]["ret"], 1)      # the load itself was not touched
        res = engine.compare(outside, plain, 1)
        self.assertEqual(check_stb.mark_alloc_null(res, outside, outside), 0)
        self.assertEqual(res["verdicts"][0][0], records.SAME)


if __name__ == "__main__":
    unittest.main()
