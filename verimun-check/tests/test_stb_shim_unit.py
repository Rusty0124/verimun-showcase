"""The stb shim's unit tests (the reviewer's seven, on design r1 d4bec55a…, with the reviewer's change: no test path in
the shim; the cases an honest core can't reach run on a patched copy of the pinned core, tests/fixtures/
stb_shim_patches/, each checked to keep the given region at its pin).

The program (tests/fixtures/stb_shim_unit.c) links the plain C (fuzz/stb/oracle.c, oc_*), the shim's c_fallback.o and
its staticlib, built through stb_shim.build in the box, and runs a sequence of ops on both sides in one process.
  1. c_png = 1 is never the answer (t1: info and is_16_bit Failed): the shim answers from the C's rest (0, "unknown
     image type" for info); the event is c_png1_port_failed (<fn>); the plain C answers 1 (the stated difference).
  2. the read-past FAIL (t2: info reads 4096 bytes more) over callbacks; the refill FAIL (the honest core: FF D8 and
     junk, read 1 byte at a time).
  3. a valid JPEG through info_from_callbacks, 1-byte reads: the C's answer, no FAIL.
  4. JPEG and TGA through info, 1-byte callbacks and memory: the C's answers.
  5. the flag merge (flip, unpremultiply, iphone; plain and _thread; set and reset) and the reason after six failing
     inputs: the C's answers, op by op.
  6. the NotPng guard (t6: load NotPng): a PNG through load_from_memory and _from_callbacks aborts with the signature
     FAIL; a TGA (the control) gets the C loader's answer.
  (a) Failed(None) leaves the C's reason as it was (ta: load Failed(None)): the reason the port leaves is the previous
     call's, not the C's, so check_stb's reason comparison shows it as DIFFERENT. (The pinned core has one
     Failed(None) outside the given region, :2886; this patch reaches the shim's handling of it.)
With VMC_TEST_STB_CORE, VMC_TEST_STB_CORE_SUMS, VMC_TEST_STB_DIR, cargo, clang and bwrap. Temp dirs are removed."""
import hashlib
import os
import pathlib
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, check_stb, engine, gen_stb, runner  # noqa: E402
from verimun_check.ports import stb_shim  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
PATCHES = HERE / "fixtures" / "stb_shim_patches"
UNIT = HERE / "fixtures" / "stb_shim_unit.c"
ORACLE = HERE.parent / "fuzz" / "stb" / "oracle.c"
CORE = os.environ.get("VMC_TEST_STB_CORE")
SUMS = os.environ.get("VMC_TEST_STB_CORE_SUMS")
STB = os.environ.get("VMC_TEST_STB_DIR")
ON = bool(CORE and SUMS and STB and shutil.which("cargo") and shutil.which("clang") and box.available())
ENV = {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"}


# ---- inputs, built here from the PNG, JPEG and TGA formats (no file from the pipeline)

def png(w, h, color, depth, seed=1, cgbi=False, idat=True, cut=None, extra=b"", noise=False):
    ch = {0: 1, 2: 3, 6: 4}[color] * depth // 8
    rnd = random.Random(seed)
    raw = b"".join(b"\x00" + (rnd.randbytes(w * ch) if noise else
                               bytes((seed * 31 + i * 7 + r * 13) & 0xFF for i in range(w * ch))) for r in range(h))
    if cgbi:
        co = zlib.compressobj(6, zlib.DEFLATED, -15)
        data = co.compress(raw) + co.flush()
    else:
        data = zlib.compress(raw, 6)
    if cut is not None:
        data = data[:cut]
    out = gen_stb.SIG
    if cgbi:
        out += gen_stb.chunk(b"CgBI", b"\x50\x00\x20\x06")
    out += gen_stb.chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, color, 0, 0, 0)) + extra
    if idat:
        out += gen_stb.chunk(b"IDAT", data)
    return out + gen_stb.chunk(b"IEND", b"")


def jpeg_header():      # SOI, SOF0: 8-bit, 16 x 16, one component (sampling 1x1, table 0): enough for info
    return b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x10\x00\x10\x01\x01\x11\x00"


