"""The stb_image generator (DRAFT, not frozen). Pure Python:
  - generate() is a function of the seed alone, and differs between seeds;
  - family isolation (the reviewer's condition): the zlib_png script for a fixed seed is pinned by sha256, and adding a
    later family (a dummy one, added for the test) changes neither its text nor its case numbers;
  - every case number is inside its family's range; n_cases outside 1..RANGE is refused;
  - every payload is under the cap; every function and argument kind is one the driver accepts;
  - r4-r6b: every seed's script carries each must-reach shape with a call that reaches its region (MustReach), in
    place of drawn cases, the rest r3's (r3's pin with them off).
With VMC_TEST_STB_DIR (the pinned stb dir): the corpus is the 264 pinned images, and a changed or missing file is
refused. With clang too, the driver built against the C accepts a generated script and the corpus script, every case
returns, and live_blocks is 0 everywhere but r5 E2's case (end_allowed()). The temp dir is removed after each test.
"""
import collections
import hashlib
import json
import os
import pathlib
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import gen_stb as g, records  # noqa: E402

PIN_SEED, PIN_N = 20261216, 50
PIN_SHA = "7dafdc6daf6ad6028141a0ae664062e5c186da5e704d629fdb32690d05602c3c"      # zlib_png at generator revision r6b (r4's must-reach cases, r5's three, r6's must_fdict and r6b's three)
PIN_SHA_R6 = "fcb90985944d4008705a3138c43d2b6d2ab7df92914fa4d78c9afa91c8a1173d"      # r6: r6b with its three makers off
PIN_SHA_R5 = "983f8bcd3a78c0da848a73de343fc741bba1bdcee161f9ef9406740e63b82465"      # r5: r6 with must_fdict off
PIN_SHA_R4 = "6fa0703a64d2e2cfe6c48eb30b28280abe036a0301e6078c288433fc2a6bb44c"      # r4: r5 with its three new makers off
PIN_SHA_R3 = "205cb363f797881fe13d4a8da8d9c09abcec9b87f766c045b2dcc5433e2272e5"      # r3 (the S-C triage's class iii; r1, the first commit: cc90dd4cfda41d13d120f22ed4851c866eef46c4352feb5c5d28e22b5e873fe2): r4 with its must-reach cases off
STB = os.environ.get("VMC_TEST_STB_DIR")
DRIVER = pathlib.Path(__file__).resolve().parents[1] / "driver" / "stb"


