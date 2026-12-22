"""stb S-B: the sanitizer pass. Both sides are rebuilt with ASan and UBSan and re-run on the first seed's
script; a C-side report is OUT_OF_DOMAIN, named and counted on the pass's own line, never charged to the port; a port
report where the C returned is a named FAIL; the graded runs keep the plain C. With VMC_TEST_STB_DIR, clang and bwrap:
  - the C's own UB (a PNG whose first IDAT chunk has length 0: stb_image.h:5194 into :1683's memcpy with a NULL
    destination) is named from the driver's parent's line, `the C: 1 x …stb_image.h:1683… null pointer passed as
    argument 1…`, OUT_OF_DOMAIN in the pass, and no FAIL (the port side is the same C);
  - a planted port with a one-element heap overread after a successful stbi_load_from_memory (harmless in the plain
    build): the whole check's graded seed run is all SAME, and the pass gives `FAIL [S-B] …`, never a first divergence;
  - given port objects without a sanitizer build: `NOT RUN [S-B] … no sanitizer build of the port was given`;
  - the C's NULL for a request no machine grants (r5 erratum E1: zlib initial_size -1) is not a sanitizer report in
    the pass (ASan's allocator_may_return_null).
Temp dirs are removed after each test.
"""
import os
import pathlib
import shutil
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, check_stb  # noqa: E402

STB = os.environ.get("VMC_TEST_STB_DIR")
OVERREAD = ("   return stbi__load_and_postprocess_8bit(&s,x,y,comp,req_comp);\n}",
            "   stbi_uc *r_ = stbi__load_and_postprocess_8bit(&s,x,y,comp,req_comp);      // PLANTED: a heap overread\n"
            "   if (r_) { volatile stbi_uc z_ = r_[(size_t)*x * *y * (req_comp ? req_comp : *comp)]; (void)z_; }\n"
            "   return r_;\n}")


def chunk(t, d):
    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)


IDAT0 = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)) + chunk(b"IDAT", b"")
         + chunk(b"IDAT", zlib.compress(b"\x00\x7f")) + chunk(b"IEND", b""))


def B(b):
    return f"B{len(b)}:{b.hex()}"


@unittest.skipUnless(STB and __import__("shutil").which("clang") and box.available(), "VMC_TEST_STB_DIR, clang and bwrap needed")
class SanitizerPass(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbsan-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.png = (pathlib.Path(STB) / "tests" / "pngsuite" / "primary" / "basn2c08.png").read_bytes()

    def pass_on(self, script, pdir, port_san=None):
        w = self.d / "w"
        (w / "private").mkdir(parents=True)
        sd = w / "seed_7"
        sd.mkdir()
        (sd / "script.txt").write_text(script)
        n = script.count("\nC ") + script.startswith("C ")
        (sd / "timeouts.txt").write_text("".join(f"{i} 10.000\n" for i in range(n)))
        out, fails, not_run = [], [], []
        check_stb._san_pass(w, pathlib.Path(STB).resolve(), "c" * 64, pdir, port_san, 7, w / "private", out.append, fails,
                            not_run)
        return "\n".join(out), fails, not_run

    def test_the_cs_own_ub_is_named_and_out_of_domain(self):
        script = f"C 0\nS stbi_load_from_memory {B(IDAT0)} I0\nC 1\nS stbi_load_from_memory {B(self.png)} I0\n"
        log, fails, not_run = self.pass_on(script, pathlib.Path(STB).resolve())
        self.assertEqual((fails, not_run), ([], []), log)
        self.assertIn("OUT_OF_DOMAIN 1", log)
        self.assertIn("SAME 1", log)
        self.assertRegex(log, r"the C: 1 x \S*stb_image\.h:1683:\d+: runtime error: null pointer passed as argument 1")

    def test_a_port_only_report_is_a_named_fail_and_the_graded_run_misses_it(self):
        p = self.d / "planted"
        p.mkdir()
        t = (pathlib.Path(STB) / "stb_image.h").read_text()
        self.assertEqual(t.count(OVERREAD[0]), 2)      # stbi_load_from_memory (:1433) and stbi_load_from_callbacks (:1440) end the same way
        i = t.index("STBIDEF stbi_uc *stbi_load_from_memory(stbi_uc const *buffer")
        j = t.index(OVERREAD[0], i)
        (p / "stb_image.h").write_text(t[:j] + OVERREAD[1] + t[j + len(OVERREAD[0]):])
        out = []
        rc = check_stb.run(STB, [7], cases=40, port_c_dir=p, work=self.d / "run", log=out.append)
        res = [l for l in out if l.startswith("RESULT:")][0]
        self.assertEqual(rc, 1)
        self.assertFalse(res.startswith("RESULT: FAIL — first divergence"), res[:200])
        self.assertTrue([l for l in out if l.startswith("FAIL [S-B] the sanitizer pass, seed 7: ")], out[-6:])
        seed_line = [l for l in out if l.startswith("seed 7: ")][0]
        self.assertNotIn("DIFFERENT", seed_line)      # the plain graded run does not see it
        self.assertRegex("\n".join(out), r"the port: \d+ x .*AddressSanitizer: heap-buffer-overflow")

    def test_given_port_objects_without_a_sanitizer_build_is_not_run(self):
        log, fails, not_run = self.pass_on(f"C 0\nS stbi_load_from_memory {B(self.png)} I0\n", None, None)
        self.assertEqual(not_run, ["NOT RUN [S-B] the sanitizer pass: no sanitizer build of the port was given"])
        self.assertEqual(fails, [])

    def test_a_request_no_machine_grants_is_not_a_report(self):      # r5 erratum E1 stays graded in the pass too
        script = f"C 0\nS stbi_zlib_decode_malloc_guesssize {B(zlib.compress(b'abc'))} I-1\n"
        log, fails, not_run = self.pass_on(script, pathlib.Path(STB).resolve())
        self.assertEqual((fails, not_run), ([], []), log)
        self.assertIn("SAME 1", log)
        self.assertIn("the C's reports (OUT_OF_DOMAIN, not in HF-H3's share): 0", log)


if __name__ == "__main__":
    unittest.main()