def tga(bpp):
    kind = 3 if bpp == 8 else 2
    hdr = struct.pack("<BBBHHBHHHHBB", 0, 0, kind, 0, 0, 0, 0, 0, 2, 2, bpp, 0)
    return hdr + bytes(range(2 * 2 * bpp // 8))


INPUTS = {
    "rgba": png(3, 2, 6, 8),
    "big": png(64, 64, 6, 8, seed=7, noise=True),      # over 4096 bytes: the C's PNG header step reads its first buffer only
    "png16": png(2, 2, 0, 16),
    "cgbi": png(3, 2, 6, 8, cgbi=True),
    "jpeg": jpeg_header(),
    "jpegjunk": b"\xff\xd8" + bytes(((i * 37) % 254) + 1 if ((i * 37) % 254) + 1 != 0xFF else 1 for i in range(300)),
    "tga24": tga(24),
    "tga8": tga(8),
    "badsig": b"\x89PNX\r\n\x1a\n" + b"\x00" * 40,
    "badcrc": png(3, 2, 6, 8)[:-4] + b"\x00\x00\x00\x00",
    "unkcrit": png(3, 2, 6, 8, extra=gen_stb.chunk(b"ABCD", b"\x01\x02")),
    "truncidat": png(3, 2, 6, 8, cut=5),
    "noidat": png(3, 2, 6, 8, idat=False),
    "empty": b"",
    "short": b"\x89P",      # the dev run's case 3102: a 2-byte, short PNG signature
}


@unittest.skipUnless(ON, "VMC_TEST_STB_CORE, VMC_TEST_STB_CORE_SUMS, VMC_TEST_STB_DIR, cargo, clang and bwrap needed")
class ShimUnit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbunit-"))
        cls.ins = cls.t / "in"
        cls.ins.mkdir()
        for k, b in INPUTS.items():
            (cls.ins / k).write_bytes(b)
        cls.bins = {}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.t, True)

    def binary(self, patch=None):
        """The unit program over the pinned core, or over a copy with one fixture patch (its own sums written for the
        copy; prepare checks the given region's pin as always)."""
        key = patch or "plain"
        if key in self.bins:
            return self.bins[key]
        w = self.t / key
        priv = w / "private"
        priv.mkdir(parents=True)
        core, sums = CORE, SUMS
        if patch:
            core = w / "core_copy"
            shutil.copytree(CORE, core)
            p = subprocess.run(["patch", "-p1", "-s", "--no-backup-if-mismatch", "-i", str(PATCHES / f"{patch}.patch")],
                               cwd=core, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            sums = w / "copy_sums"
            sums.write_text("".join(f"{hashlib.sha256((core / r).read_bytes()).hexdigest()}  {r}\n"
                                    for r in stb_shim.CORE_FILES))
        stb_shim.prepare(core, sums, w / "build")
        (fallback, lib), libs = stb_shim.build(w / "build", STB, priv)
        cc = engine._cc()
        flags = ["-std=gnu11", "-O2", "-fwrapv", "-ftrivial-auto-var-init=zero", f"-I{check_stb.IMPL.parent}", f"-I{STB}"]
        out = w / "unit"
        for argv, name in (([cc, *flags, "-c", str(ORACLE), "-o", str(w / "oracle.o")], "oracle"),
                           ([cc, *flags, str(UNIT), str(w / "oracle.o"), str(fallback), str(lib), "-lm", *libs, "-o",
                             str(out)], "unit")):
            r = runner.run(box.command(priv, w, argv, ENV, writable=[w], readonly=[UNIT.parent, ORACLE.parent,
                                                                                   check_stb.IMPL.parent,
                                                                                   pathlib.Path(STB)]),
                           600, w / f"{name}.out", w / f"{name}.err")
            self.assertEqual((r["outcome"], r["exit"]), ("returned", 0), (w / f"{name}.err").read_text())
        self.bins[key] = (out, priv)
        return self.bins[key]

    def run_ops(self, ops, patch=None):
        """Returns (exit, the op lines {i: (op, C part, P part)}, stderr)."""
        b, priv = self.binary(patch)
        d = pathlib.Path(tempfile.mkdtemp(dir=self.t))
        args = [o.replace("=@", f"={self.ins}/") for o in ops]
        r = runner.run(box.command(priv, d, [str(b), *args], ENV, writable=[d], readonly=[b, self.ins]), 120,
                       d / "out", d / "err")
        lines = {}
        for line in (d / "out").read_text(errors="replace").splitlines():
            head, _, rest = line.partition(" C ")
            if " | P " in rest:
                c, p = rest.split(" | P ", 1)
                i, op = head.split(" ", 1)
                lines[int(i)] = (op, c.strip(), p.strip())
        return r.get("exit"), lines, (d / "err").read_text(errors="replace")

    def assert_same(self, lines, n):
        self.assertEqual(len(lines), n, lines)
        for i, (op, c, p) in sorted(lines.items()):
            self.assertEqual(c, p, f"op {i} {op}")

    # 1
    def test_1_c_png_is_never_the_answer(self):
        rc, lines, err = self.run_ops(["info=@rgba", "infocb:128=@rgba", "is16=@png16"], patch="t1_info_failed")
        self.assertEqual(rc, 0, err)
        self.assertEqual(lines[1][1].split()[:4], ["1", "3", "2", "4"])      # the plain C: 1 (the stated difference)
        self.assertEqual(lines[1][2].split()[0], "0")
        self.assertTrue(lines[1][2].endswith("unknown image type"), lines[1])
        self.assertEqual(lines[2][2].split()[0], "0")
        self.assertTrue(lines[2][2].endswith("unknown image type"), lines[2])
        self.assertEqual(lines[3][1].split()[0], "1")
        self.assertEqual(lines[3][2].split()[0], "0")
        for fn in ("stbi_info_from_memory", "stbi_info_from_callbacks", "stbi_is_16_bit_from_memory"):
            self.assertIn(f"vmc shim: c_png1_port_failed ({fn})", err)
        self.assertNotIn("vmc shim: FAIL", err)

    # 2
    def test_2a_read_past_fails(self):
        rc, _, err = self.run_ops(["infocb:128=@big"], patch="t2_info_extra_read")
        self.assertNotEqual(rc, 0)
        self.assertIn("vmc shim: FAIL the port read past the C's PNG step", err)

    def test_2b_refill_fails(self):
        rc, _, err = self.run_ops(["infocb:1=@jpegjunk"])
        self.assertNotEqual(rc, 0)
        self.assertIn("vmc shim: FAIL the C's JPEG probe refilled the buffer before PNG", err)

    # 3 and 4
    def test_3_4_jpeg_and_tga_through_info(self):
        rc, lines, err = self.run_ops(["infocb:1=@jpeg", "info=@jpeg", "infocb:1=@tga24", "info=@tga24",
                                       "infocb:1=@tga8", "info=@tga8"])
        self.assertEqual(rc, 0, err)
        self.assert_same(lines, 6)
        self.assertEqual(lines[1][1].split()[:4], ["1", "16", "16", "1"])
        # the TGA through memory: the C's answer is the TGA's; through 1-byte callbacks the C's own rewind (:886-892,
        # back to the start of a 1-byte first buffer) leaves the TGA probe the wrong bytes, and the port must match that
        self.assertEqual(lines[4][1].split()[:4], ["1", "2", "2", "3"])
        self.assertEqual(lines[6][1].split()[:4], ["1", "2", "2", "1"])
        self.assertNotIn("vmc shim: FAIL", err)

    # 5
    def test_5_flags_and_reasons(self):
        ops = ["load=@rgba", "set_flip_vertically_on_load:1", "load=@rgba", "loadcb:7=@rgba",
               "set_flip_vertically_on_load_thread:0", "load=@rgba", "set_flip_vertically_on_load:1", "load=@rgba",
               "set_flip_vertically_on_load_thread:1", "load=@rgba", "set_flip_vertically_on_load_thread:0",
               "load=@cgbi", "convert_iphone_png_to_rgb:1", "load=@cgbi", "set_unpremultiply_on_load:1", "load=@cgbi",
               "set_unpremultiply_on_load_thread:0", "load=@cgbi", "convert_iphone_png_to_rgb_thread:0", "load=@cgbi",
               "convert_iphone_png_to_rgb_thread:1", "loadcb:7=@cgbi", "convert_iphone_png_to_rgb:0",
               "set_unpremultiply_on_load:0", "load=@cgbi",
               "load=@badsig", "load=@badcrc", "load=@unkcrit", "load=@truncidat", "load=@noidat", "load=@empty",
               "info=@unkcrit", "info=@truncidat"]
        rc, lines, err = self.run_ops(ops)
        self.assertEqual(rc, 0, err)
        self.assert_same(lines, sum(1 for o in ops if "=" in o))
        self.assertNotIn("vmc shim: FAIL", err)

    # 6
    def test_6_the_notpng_guard(self):
        for op, fn in (("load=@rgba", "stbi_load_from_memory"), ("loadcb:7=@rgba", "stbi_load_from_callbacks")):
            rc, _, err = self.run_ops([op], patch="t6_load_notpng")
            self.assertNotEqual(rc, 0, op)
            self.assertIn(f"vmc shim: FAIL the port said NotPng on a PNG signature ({fn})", err)
        rc, lines, err = self.run_ops(["load=@tga24"], patch="t6_load_notpng")      # the control
        self.assertEqual(rc, 0, err)
        self.assert_same(lines, 1)
        self.assertNotIn("vmc shim: FAIL", err)

    # (a)
    def test_a_failed_none_leaves_the_previous_reason(self):
        rc, lines, err = self.run_ops(["info=@badsig", "load=@truncidat"], patch="ta_load_failed_none")
        self.assertEqual(rc, 0, err)
        self.assertEqual(lines[1][1], lines[1][2])
        prev = lines[1][2].split(" ", 5)[5]
        c, p = lines[2][1], lines[2][2]
        self.assertEqual(c.split()[0], "0")
        self.assertEqual(p.split()[0], "0")
        self.assertEqual(p.split(" ", 5)[5], prev)      # the port left the earlier call's reason
        self.assertNotEqual(c.split(" ", 5)[5], prev)      # the C's own reason differs, so check_stb shows DIFFERENT


    # 7: the dev run's case 3102, fixed: is_16 and info on a short signature leave the C's reason
    def test_7_notpng_reason_is_the_cs(self):
        rc, lines, err = self.run_ops(["is16=@short", "info=@short", "is16=@badsig", "is16=@tga24"])
        self.assertEqual(rc, 0, err)
        self.assert_same(lines, 4)
        self.assertTrue(lines[1][1].endswith("bad png sig"), lines[1])
        self.assertNotIn("vmc shim: FAIL", err)

    # 8: the core's NotPng and the C's PNG step disagreeing on the reason fails closed, on both chains
    def test_8_notpng_reason_mismatch_fails(self):
        for op, fn in (("is16=@png16", "stbi_is_16_bit_from_memory"), ("info=@rgba", "stbi_info_from_memory"),
                       ("infocb:128=@rgba", "stbi_info_from_callbacks")):
            rc, _, err = self.run_ops([op], patch="t7_probe_notpng")
            self.assertNotEqual(rc, 0, op)
            self.assertIn(f"vmc shim: FAIL the core's NotPng and the C's PNG step disagree on the reason ({fn})", err)


class Patches(unittest.TestCase):
    def test_sums_and_never_plants(self):
        want = dict(reversed(l.split("  ", 1)) for l in (PATCHES / "SHA256SUMS").read_text().splitlines())
        got = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in PATCHES.glob("*.patch")}
        self.assertEqual(got, {k: v for k, v in want.items()})
        plants = HERE.parent / "plants"
        for p in PATCHES.glob("*.patch"):
            self.assertTrue(p.read_text().startswith("TEST FIXTURE"))
            self.assertFalse(any(q.name == p.name for q in plants.rglob("*.patch")))


if __name__ == "__main__":
    unittest.main()