class Generator(unittest.TestCase):
    def test_deterministic(self):
        a = g.generate(7, 100)
        self.assertEqual(a, g.generate(7, 100))
        self.assertNotEqual(a, g.generate(8, 100))

    def test_zlib_png_pinned(self):
        self.assertEqual(hashlib.sha256(g.generate(PIN_SEED, PIN_N).encode()).hexdigest(), PIN_SHA)

    def test_r6_unchanged_without_r6b_s_makers(self):
        saved = dict(g.MUST)
        g.MUST["zlib_png"] = g.MUST["zlib_png"][:7]
        try:
            self.assertEqual(hashlib.sha256(g.generate(PIN_SEED, PIN_N).encode()).hexdigest(), PIN_SHA_R6)
        finally:
            g.MUST.clear()
            g.MUST.update(saved)

    def test_r5_unchanged_without_r6_s_maker(self):
        saved = dict(g.MUST)
        g.MUST["zlib_png"] = g.MUST["zlib_png"][:6]
        try:
            self.assertEqual(hashlib.sha256(g.generate(PIN_SEED, PIN_N).encode()).hexdigest(), PIN_SHA_R5)
        finally:
            g.MUST.clear()
            g.MUST.update(saved)

    def test_r4_unchanged_without_r5_s_makers(self):
        saved = dict(g.MUST)
        g.MUST["zlib_png"] = g.MUST["zlib_png"][:3]
        try:
            self.assertEqual(hashlib.sha256(g.generate(PIN_SEED, PIN_N).encode()).hexdigest(), PIN_SHA_R4)
        finally:
            g.MUST.clear()
            g.MUST.update(saved)

    def test_r3_unchanged_without_the_must_reach_cases(self):
        saved = dict(g.MUST)
        g.MUST.clear()
        try:
            self.assertEqual(hashlib.sha256(g.generate(PIN_SEED, PIN_N).encode()).hexdigest(), PIN_SHA_R3)
        finally:
            g.MUST.update(saved)

    def test_a_later_family_changes_nothing_earlier(self):
        before = g.generate(PIN_SEED, PIN_N)
        g.FAMILIES["zz_test_family"] = 9 * g.RANGE
        g.CASE["zz_test_family"] = lambda r: [f"S stbi_info_from_memory {g.B(bytes(r.randrange(256) for _ in range(9)))}"]
        try:
            both = g.generate(PIN_SEED, PIN_N, families=("zlib_png", "zz_test_family"))
        finally:
            del g.FAMILIES["zz_test_family"], g.CASE["zz_test_family"]
        self.assertTrue(both.startswith(before))
        self.assertEqual(hashlib.sha256(both[:len(before)].encode()).hexdigest(), PIN_SHA)
        ids = [int(l[2:]) for l in both[len(before):].splitlines() if l.startswith("C ")]
        self.assertEqual(ids, list(range(9 * g.RANGE, 9 * g.RANGE + PIN_N)))

    def test_ranges_and_caps(self):
        s = g.generate(3, 300)
        ids = [int(l[2:]) for l in s.splitlines() if l.startswith("C ")]
        self.assertEqual(ids, list(range(300)))
        for l in s.splitlines():
            for m in re.finditer(r"B(\d+):", l):
                self.assertLessEqual(int(m.group(1)), g.CAP)
        with self.assertRaises(ValueError):
            g.generate(1, 0)
        with self.assertRaises(ValueError):
            g.generate(1, g.RANGE + 1)

    def test_functions_and_args_are_the_driver_s(self):
        src = (DRIVER / "driver.c").read_text()
        sigs = dict(re.findall(r'\{"(stbi_[a-z0-9_]+)", "([A-Z]*)"\}', src))
        for l in g.generate(5, 400).splitlines():
            if l.startswith("S "):
                f, *args = l[2:].split(" ")
                self.assertIn(f, sigs, l[:80])
                self.assertEqual("".join(a[0] for a in args), sigs[f], l[:80])


SIG = b"\x89PNG\r\n\x1a\n"
VALID_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
MUST_SHAPES = ("plte", "idat", "l16", "ztype3", "huff286", "cvt", "fdict", "badcm", "badfilter", "ilace")


def _chunks(b):
    """(length field, type, data) for each chunk header that fits in b, in order; stops after a length >= 2^31."""
    i = 8
    while i + 8 <= len(b):
        n = struct.unpack(">I", b[i:i + 4])[0]
        yield n, b[i + 4:i + 8], b[i + 8:i + 8 + min(n, 1 << 20)]
        if n >= 1 << 31:
            return
        i += 12 + n


def _valid_ihdr(d):
    if len(d) != 13:
        return None
    w, h, depth, color, cm, fm, il = struct.unpack(">IIBBBBB", d)
    ok = w and h and depth in VALID_DEPTHS.get(color, ()) and cm == 0 and fm == 0 and il in (0, 1)
    return (w, h, depth, color) if ok else None


class _Bits:
    """LSB-first bit reader (deflate's order); None past the end."""

    def __init__(self, b):
        self.b, self.i = b, 0

    def get(self, n):
        if self.i + n > 8 * len(self.b):
            return None
        v = 0
        for k in range(n):
            v |= ((self.b[(self.i + k) >> 3] >> ((self.i + k) & 7)) & 1) << k
        self.i += n
        return v

    def code(self, n):      # n bits, MSB-first (a Huffman code)
        v = 0
        for _ in range(n):
            x = self.get(1)
            if x is None:
                return None
            v = (v << 1) | x
        return v


def _fixed_symbol(bits):
    """One fixed-Huffman literal/length symbol (RFC 1951 3.2.6), or None."""
    start = bits.i
    v = bits.code(7)
    if v is None:
        return None
    if v <= 0b0010111:
        return 256 + v
    bits.i = start
    v = bits.code(8)
    if v is None:
        return None
    if 0b00110000 <= v <= 0b10111111:
        return v - 0b00110000
    if 0b11000000 <= v <= 0b11000111:
        return 280 + v - 0b11000000
    bits.i = start
    v = bits.code(9)
    return None if v is None else 144 + v - 0b110010000


