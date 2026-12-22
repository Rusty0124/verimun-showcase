"""The stb_image driver (DRAFT, not frozen), built against the C (driver/stb/stb_impl.c: the rule's section 2 build).
With VMC_TEST_STB_DIR (the pinned stb directory: stb_image.h and tests/pngsuite) and clang; each test's temp dir is
removed after it:
  - the same PNG through memory, callbacks (no read limit), filename and FILE* gives the same x, y, comp and pixel
    digest, with live_blocks 0 at the end;
  - the FILE* form records the position after the call; the callback form records its traffic;
  - the C's own callback quirk is observed, not hidden: with short reads the format test cannot rewind (stb_image.h
    stbi__rewind, :886-892), so the load fails;
  - a zlib stream decodes to the bytes Python's zlib gives (digest and length); the _buffer form one byte short keeps
    its guard bytes;
  - a failed load records the failure reason, and stbi_failure_reason returns the same string;
  - VMC_DUMP (the re-run for the first differing pixel) writes each digested buffer whole, matching its sha256;
  - the pattern build (-DVMC_PATTERN, -ftrivial-auto-var-init=pattern) decodes a valid PNG to the same pixels;
  - the negative controls: a malformed line, bad hex, an unknown function, a wrong arity, req_comp 5 and a case out of
    order each stop the worker with exit 4 and no records file.
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import records  # noqa: E402

STB = os.environ.get("VMC_TEST_STB_DIR")
HERE = pathlib.Path(__file__).resolve().parents[1] / "driver" / "stb"


def B(b):
    return f"B{len(b)}:{b.hex() or '-'}"


@unittest.skipUnless(STB and shutil.which("clang"), "VMC_TEST_STB_DIR (the pinned stb dir) and clang needed")
class StbDriver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stb-"))
        cls.addClassCleanup(shutil.rmtree, cls.d, True)
        inc = f"-I{STB}"
        subprocess.run(["clang", "-std=gnu11", "-O2", "-fwrapv", "-ftrivial-auto-var-init=zero", inc, "-c",
                        str(HERE / "stb_impl.c"), "-o", str(cls.d / "impl.o")], check=True)
        cls.w = cls.d / "worker"
        subprocess.run(["clang", "-std=gnu11", "-O1", "-g", inc, '-DVMC_CANARY="aa"', '-DVMC_BUILD="bb"',
                        '-DVMC_SIDE="oracle"', str(HERE / "driver.c"), str(cls.d / "impl.o"), "-lm", "-o", str(cls.w)],
                       check=True)
        cls.png = (pathlib.Path(STB) / "tests" / "pngsuite" / "primary" / "basn2c08.png").read_bytes()

    def run_script(self, text):
        s, r = self.d / "s.txt", self.d / "r.jsonl"
        r.unlink(missing_ok=True)
        s.write_text(text)
        p = subprocess.run([str(self.w), str(s), str(r)], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "TMPDIR": str(self.d)})
        return p, r

    def obs(self, text):
        p, r = self.run_script(text)
        self.assertEqual(p.returncode, 0, p.stderr)
        cases = records.load(r, "oracle", "aa", "bb")[0]
        return {i: [o for _, o in sorted(e["steps"].items())] for i, e in cases.items()}

    def test_entry_points_agree(self):
        b = B(self.png)
        c = self.obs(f"C 0\nS stbi_load_from_memory {b} I0\nS stbi_load_from_callbacks {b} I0 I0\n"
                     f"S stbi_load {b} I0\nS stbi_load_from_file {b} I0 I0\nS stbi_info_from_memory {b}\n")[0]
        keys = ("ret", "x", "y", "comp", "n", "h")
        first = {k: c[0][1][k] for k in keys}
        self.assertEqual((first["ret"], first["x"], first["y"], first["comp"]), (1, 32, 32, 3))
        for call, o in c[1:4]:
            self.assertEqual({k: o[k] for k in keys}, first, call)
        self.assertEqual(c[3][1]["pos"], len(self.png))
        self.assertEqual(c[1][1]["cb"][0] >= 1, True)
        self.assertEqual(c[4][1], {"ret": 1, "x": 32, "y": 32, "comp": 3})
        self.assertEqual(c[-1], ("<end>", {"live_blocks": 0, "alloc_null": 0}))      # rule r5: no NULL

    def test_callback_short_reads_are_the_c_s_own_answer(self):
        b = B(self.png)
        c = self.obs(f"C 0\nS stbi_load_from_callbacks {b} I0 I8\nS stbi_load_from_callbacks {b} I0 I200\n")[0]
        self.assertEqual(c[0][1]["ret"], 0)
        self.assertTrue(c[0][1]["fr"])
        self.assertEqual(c[1][1]["ret"], 1)

    def test_zlib(self):
        data = b"hello hello hello " * 50
        z = zlib.compress(data)
        c = self.obs(f"C 0\nS stbi_zlib_decode_malloc {B(z)}\nS stbi_zlib_decode_noheader_malloc {B(z[2:-4])}\n"
                     f"S stbi_zlib_decode_buffer O{len(data) - 1} {B(z)}\nS stbi_zlib_decode_buffer O{len(data)} {B(z)}\n")[0]
        want = hashlib.sha256(data).hexdigest()
        self.assertEqual((c[0][1]["ret"], c[0][1]["outlen"], c[0][1]["h"]), (1, len(data), want))
        self.assertEqual((c[1][1]["ret"], c[1][1]["h"]), (1, want))
        self.assertEqual((c[2][1]["ret"], c[2][1]["guard"]), (-1, "ok"))
        self.assertEqual((c[3][1]["ret"], c[3][1]["h"], c[3][1]["guard"]), (len(data), want, "ok"))

    def test_failure_reason(self):
        c = self.obs(f"C 0\nS stbi_load_from_memory {B(bytes.fromhex('deadbeef'))} I0\nS stbi_failure_reason\n")[0]
        self.assertEqual(c[0][1]["ret"], 0)
        self.assertEqual(bytes.fromhex(c[0][1]["fr"]), b"unknown image type")
        self.assertEqual(c[1][1]["fr"], c[0][1]["fr"])

    def test_dump_matches_digest(self):
        dd = self.d / "dump"
        dd.mkdir(exist_ok=True)
        s, r = self.d / "s.txt", self.d / "r.jsonl"
        s.write_text(f"C 3\nS stbi_load_from_memory {B(self.png)} I4\n")
        subprocess.run([str(self.w), str(s), str(r)], check=True, env={"PATH": "/usr/bin:/bin", "TMPDIR": str(self.d),
                                                                     "VMC_DUMP": str(dd)})
        o = records.load(r, "oracle", "aa", "bb")[0][3]["steps"][1][1]
        raw = (dd / "c3_s1.bin").read_bytes()
        self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()), (o["n"], o["h"]))
        self.assertEqual(o["n"], 32 * 32 * 4)

    def test_pattern_build_same_on_valid_png(self):
        inc = f"-I{STB}"
        subprocess.run(["clang", "-std=gnu11", "-O2", "-fwrapv", "-ftrivial-auto-var-init=pattern", "-DVMC_PATTERN", inc,
                        "-c", str(HERE / "stb_impl.c"), "-o", str(self.d / "implp.o")], check=True)
        wp = self.d / "worker_p"
        subprocess.run(["clang", "-std=gnu11", "-O1", inc, '-DVMC_CANARY="aa"', '-DVMC_BUILD="bb"', '-DVMC_SIDE="oracle"',
                        str(HERE / "driver.c"), str(self.d / "implp.o"), "-lm", "-o", str(wp)], check=True)
        s, r1, r2 = self.d / "s.txt", self.d / "r1.jsonl", self.d / "r2.jsonl"
        s.write_text(f"C 0\nS stbi_load_from_memory {B(self.png)} I0\n")
        env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(self.d)}
        subprocess.run([str(self.w), str(s), str(r1)], check=True, env=env)
        subprocess.run([str(wp), str(s), str(r2)], check=True, env=env)
        a, b = (records.load(x, "oracle", "aa", "bb")[0][0]["steps"] for x in (r1, r2))
        self.assertEqual(a, b)

    def test_bad_scripts_stop_before_any_record(self):
        good = f"C 0\nS stbi_info_from_memory {B(self.png)}\n"
        for bad in ("S stbi_load_from_memory B2:00 I0", "S stbi_load_from_memory B1:zz I0", "S stbi_nope B1:00",
                    "S stbi_load_from_memory B1:00", "S stbi_load_from_memory B1:00 I5", "C 0", "X 1", ""):
            p, r = self.run_script(good + bad + "\n")
            self.assertEqual(p.returncode, 4, bad)
            self.assertIn("is malformed", p.stderr, bad)
            self.assertFalse(r.exists(), bad)


if __name__ == "__main__":
    unittest.main()