def zlib_end(raw, room):
    """How a deflate stream raw ends when decoded into at most room bytes (None: no limit), walking only stored and
    fixed blocks with literals: 'type3' (a block of type 3), 'sym286' (a fixed symbol 286 or 287), or None (anything
    else: a dynamic block, a length code, the end, the output limit)."""
    bits, out = _Bits(raw), 0
    while True:
        fin, typ = bits.get(1), bits.get(2)
        if typ is None:
            return None
        if typ == 3:
            return "type3"
        if typ == 2:
            return None
        if typ == 0:
            bits.i = (bits.i + 7) & ~7
            k = bits.i >> 3
            if k + 4 > len(raw):
                return None
            n, nn = struct.unpack("<HH", raw[k:k + 4])
            if n ^ 0xFFFF != nn or k + 4 + n > len(raw):
                return None
            out += n
            if room is not None and out > room:
                return None
            bits.i = 8 * (k + 4 + n)
        else:
            while True:
                s = _fixed_symbol(bits)
                if s is None or 257 <= s <= 285:
                    return None
                if s in (286, 287):
                    return "sym286"
                if s == 256:
                    break
                out += 1
                if room is not None and out > room:
                    return None
        if fin:
            return None


def _zlib_header_ok(z):
    return len(z) >= 2 and z[0] & 15 == 8 and (z[0] << 8 | z[1]) % 31 == 0 and not z[1] & 32


def zlib_shape(step):
    """'ztype3' or 'huff286' for a stbi_zlib_* step whose stream (after a valid zlib header where the call reads one)
    reaches a block of type 3 or a fixed symbol 286/287 within its output room; r6: 'fdict' for a step that reads a
    header whose first two bytes pass the % 31 check with FDICT set, and the input goes on past them (the C's
    :4444-4446, in that order); r6b: 'badcm' for such a header with FDICT clear and CM != 8 (:4447); otherwise None."""
    p = step.split(" ")
    fn, args = p[1], p[2:]

    def data(a):
        if not a.startswith("B"):
            return None
        hx = a.split(":", 1)[1]
        return bytes.fromhex(hx) if hx != "-" else b""
    try:
        if fn == "stbi_zlib_decode_malloc":
            z, hdr, room = data(args[0]), True, None
        elif fn == "stbi_zlib_decode_malloc_guesssize":
            z, hdr, room = data(args[0]), True, None if int(args[1][1:]) >= 1 else -1
        elif fn == "stbi_zlib_decode_malloc_guesssize_headerflag":
            z, hdr, room = data(args[0]), int(args[2][1:]) == 1, None if int(args[1][1:]) >= 1 else -1
        elif fn == "stbi_zlib_decode_noheader_malloc":
            z, hdr, room = data(args[0]), False, None
        elif fn in ("stbi_zlib_decode_buffer", "stbi_zlib_decode_noheader_buffer"):
            z, hdr, room = data(args[1]), fn == "stbi_zlib_decode_buffer", int(args[0][1:])
        else:
            return None
    except (IndexError, ValueError):
        return None
    if z is None or room == -1:
        return None
    if hdr and len(z) >= 3 and (z[0] << 8 | z[1]) % 31 == 0 and z[1] & 32:
        return "fdict"
    if hdr and len(z) >= 3 and (z[0] << 8 | z[1]) % 31 == 0 and z[0] & 15 != 8:
        return "badcm"
    if hdr:
        if not _zlib_header_ok(z):
            return None
        z = z[2:]
    return {"type3": "ztype3", "sym286": "huff286"}.get(zlib_end(z, room))


def must_shape(step):
    """Which must-reach shape (r4) a script step is, from its bytes and call alone (independent of gen_stb's makers):
    'plte': a valid IHDR, then a PLTE of length <= 768 and not 3n, by stbi_load_from_memory or stbi_info_from_memory;
    'idat': a valid IHDR (and, for a palette image, a 3n PLTE <= 768), then an IDAT length field over 2^30, by
    stbi_load_from_memory; 'l16': a 32768 x 32768 grey depth-1 image with only IHDR, a full IDAT and IEND, decoding
    to exactly its raw size, by stbi_load_16_from_memory at req 0 or 1; r5: 'cvt', the same image by
    stbi_load_from_memory at req 2, 3 or 4, and 'ztype3' and 'huff286' (zlib_shape()); r6: 'fdict' (zlib_shape()).
    r6b: 'badcm' (zlib_shape()); 'badfilter', an IHDR that passes every check before the filter method (dimensions
    1..2^24, depth and colour type, compression 0) with a filter method != 0, by stbi_load_from_memory or
    stbi_info_from_memory; 'ilace', grey depth 1 32768 x 32768 interlaced with a 2-byte tRNS (IHDR, tRNS, IDAT, IEND)
    whose IDAT is a complete zlib stream, by stbi_load_from_memory or stbi_load_16_from_memory at req 0 or 1 (out_n 2:
    x * y * 2 overflows). Otherwise None."""
    p = step.split(" ")
    if len(p) > 1 and p[1].startswith("stbi_zlib_"):
        return zlib_shape(step)
    if len(p) < 3 or not p[2].startswith("B"):
        return None
    hx = p[2].split(":", 1)[1]
    b = bytes.fromhex(hx) if hx != "-" else b""
    if not b.startswith(SIG):
        return None
    cs = list(_chunks(b))
    fn = p[1]
    if cs and cs[0][1] == b"IHDR" and len(cs[0][2]) == 13 and fn in ("stbi_load_from_memory", "stbi_info_from_memory"):
        w, h, depth, color, cm, fm, il = struct.unpack(">IIBBBBB", cs[0][2])
        if 0 < w <= 1 << 24 and 0 < h <= 1 << 24 and depth in VALID_DEPTHS.get(color, ()) and cm == 0 and fm:
            return "badfilter"
    if not cs or cs[0][1] != b"IHDR" or not _valid_ihdr(cs[0][2]):
        return None
    w, h, depth, color = _valid_ihdr(cs[0][2])
    fn, req = p[1], (int(p[3][1:]) if len(p) > 3 else None)
    if len(cs) > 1 and cs[1][1] == b"PLTE" and cs[1][0] <= 768 and cs[1][0] % 3 and \
            fn in ("stbi_load_from_memory", "stbi_info_from_memory"):
        return "plte"
    k = 1
    if color == 3:
        if len(cs) < 2 or cs[1][1] != b"PLTE" or not 3 <= cs[1][0] <= 768 or cs[1][0] % 3:
            return None
        k = 2
    if len(cs) > k and cs[k][1] == b"IDAT" and cs[k][0] > 1 << 30 and fn == "stbi_load_from_memory":
        return "idat"
    req_ = int(p[3][1:]) if len(p) > 3 and p[3].startswith("I") else None
    if (w, h, depth, color) == (32768, 32768, 1, 0) and cs[0][2][12] == 1 and \
            [c[1] for c in cs] == [b"IHDR", b"tRNS", b"IDAT", b"IEND"] and cs[1][0] == 2 and \
            (fn == "stbi_load_from_memory" or (fn == "stbi_load_16_from_memory" and req_ in (0, 1))):
        d = zlib.decompressobj()
        try:
            d.decompress(cs[2][2])
        except zlib.error:
            return None
        return "ilace" if d.eof else None
    if (w, h, depth, color) == (32768, 32768, 1, 0) and [c[1] for c in cs] == [b"IHDR", b"IDAT", b"IEND"] and \
            ((fn == "stbi_load_16_from_memory" and req in (0, 1)) or (fn == "stbi_load_from_memory" and req in (2, 3, 4))):
        n, d = 0, zlib.decompressobj()
        for i in range(0, len(cs[1][2]), 1 << 16):
            n += len(d.decompress(cs[1][2][i:i + (1 << 16)]))
        if n + len(d.flush()) == (4096 + 1) * 32768 and d.eof:
            return "l16" if fn == "stbi_load_16_from_memory" else "cvt"
    return None


def cases_of(script):
    """{case number: [steps]} of a script."""
    out, cur = {}, None
    for line in script.splitlines():
        if line.startswith("C "):
            cur = out.setdefault(int(line[2:]), [])
        else:
            cur.append(line)
    return out


class MustReach(unittest.TestCase):
    """r4 (an operator ruling): every seed's script carries each must-reach shape with
    a call that reaches its region, in place of drawn cases (not on top), the rest unchanged, varying with the seed."""
    SEEDS = [4296708933759456058, 2907144624122827703, 2361021802947127684, 5462189769562262402, 118114668528572258] \
        + list(range(1, 31)) + [2 ** 63 - 1]

    def test_every_shape_in_every_seed(self):
        for seed in self.SEEDS:
            f = g.forced(seed, "zlib_png", 10000)
            got = collections.Counter(next((x for x in map(must_shape, steps) if x), None) for steps in f.values())
            self.assertEqual(got, collections.Counter({s: g.MUST_EACH for s in MUST_SHAPES}), seed)
            self.assertTrue(all(got[s] >= 1 for s in MUST_SHAPES), (seed, got))
            self.assertTrue(all(0 <= k < 10000 for k in f), seed)

    def test_in_the_script_in_place_of_drawn_cases(self):
        for seed in self.SEEDS[:8]:
            script = g.generate(seed, 300)
            cases = cases_of(script)
            self.assertEqual(sorted(cases), list(range(300)), seed)
            shapes = collections.Counter(x for steps in cases.values() for x in {must_shape(st) for st in steps} if x)
            self.assertTrue(all(shapes[s] >= g.MUST_EACH for s in MUST_SHAPES), (seed, shapes))
            saved = dict(g.MUST)
            g.MUST.clear()
            try:
                r3 = cases_of(g.generate(seed, 300))
            finally:
                g.MUST.update(saved)
            differ = {k for k in cases if cases[k] != r3[k]}
            self.assertTrue(differ <= set(g.forced(seed, "zlib_png", 300)), seed)
            self.assertEqual(len(g.forced(seed, "zlib_png", 300)), len(MUST_SHAPES) * g.MUST_EACH, seed)

    def test_varies_with_the_seed(self):
        a, b = g.forced(1, "zlib_png", 10000), g.forced(2, "zlib_png", 10000)
        self.assertNotEqual(sorted(a), sorted(b))
        self.assertNotEqual(sorted(map(tuple, a.values())), sorted(map(tuple, b.values())))
        self.assertEqual(a, g.forced(1, "zlib_png", 10000))

    def test_small_n(self):
        for n in (1, 2, 3, 5, 6, 7, 13):
            f = g.forced(9, "zlib_png", n)
            self.assertEqual(len(f), min(n, len(MUST_SHAPES) * g.MUST_EACH))
            self.assertEqual(sorted(cases_of(g.generate(9, n))), list(range(n)))
        got = {next(x for x in map(must_shape, st) if x) for st in g.forced(9, "zlib_png", len(MUST_SHAPES)).values()}
        self.assertEqual(got, set(MUST_SHAPES))

    def test_classifier_refuses_the_near_misses(self):
        ih = g.chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 3, 0, 0, 0))
        ok = g.B(g.SIG + ih + g.chunk(b"PLTE", bytes(7)))
        self.assertEqual(must_shape(f"S stbi_info_from_memory {ok}"), "plte")
        self.assertIsNone(must_shape(f"S stbi_info_from_memory {g.B(g.SIG + ih + g.chunk(b'PLTE', bytes(6)))}"))
        self.assertIsNone(must_shape(f"S stbi_info_from_callbacks {ok} I0"))
        gr = g.chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0))
        big = g.SIG + gr + struct.pack(">I", (1 << 30) + 1) + b"IDAT"
        self.assertEqual(must_shape(f"S stbi_load_from_memory {g.B(big)} I0"), "idat")
        at = g.B(g.SIG + gr + struct.pack(">I", 1 << 30) + b"IDAT")      # exactly 2^30: not over the limit
        self.assertIsNone(must_shape(f"S stbi_load_from_memory {at} I0"))
        self.assertIsNone(must_shape(f"S stbi_info_from_memory {g.B(big)}"))
        self.assertIsNone(must_shape(f"S stbi_load_from_callbacks {g.B(big)} I0 I0"))
        l16 = g.B(g.large_png(random.Random(3), shape=4))
        self.assertEqual(must_shape(f"S stbi_load_16_from_memory {l16} I1"), "l16")
        self.assertIsNone(must_shape(f"S stbi_load_16_from_memory {l16} I3"))
        self.assertIsNone(must_shape(f"S stbi_load_from_memory {l16} I0"))
        # r5: cvt
        self.assertEqual(must_shape(f"S stbi_load_from_memory {l16} I2"), "cvt")
        self.assertIsNone(must_shape(f"S stbi_load_from_memory {l16} I1"))      # req == img_n: no conversion
        self.assertIsNone(must_shape(f"S stbi_load_from_callbacks {l16} I3 I0"))
        # r5: ztype3 and huff286, from hand-written bytes
        t3 = bytes([0b111])      # BFINAL 1, BTYPE 11
        self.assertEqual(must_shape(f"S stbi_zlib_decode_malloc {g.B(bytes([0x78, 1]) + t3)}"), "ztype3")
        self.assertEqual(must_shape(f"S stbi_zlib_decode_noheader_malloc {g.B(t3)}"), "ztype3")
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_noheader_malloc {g.B(bytes([0b101]))}"))      # BTYPE 10
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc {g.B(bytes([0x78, 0x21]) + t3)}"))      # FDICT set, but % 31 is 1: "bad zlib header" first
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc {g.B(t3)}"))      # no header
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc_guesssize {g.B(bytes([0x78, 1]) + t3)} I-1"))

        def fixed(lits, sym):
            b = g.Bits()
            b.put(1, 1)
            b.put(1, 2)
            for v in lits:
                b.huff(0b00110000 + v, 8)
            b.huff(0b11000000 + sym - 280, 8)
            return b.done()
        s286, s285 = fixed(b"abc", 286), fixed(b"abc", 285)
        self.assertEqual(must_shape(f"S stbi_zlib_decode_noheader_buffer O3 {g.B(s286)}"), "huff286")
        self.assertEqual(must_shape(f"S stbi_zlib_decode_noheader_malloc {g.B(fixed(b'', 287))}"), "huff286")
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_noheader_buffer O2 {g.B(s286)}"))      # the output limit first
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_noheader_malloc {g.B(s285)}"))      # a length code

    def test_classifier_fdict(self):
        """r6: 'fdict' needs a header that passes % 31 with FDICT set, more input after it, and a call that reads it."""
        t3 = bytes([0b111])
        ok = bytes([0x78, 0x20 | (31 - (0x78 * 256 + 0x20) % 31) % 31])
        self.assertEqual((ok[0] << 8 | ok[1]) % 31, 0)
        self.assertEqual(must_shape(f"S stbi_zlib_decode_malloc {g.B(ok + t3)}"), "fdict")
        self.assertEqual(must_shape(f"S stbi_zlib_decode_buffer O0 {g.B(ok + t3)}"), "fdict")
        self.assertEqual(must_shape(f"S stbi_zlib_decode_malloc_guesssize_headerflag {g.B(ok + t3)} I1 I1"), "fdict")
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc_guesssize_headerflag {g.B(ok + t3)} I1 I0"))
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc_guesssize {g.B(ok + t3)} I-1"))
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_noheader_malloc {g.B(ok + t3)}"))
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc {g.B(ok)}"))      # at the end: "bad zlib header"
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc {g.B(bytes([0x78, 0x21]) + t3)}"))      # % 31 is 1

    def test_zstream_fdict_branch_never_passes_the_check(self):
        """r6's finding: zstream's FDICT branch ORs 0x20 into a zlib.compressobj header, which always leaves % 31 at 1."""
        for flg in (0x01, 0x5E, 0x9C, 0xDA):
            self.assertEqual((0x78 * 256 + (flg | 0x20)) % 31, 1, hex(flg))

    def test_classifier_r6b(self):
        """r6b: 'badcm', 'badfilter' and 'ilace', and their near misses."""
        def hdr(cmf, flg):
            return bytes([cmf, flg | (31 - (cmf * 256 + flg) % 31) % 31])
        t3 = bytes([0b111])
        self.assertEqual(must_shape(f"S stbi_zlib_decode_malloc {g.B(hdr(0x77, 0) + t3)}"), "badcm")
        self.assertEqual(must_shape(f"S stbi_zlib_decode_buffer O64 {g.B(hdr(0x0f, 0x40) + t3)}"), "badcm")
        self.assertEqual(must_shape(f"S stbi_zlib_decode_malloc {g.B(hdr(0x77, 0x20) + t3)}"), "fdict")      # FDICT first
        self.assertNotEqual(must_shape(f"S stbi_zlib_decode_noheader_malloc {g.B(hdr(0x77, 0) + t3)}"), "badcm")      # no header read (0x77 is a type-3 block)
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc {g.B(hdr(0x77, 0))}"))      # at the end
        self.assertIsNone(must_shape(f"S stbi_zlib_decode_malloc {g.B(bytes([0x77, 0x01]) + t3)}"))      # % 31 != 0

        def png(ihdr, *more):
            return g.B(g.SIG + g.chunk(b"IHDR", ihdr) + b"".join(more) + g.chunk(b"IEND", b""))
        idat = g.chunk(b"IDAT", zlib.compress(bytes(8)))
        bf = png(struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 1, 0), idat)
        self.assertEqual(must_shape(f"S stbi_info_from_memory {bf}"), "badfilter")
        self.assertEqual(must_shape(f"S stbi_load_from_memory {bf} I3"), "badfilter")
        self.assertIsNone(must_shape(f"S stbi_load_from_callbacks {bf} I0 I0"))
        self.assertIsNone(must_shape(f"S stbi_info_from_memory {png(struct.pack('>IIBBBBB', 2, 2, 8, 0, 1, 1, 0), idat)}"))      # comp first
        self.assertIsNone(must_shape(f"S stbi_info_from_memory {png(struct.pack('>IIBBBBB', 2, 2, 16, 3, 0, 1, 0), idat)}"))      # bad ctype first
        self.assertIsNone(must_shape(f"S stbi_info_from_memory {png(struct.pack('>IIBBBBB', 2, 2, 8, 0, 0, 0, 0), idat)}"))

        trns = g.chunk(b"tRNS", b"\x00\x01")
        il = png(struct.pack(">IIBBBBB", 32768, 32768, 1, 0, 0, 0, 1), trns, idat)
        self.assertEqual(must_shape(f"S stbi_load_from_memory {il} I4"), "ilace")
        self.assertEqual(must_shape(f"S stbi_load_16_from_memory {il} I1"), "ilace")
        self.assertIsNone(must_shape(f"S stbi_load_16_from_memory {il} I3"))
        self.assertIsNone(must_shape(f"S stbi_info_from_memory {il}"))
        self.assertIsNone(must_shape(f"S stbi_load_from_memory {png(struct.pack('>IIBBBBB', 32768, 32768, 1, 0, 0, 0, 0), trns, idat)} I0"))      # not interlaced
        self.assertIsNone(must_shape(f"S stbi_load_from_memory {png(struct.pack('>IIBBBBB', 32768, 32768, 1, 0, 0, 0, 1), idat)} I0"))      # no tRNS


OUTOFMEM = b"outofmem".hex()


def end_allowed(case):
    """The <end> a C case may show (rule r5: alloc_null 0; live_blocks 0). The one exception is r5 erratum E2:
    a case with a stbi_load_16_from_memory step that failed with fr "outofmem" after the image was
    decoded (x, y and comp set), i.e. stbi__convert_8_to_16's failure, which returns without freeing the decoded image
    (:1212-1213), may end with live_blocks 1. r4's must_l16 cases are such cases. Any other case: 0/0."""
    for call, obs in case["steps"].values():
        if call == "stbi_load_16_from_memory" and isinstance(obs, dict) and obs.get("fr") == OUTOFMEM and \
                all(isinstance(obs.get(k), int) for k in ("x", "y", "comp")):
            return {"live_blocks": 1, "alloc_null": 0}
    return {"live_blocks": 0, "alloc_null": 0}


class EndAllowed(unittest.TestCase):
    """end_allowed(): only the E2 shape may end with live_blocks 1; the same leak on any other case fails."""
    END1, END0 = ("<end>", {"live_blocks": 1, "alloc_null": 0}), ("<end>", {"live_blocks": 0, "alloc_null": 0})

    def case(self, call, **obs):
        o = {"ret": 0, "x": 32768, "y": 32768, "comp": 1, "fr": OUTOFMEM}
        o.update(obs)
        return {"steps": {1: (call, o), 2: self.END1}}

    def test_the_e2_case(self):
        self.assertEqual(end_allowed(self.case("stbi_load_16_from_memory")), self.END1[1])

    def test_the_same_leak_elsewhere_fails(self):
        for c in (self.case("stbi_load_from_memory"), self.case("stbi_load_16"),
                  self.case("stbi_load_16_from_memory", fr=b"too large".hex()),
                  self.case("stbi_load_16_from_memory", x="-", y="-", comp="-"),
                  self.case("stbi_load_16_from_memory", comp="-"),
                  {"steps": {1: ("stbi_info_from_memory", {"ret": 1}), 2: self.END1}}):
            self.assertEqual(end_allowed(c), self.END0[1], c["steps"][1])
            self.assertNotEqual(c["steps"][2][1], end_allowed(c))


@unittest.skipUnless(STB, "VMC_TEST_STB_DIR (the pinned stb dir) needed")
class Corpus(unittest.TestCase):
    def test_pinned(self):
        ins = g.corpus_inputs(STB)
        self.assertEqual(len(ins), 264)
        self.assertTrue(all(rel.startswith(("tests/pngsuite/", "tests/pbm/")) for rel, _ in ins))

    def test_refused_when_changed_or_missing(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbgen-"))
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copytree(pathlib.Path(STB) / "tests" / "pngsuite", d / "tests" / "pngsuite")
        shutil.copytree(pathlib.Path(STB) / "tests" / "pbm", d / "tests" / "pbm")
        g.corpus_inputs(d)
        first = g.CORPUS_SUMS.read_text().splitlines()[0].split("  ", 1)[1]
        (d / first).write_bytes((d / first).read_bytes() + b"x")
        with self.assertRaisesRegex(ValueError, "differs from the pinned sha256"):
            g.corpus_inputs(d)
        (d / first).unlink()
        with self.assertRaisesRegex(ValueError, "is missing"):
            g.corpus_inputs(d)


@unittest.skipUnless(STB and shutil.which("clang"), "VMC_TEST_STB_DIR and clang needed")
class WithDriver(unittest.TestCase):
    def test_scripts_run_against_the_c(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbgen-"))
        self.addCleanup(shutil.rmtree, d, True)
        inc = f"-I{STB}"
        subprocess.run(["clang", "-std=gnu11", "-O2", "-fwrapv", "-ftrivial-auto-var-init=zero", inc, "-c",
                        str(DRIVER / "stb_impl.c"), "-o", str(d / "impl.o")], check=True)
        subprocess.run(["clang", "-std=gnu11", "-O1", inc, '-DVMC_CANARY="aa"', '-DVMC_BUILD="bb"', '-DVMC_SIDE="oracle"',
                        str(DRIVER / "driver.c"), str(d / "impl.o"), "-lm", "-o", str(d / "w")], check=True)
        for name, text, n in (("gen", g.generate(11, 150), 150), ("corpus", g.corpus_script(g.corpus_inputs(STB)), 264)):
            (d / f"{name}.txt").write_text(text)
            subprocess.run([str(d / "w"), str(d / f"{name}.txt"), str(d / f"{name}.jsonl")], check=True,
                           env={"PATH": "/usr/bin:/bin", "TMPDIR": str(d)})
            cases = records.load(d / f"{name}.jsonl", "oracle", "aa", "bb")[0]
            self.assertEqual(len(cases), n, name)
            self.assertTrue(all(e.get("outcome", "returned") == "returned" for e in cases.values()), name)
            for i, e in cases.items():
                call, obs = max(e["steps"].items())[1]
                self.assertEqual((call, obs), ("<end>", end_allowed(e)), (name, i))      # rule r5: no NULL


if __name__ == "__main__":
    unittest.main()
