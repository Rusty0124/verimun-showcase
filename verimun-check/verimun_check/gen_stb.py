"""The stb_image input generator (DRAFT, not frozen): build/review/STB_generator_plan_DRAFT_r1.md, written from the
pinned stb_image.h alone (2c980bb). It writes scripts for driver/stb/driver.c.

Family by family (the reviewer's condition, 2026-12-16): each family has its own random stream, derived from
(seed, family name), and its own case-number range. So adding a later family never changes an earlier family's
script. tests/test_gen_stb.py holds the zlib_png script for a fixed seed to a pinned sha256. Each family's section is
frozen before its own family's run and blind plant; changes go through the reviewer.

Families in v1: zlib_png (zlib on its own and inside PNG), the plan's first family. The others (jpeg, gif, bmp, tga,
psd, pic, pnm, hdr, api) are added later, each in its own range.

Standard library only (random, struct, zlib for compressing the payloads the C then decodes); no clock, no file
reads apart from corpus_inputs().

Revision r4 (card d-2026-12-18-stb-seed-coverage, DECISIONS #261): every seed's script carries MUST_EACH cases of each
must-reach shape (must_plte, must_idat, must_l16; forced()), so no core region depends on the seed draw.
Revision r5 (the reviewer's go after the r4 measurement, within #261): three more shapes, must_ztype3, must_huff286
and must_cvt, for the four regions the measurement's draws missed.
Revision r6 (the reviewer's go after the #263 measurement, within #261): one more shape, must_fdict, for lib.rs:2032.
Revision r6b (the reviewer's ruling after r6's one-seed dev check, within #261): must_badcm, must_badfilter and
must_ilace, for lib.rs:2035, :2586 and :2374.
"""
import hashlib
import pathlib
import random
import struct
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
CORPUS_SUMS = ROOT / "corpora" / "stb" / "SHA256SUMS"
CAP = 1 << 20      # the payload cap (bytes)

# family name -> the first case number of its range (each range is 100,000 cases wide)
FAMILIES = {"zlib_png": 0}
RANGE = 100_000
CHUNKS = (0, 1, 7, 8, 64, 91, 92, 93, 128, 200, 4096)      # callback read limits, around the 92-byte rewind (:886-892)


def B(b):
    if len(b) > CAP:
        b = b[:CAP]
    return f"B{len(b)}:{b.hex() or '-'}"


def F(x):
    return "F" + struct.pack(">f", x).hex()


# ---- PNG building blocks (from the PNG chunk format the C parses, :4613-5300) ----
SIG = b"\x89PNG\r\n\x1a\n"


def chunk(typ, data, crc_ok=True):
    crc = zlib.crc32(typ + data) & 0xFFFFFFFF
    if not crc_ok:
        crc ^= 0xDEADBEEF      # the C reads the CRC and ignores it (:5237, :5259): the answer must not change
    return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", crc)


CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def row_bytes(w, depth, ch):
    return (w * depth * ch + 7) // 8


def filtered(r, rows, bpp, ftype):
    """rows: raw scanlines (bytes). Returns the filtered stream, one filter byte per row (ftype: an int, or -1 for a
    random type per row, or 'bad' for one invalid type)."""
    out, prev = bytearray(), None
    for i, row in enumerate(rows):
        t = r.randrange(5) if ftype == -1 else ftype
        if ftype == "bad" and i == len(rows) // 2:
            t = r.choice((5, 6, 255))
        if t == "bad":
            t = 0
        p = prev if prev is not None else bytes(len(row))
        f = bytearray(len(row))
        for x, v in enumerate(row):
            a = row[x - bpp] if x >= bpp else 0
            b = p[x]
            c = p[x - bpp] if x >= bpp else 0
            if t == 0:
                pr = 0
            elif t == 1:
                pr = a
            elif t == 2:
                pr = b
            elif t == 3:
                pr = (a + b) // 2
            elif t == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            else:
                pr = 0
            f[x] = (v - pr) & 0xFF
        out.append(t)
        out += f
        prev = row
    return bytes(out)


def compress(r, data, raw=False):
    """zlib (or raw deflate, for CgBI) with a random level and strategy: stored (level 0), fixed Huffman, dynamic."""
    level = r.choice((0, 1, 6, 9))
    strategy = r.choice((zlib.Z_DEFAULT_STRATEGY, zlib.Z_FIXED, zlib.Z_HUFFMAN_ONLY, zlib.Z_RLE, zlib.Z_FILTERED))
    c = zlib.compressobj(level, zlib.DEFLATED, -15 if raw else 15, 9, strategy)
    return c.compress(data) + c.flush()


def large_png(r, shape=None):
    """Revision r2 item 7 (the S-C triage, class iii): an image whose dimensions pass the IHDR checks (x*y*img_n <=
    2^30) but whose output size overflows a later size check, with a zero-filled IDAT the C fully decodes (zlib of
    zeros: about 1/1000 of the raw size, under the 1 MiB cap). Shapes: palette depth 1 (expand_png_palette's
    pixel_count * 3 or 4), grey depth 1 with tRNS (out_n 2: create_png_image(_raw)'s x*y*out_n), interlaced or not.
    shape (r4): given by must_l16 (shape 4); otherwise drawn, as before."""
    if shape is None:
        shape = r.randrange(5)
    w, h = 32768, 32768
    if shape == 3:      # r3: RGBA16 16777215 x 16: passes the IHDR check, then img_width_bytes x y + img_width_bytes
        ihdr = struct.pack(">IIBBBBB", 16777215, 16, 16, 6, 0, 0, 0)      # overflows (lib.rs:2205); a tiny IDAT
        return SIG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(64))) + chunk(b"IEND", b"")
    if shape == 4:      # r3: grey depth 1, no tRNS, decoded in full; a req_comp of 3 or 4 overflows convert_format's
        color, depth, extra = 0, 1, b""      # size check (lib.rs:2807); the case's loads draw req 0-4 as usual
    elif shape == 0:
        color, depth, extra = 3, 1, chunk(b"PLTE", bytes(r.randrange(256) for _ in range(6)))
    else:
        color, depth, extra = 0, 1, chunk(b"tRNS", b"\x00\x01")
    interlace = 1 if shape == 2 else 0
    rows = (w * depth + 7) // 8
    if interlace:
        raw_n = sum((((w - x0 + dx - 1) // dx) * depth + 7) // 8 * ((h - y0 + dy - 1) // dy) + ((h - y0 + dy - 1) // dy)
                    for x0, y0, dx, dy in ADAM7)
    else:
        raw_n = (rows + 1) * h
    data = zlib.compress(bytes(raw_n), 9)
    ihdr = struct.pack(">IIBBBBB", w, h, depth, color, 0, 0, interlace)
    return SIG + chunk(b"IHDR", ihdr) + extra + chunk(b"IDAT", data) + chunk(b"IEND", b"")


def png(r, meta=None):
    """One PNG, mostly valid, with one of the plan's variations. Returns bytes. meta (r2): a dict told whether the
    image is an iPhone one, for the case's flag setters."""
    if r.random() < 0.002:      # r2 item 7: large dimensions, decoded in full
        return large_png(r)
    color = r.choice(list(DEPTHS))
    depth = r.choice(DEPTHS[color])
    if color in (2, 4, 6) and r.random() < 0.04:      # r2 item 2: a depth under 8 the PNG spec forbids and the C accepts
        depth = r.choice((1, 2, 4))                    # (it checks only depth in 1,2,4,8,16 and color 3 with 16)
    w, h = r.choice((1, 2, 3, 7, 8, 9, 16, 31, 32, 33)), r.choice((1, 2, 3, 7, 8, 16, 32))
    interlace = r.random() < 0.25
    ch = CHANNELS[color]
    bpp = max(1, depth * ch // 8)
    iphone = color in (2, 6) and depth == 8 and r.random() < 0.08
    if meta is not None:
        meta["iphone"] = iphone
    ihdr = struct.pack(">IIBBBBB", w, h, depth, color, 0, 0, 1 if interlace else 0)
    v = r.random()
    if v < 0.06:      # the IHDR checks (:5102-5131)
        k = r.randrange(7)
        if k == 0:
            ihdr = struct.pack(">IIBBBBB", 0 if r.random() < 0.5 else w, 0 if r.random() < 0.5 else h, depth, color, 0, 0, 0)
        elif k == 1:
            ihdr = struct.pack(">IIBBBBB", w, h, r.choice((3, 5, 7, 32)), color, 0, 0, 0)
        elif k == 2:
            ihdr = struct.pack(">IIBBBBB", w, h, depth, r.choice((1, 5, 7, 8)), 0, 0, 0)
        elif k == 3:
            ihdr = struct.pack(">IIBBBBB", w, h, 16, 3, 0, 0, 0)
        elif k == 4:
            ihdr = struct.pack(">IIBBBBB", w, h, depth, color, r.choice((1, 255)), r.choice((0, 1)), r.choice((0, 2)))
        elif k == 5:
            big = r.choice(((1 << 24) + 1, 1 << 24, (1 << 30) // 4 + 1, 70000))
            ihdr = struct.pack(">IIBBBBB", big, r.choice((1, big)), depth, color, 0, 0, 0)
        else:
            ihdr = ihdr[:r.randrange(13)]      # IHDR length != 13
    rows_by_pass = []
    if interlace:
        for x0, y0, dx, dy in ADAM7:
            pw, ph = (w - x0 + dx - 1) // dx if w > x0 else 0, (h - y0 + dy - 1) // dy if h > y0 else 0
            if pw and ph:
                rows_by_pass.append([bytes(r.randrange(256) for _ in range(row_bytes(pw, depth, ch))) for _ in range(ph)])
    else:
        rows_by_pass.append([bytes(r.randrange(256) for _ in range(row_bytes(w, depth, ch))) for _ in range(h)])
    ft = r.choice((0, 1, 2, 3, 4, -1, -1, -1)) if r.random() > 0.05 else "bad"
    raw = b"".join(filtered(r, rows, bpp, ft) for rows in rows_by_pass)
    data = compress(r, raw, raw=iphone)
    crc_ok = r.random() > 0.1
    order = r.randrange(9) if r.random() < 0.05 else -1      # r2 item 5 / r3: one chunk-order defect
    out = bytearray(SIG)
    if order in (1, 2, 3, 4):      # first not IHDR: PLTE, tRNS, IDAT or an ancillary chunk first
        out += chunk((b"PLTE", b"tRNS", b"IDAT", b"tEXt")[order - 1], b"\x00\x00\x00", crc_ok)
    if order == 6:      # r3: IEND first (lib.rs:2732)
        out += chunk(b"IEND", b"", crc_ok)
    if iphone:
        out += chunk(b"CgBI", b"\x50\x00\x20\x06", crc_ok)
    out += chunk(b"IHDR", ihdr, crc_ok)
    if order == 0:      # multiple IHDR
        out += chunk(b"IHDR", ihdr, crc_ok)
    if color == 3 or (color in (2, 6) and r.random() < 0.1):
        n = r.choice((1, 2, 1 << depth if depth <= 8 else 16, 256, 0, 257)) if color == 3 else 16
        out += chunk(b"PLTE", bytes(r.randrange(256) for _ in range(3 * n)), crc_ok)
    if r.random() < 0.3:
        tl = {0: 2, 2: 6, 3: r.choice((1, 4, 16, 300))}.get(color, r.choice((0, 2, 6)))
        trns = bytes(r.randrange(256) for _ in range(tl))
        first = rows_by_pass[0][0] if rows_by_pass and rows_by_pass[0] else b""
        if color in (0, 2) and depth in (8, 16) and first and r.random() < 0.5:
            # r2 item 3: the tRNS value is the first pixel's, so the colour key matches (16-bit samples per channel)
            px = first[:ch * depth // 8]
            trns = b"".join((b"\x00" + px[i:i + 1]) if depth == 8 else px[2 * i:2 * i + 2] for i in range(ch))
        out += chunk(b"tRNS", trns, crc_ok)
    if r.random() < 0.2:      # an ancillary chunk the C skips
        out += chunk(r.choice((b"tEXt", b"gAMA", b"zzZz")), bytes(r.randrange(256) for _ in range(r.randrange(20))), crc_ok)
    if r.random() < 0.04:      # an unknown critical chunk: its failure reason names it (:5247)
        out += chunk(bytes([r.choice(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ")]) + b"abc", b"", crc_ok)
    pieces = [data]
    if r.random() < 0.3 and len(data) > 2:      # IDAT split, with an empty IDAT sometimes
        cut = sorted(r.sample(range(1, len(data)), min(len(data) - 1, r.randint(1, 3))))
        pieces = [data[a:b] for a, b in zip([0] + cut, cut + [len(data)])]
        if r.random() < 0.3:
            pieces.insert(r.randrange(len(pieces) + 1), b"")
    if order == 7:      # r3: an ancillary chunk whose length is 2^31 or more (Context::skip's n < 0, lib.rs:1443)
        out += struct.pack(">I", r.choice((1 << 31, 0xFFFFFFF0))) + b"zzZz"
    if order == 8:      # r3: no IDAT at all (info's Ok at IEND, lib.rs:2735; load's "no IDAT", lib.rs:2739)
        pieces = []
    for p in pieces:
        out += chunk(b"IDAT", p, crc_ok)
    if order == 5:      # tRNS after IDAT
        out += chunk(b"tRNS", b"\x00\x00", crc_ok)
    if r.random() > 0.05:
        out += chunk(b"IEND", b"", crc_ok)
    b = bytes(out)
    if r.random() < 0.08:      # truncation at any byte
        b = b[:r.randrange(len(b))]
    if r.random() < 0.04:      # a byte flip
        i = r.randrange(len(b)) if b else 0
        b = b[:i] + bytes([(b[i] ^ (1 << r.randrange(8))) if b else 0]) + b[i + 1:]
    return b


class Bits:
    """r3: an LSB-first bit writer (deflate's order) for the exact defects below."""

    def __init__(self):
        self.out, self.acc, self.n = bytearray(), 0, 0

    def put(self, v, n):
        self.acc |= v << self.n
        self.n += n
        while self.n >= 8:
            self.out.append(self.acc & 255)
            self.acc >>= 8
            self.n -= 8

    def huff(self, code, length):      # Huffman codes go in MSB-first
        self.put(int(format(code, f"0{length}b")[::-1], 2), length)

    def done(self):
        if self.n:
            self.out.append(self.acc & 255)
            self.acc, self.n = 0, 0
        return bytes(self.out)


def canonical(lengths):
    """Canonical Huffman codes (RFC 1951 3.2.2) for a list of code lengths: {symbol: (code, length)}."""
    bl = [0] * 16
    for l in lengths:
        if l:
            bl[l] += 1
    code, nxt = 0, [0] * 16
    for b in range(1, 16):
        code = (code + bl[b - 1]) << 1
        nxt[b] = code
    out = {}
    for sym, l in enumerate(lengths):
        if l:
            out[sym] = (nxt[l], l)
            nxt[l] += 1
    return out


CL_ORDER = (16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15)


def dynamic_block(lit, dist, body=None, final=1):
    """A dynamic block with the given literal/length and distance code lengths (valid or not), written with a
    complete code-length code (the 16 symbols 0-15 at length 4; 16, 17 and 18 unused), then body(bits, codes) if
    given."""
    b = Bits()
    b.put(final, 1)
    b.put(2, 2)
    b.put(len(lit) - 257, 5)
    b.put(len(dist) - 1, 5)
    b.put(19 - 4, 4)      # HCLEN: all 19
    cl = [4 if sym < 16 else 0 for sym in range(19)]      # symbols 0-15 at length 4: 16 codes, complete
    for sym in CL_ORDER:
        b.put(cl[sym], 3)
    clc = canonical(cl)
    for l in list(lit) + list(dist):
        b.huff(*clc[l])
    if body:
        body(b, canonical(lit))
    return b.done()


def exact_deflate(r):
    """r3 (the S-C triage after r2, the reviewer's go): each named defect built exactly, not by chance."""
    k = r.randrange(5)
    if k == 0:      # literal/length lengths over-subscribed (three length-1 codes): its table build fails (lib.rs:1972)
        lit = [1, 1, 1] + [0] * 254
        return dynamic_block(lit, [1])
    if k == 1:      # literal/length fine (0 and 256 at length 1), distance over-subscribed: lib.rs:1973
        lit = [1] + [0] * 255 + [1]
        return dynamic_block(lit, [1, 1, 1])
    if k == 2:      # an incomplete literal/length code read past its codes: the slow path's s >= 16 (lib.rs:1824)
        lit = [0] * 256 + [1]      # only end-of-block, at length 1 (code 0)

        def body(b, codes):
            b.put(0xFFFF, 16)      # ones: no code matches
        return dynamic_block(lit, [1], body)
    if k == 3:      # a stored block starting on a byte boundary (the rem == 0 path, lib.rs:1981): a fixed block of
        b = Bits()  # three 9-bit literals and end-of-block (3 + 27 + 7 bits), then a stored block's 3 header bits
        b.put(0, 1)
        b.put(1, 2)
        for v in (200, 201, 202):
            b.huff(0b110010000 + (v - 144), 9)
        b.huff(0, 7)
        b.put(1, 1)
        b.put(0, 2)
        data = bytes(r.randrange(256) for _ in range(r.randrange(1, 20)))
        return b.done() + struct.pack("<HH", len(data), len(data) ^ 0xFFFF) + data
    # a stream that ends inside the block header's bits (the stored block's num_bits < 0, lib.rs:1993)
    return bytes([r.choice((0x00, 0x01))])[:r.randrange(2)]


def damaged_deflate(r):
    """r2 item 8: a deflate stream with one of the damages the S-C triage named (class iii): a dynamic block whose
    code-length code lengths and code lengths are random (incomplete or over-subscribed sets, repeats running past
    the end, codes the tables don't hold), or a stored block cut inside its 4-byte LEN/NLEN header."""
    if r.random() < 0.25:
        return bytes([0x01]) + bytes(r.randrange(256) for _ in range(r.randrange(0, 4)))      # BFINAL 1, BTYPE 00
    bits, acc, nb = bytearray(), 0, 0

    def put(v, n):
        nonlocal acc, nb
        acc |= v << nb
        nb += n
        while nb >= 8:
            bits.append(acc & 255)
            acc >>= 8
            nb -= 8
    put(1, 1)
    put(2, 2)      # BFINAL 1, BTYPE 10 (dynamic)
    put(r.randrange(30), 5)      # HLIT - 257
    put(r.randrange(30), 5)      # HDIST - 1
    hclen = r.randrange(16)
    put(hclen, 4)
    for _ in range(hclen + 4):
        put(r.choice((0, 0, 1, 2, 3, 4, 7)), 3)
    for _ in range(r.randrange(8, 200)):
        put(r.randrange(256), 8)
    if nb:
        bits.append(acc & 255)
    return bytes(bits)


def zstream(r):
    """A zlib stream for the stbi_zlib_* functions: (bytes with header, raw deflate, the decoded length)."""
    n = r.choice((0, 1, 5, 100, 1000, 5000, 40000))
    kind = r.random()
    if kind < 0.4:
        data = bytes(r.randrange(256) for _ in range(n))
    elif kind < 0.8:
        word = bytes(r.randrange(256) for _ in range(r.randint(1, 8)))
        data = (word * (n // len(word) + 1))[:n]      # back-references, distance 1 and up
    else:
        data = bytes(r.choice(b"ab") for _ in range(n))
    z = compress(r, data)
    raw = z[2:-4]
    if r.random() < 0.12:      # r2 item 8: a damaged stream the C must refuse the same way
        raw = exact_deflate(r) if r.random() < 0.5 else damaged_deflate(r)      # r3: half of them built exactly
        z = b"\x78\x01" + raw
        return z, raw, n
    v = r.random()
    if v < 0.1:
        z = z[:r.randrange(len(z))] if z else z
    elif v < 0.15:
        z = bytes([z[0], z[1] | 0x20]) + z[2:]      # FDICT set: refused (:4446)
    elif v < 0.2 and z:
        i = r.randrange(len(z))
        z = z[:i] + bytes([z[i] ^ (1 << r.randrange(8))]) + z[i + 1:]
    return z, raw, len(data)


def case_zlib_png(r):
    """One case: optional setters, then 1-4 calls on one payload."""
    steps = []
    if r.random() < 0.2:
        steps.append(f"S stbi_set_flip_vertically_on_load I{r.randint(0, 1)}")
    if r.random() < 0.1:
        steps.append(f"S stbi_convert_iphone_png_to_rgb I{r.randint(0, 1)}")
    if r.random() < 0.1:
        steps.append(f"S stbi_set_unpremultiply_on_load I{r.randint(0, 1)}")
    if r.random() < 0.05:
        steps.append(f"S stbi_ldr_to_hdr_gamma {F(r.choice((1.0, 2.2, 0.5)))}")
    if r.random() < 0.25:      # zlib on its own
        z, raw, n = zstream(r)
        for _ in range(r.randint(1, 3)):
            k = r.randrange(6)
            if k == 0:
                steps.append(f"S stbi_zlib_decode_malloc {B(z)}")
            elif k == 1:
                # initial_size 0 is outside the domain: with a non-empty output the C's growth loop doubles 0 forever
                # (stbi__zexpand, :4282-4284), a C hang; -1 fails the malloc and returns at once
                steps.append(f"S stbi_zlib_decode_malloc_guesssize {B(z)} I{r.choice((-1, 1, 16, n or 1, 1 << 16))}")
            elif k == 2:
                steps.append(f"S stbi_zlib_decode_malloc_guesssize_headerflag {B(r.choice((z, raw)))} I{r.choice((1, n or 1))} I{r.randint(0, 1)}")
            elif k == 3:
                steps.append(f"S stbi_zlib_decode_noheader_malloc {B(raw)}")
            elif k == 4:
                steps.append(f"S stbi_zlib_decode_buffer O{r.choice((0, max(0, n - 1), n, n + 7))} {B(z)}")
            else:
                steps.append(f"S stbi_zlib_decode_noheader_buffer O{r.choice((0, max(0, n - 1), n, n + 7))} {B(raw)}")
        return steps
    meta = {}
    b = B(png(r, meta))
    if meta.get("iphone") and r.random() < 0.5:      # r2 item 1: the iPhone flags on an iPhone image
        steps[:0] = ["S stbi_convert_iphone_png_to_rgb I1", f"S stbi_set_unpremultiply_on_load I{r.randint(0, 1)}"]
    for _ in range(r.randint(1, 4)):
        req = r.randint(0, 4)      # r2 item 6 withdrawn: the compare rule's rule 3 holds req_comp to 0..4 (driver.c:289)
        k = r.randrange(14)
        if k <= 2:
            steps.append(f"S stbi_load_from_memory {b} I{req}")
        elif k == 3:
            steps.append(f"S stbi_load_16_from_memory {b} I{req}")
        elif k == 4:
            steps.append(f"S stbi_loadf_from_memory {b} I{req}")
        elif k == 5:
            steps.append(f"S stbi_load_from_callbacks {b} I{req} I{r.choice(CHUNKS)}")
        elif k == 6:
            steps.append(f"S {r.choice(('stbi_load', 'stbi_load_16'))} {b} I{req}")
        elif k == 7:
            steps.append(f"S stbi_load_from_file {b} I{req} I{r.choice((0, 0, 0, 1))}")
        elif k == 8:
            steps.append(f"S stbi_info_from_memory {b}")
        elif k == 9:
            steps.append(f"S stbi_info_from_callbacks {b} I{r.choice(CHUNKS)}")
        elif k == 10:
            steps.append(f"S stbi_is_16_bit_from_memory {b}")
        elif k == 11:
            steps.append(f"S stbi_is_hdr_from_memory {b}")
        elif k == 12:
            steps.append(f"S stbi_info_from_file {b} I0")
        else:
            steps.append("S stbi_failure_reason")
    return steps


# ---- r4: the must-reach cases (Lance's yes on card d-2026-12-18-stb-seed-coverage; DECISIONS #261) ----
# Rehearsal 2 (seeds 4296708933759456058, ...) missed three core regions that rehearsal 1's draw reached, because each
# is reached only by a rare draw (a bit flip, or large_png's shape 4 with a low req). Every seed's script now carries
# MUST_EACH cases of each shape below, at seeded positions inside the n_cases (in place of the case drawn there, not
# on top), each from its own stream random.Random(f"{seed}:{family}:must"), so the cases vary with the seed. The main
# stream still draws every case, so every other case is r3's, unchanged.

def must_plte(r):
    """A palette PNG whose PLTE length is 3n+1 or 3n+2 (<= 768) after a valid IHDR: parse_png_file's "invalid PLTE"
    for pal_len * 3 != length (lib.rs:2615-2616; the C's :5136). Through a memory load or info (both parse PLTE)."""
    depth = r.choice(DEPTHS[3])
    w, h = r.choice((1, 2, 3, 7, 8, 16)), r.choice((1, 2, 3, 8))
    n = r.randrange(256)
    plte = bytes(r.randrange(256) for _ in range(3 * n + r.choice((1, 2))))
    raw = b"".join(b"\x00" + bytes(r.randrange(256) for _ in range(row_bytes(w, depth, 1))) for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, depth, 3, 0, 0, 1 if r.random() < 0.25 else 0)
    b = B(SIG + chunk(b"IHDR", ihdr) + chunk(b"PLTE", plte) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    calls = [f"S stbi_load_from_memory {b} I{r.randint(0, 4)}", f"S stbi_info_from_memory {b}"]
    return [calls[r.randrange(2)]] if r.random() < 0.5 else calls


def must_idat(r):
    """A valid header (IHDR, and a PLTE for a palette image) then an IDAT whose length field is over 2^30: the
    "IDAT size limit" (lib.rs:2685-2686; the C's :5182), checked before its data is read. Through
    stbi_load_from_memory (info returns at the first IDAT, before the check)."""
    color = r.choice(list(DEPTHS))
    depth = r.choice(DEPTHS[color])
    w, h = r.choice((1, 2, 3, 8, 16, 33)), r.choice((1, 2, 7, 16))
    out = SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, color, 0, 0, 0))
    if color == 3:
        out += chunk(b"PLTE", bytes(r.randrange(256) for _ in range(3 * r.randint(1, 256))))
    n = r.randint((1 << 30) + 1, 0xFFFFFFFF)
    out += struct.pack(">I", n) + b"IDAT" + bytes(r.randrange(256) for _ in range(r.randrange(64)))
    return [f"S stbi_load_from_memory {B(out)} I{r.randint(0, 4)}"]


def must_l16(r):
    """large_png's shape 4 (grey depth 1, 32768 x 32768, decoded in full) through stbi_load_16_from_memory at req 0 or
    1: load_16's 8-bit path, whose x * y * channels * 2 overflows (lib.rs:3115-3116; the C's
    stbi__convert_8_to_16, :1206-1212). A req of 3 or 4 stops earlier, in convert_format's size check (rehearsal 2)."""
    return [f"S stbi_load_16_from_memory {B(large_png(r, shape=4))} I{r.randint(0, 1)}"]


# ---- r5 (the reviewer's go after the r4 measurement, build/stb_seedcov_r4_2026-12-18; within DECISIONS #261) ----
# The r4 measurement's 10 draws missed four more regions, each in 1-2 draws: lib.rs:2053 (a block type 3),
# lib.rs:1887 (a literal/length code of 286 or 287), and lib.rs:2807 with :2891 (convert_format's size check, from
# load_common). Each gets a must-reach shape, forced the same way as r4's.

def fixed_literals(b, r, final=0):
    """A fixed-Huffman block header (BFINAL final, BTYPE 01) and 0-8 literals, with no end-of-block: the caller writes
    what comes next. 8-bit codes for 0-143, 9-bit for 144-255 (RFC 1951 3.2.6)."""
    b.put(final, 1)
    b.put(1, 2)
    for _ in range(r.randrange(9)):
        v = r.randrange(256)
        b.huff(0b00110000 + v, 8) if v < 144 else b.huff(0b110010000 + (v - 144), 9)


def must_zcall(r, raw):
    """One zlib call on a deflate stream raw (with the zlib header 78 01 where the call reads one). The error comes
    before any check of the Adler-32, and every output size here holds the <= 8 literals written before it."""
    z = b"\x78\x01" + raw
    k = r.randrange(6)
    if k == 0:
        return f"S stbi_zlib_decode_malloc {B(z)}"
    if k == 1:
        return f"S stbi_zlib_decode_malloc_guesssize {B(z)} I{r.choice((1, 16, 1 << 16))}"
    if k == 2:
        return (f"S stbi_zlib_decode_malloc_guesssize_headerflag {B(z)} I{r.choice((1, 16))} I1" if r.random() < 0.5
                else f"S stbi_zlib_decode_malloc_guesssize_headerflag {B(raw)} I{r.choice((1, 16))} I0")
    if k == 3:
        return f"S stbi_zlib_decode_noheader_malloc {B(raw)}"
    if k == 4:
        return f"S stbi_zlib_decode_buffer O{r.choice((64, 4096))} {B(z)}"
    return f"S stbi_zlib_decode_noheader_buffer O{r.choice((64, 4096))} {B(raw)}"


def must_ztype3(r):
    """A deflate block of type 3 (reserved): parse_zlib's Err(None) (lib.rs:2052-2053; the C's :4494), first or
    after a fixed block of literals. Random bytes after the 3 header bits. Through one stbi_zlib_* call."""
    b = Bits()
    if r.random() < 0.5:
        fixed_literals(b, r)
        b.huff(0, 7)      # end-of-block
    b.put(r.randint(0, 1), 1)
    b.put(3, 2)
    raw = b.done() + bytes(r.randrange(256) for _ in range(r.randrange(8)))
    return [must_zcall(r, raw)]


def must_huff286(r):
    """A fixed-Huffman block whose literal/length symbol is 286 or 287 (8-bit codes 11000110, 11000111; the fixed
    table holds 288 symbols), after 0-8 literals: parse_huffman_block's "bad huffman code" (lib.rs:1886-1887; the
    C's :4335). Random bytes after it. Through one stbi_zlib_* call."""
    b = Bits()
    fixed_literals(b, r, final=r.randint(0, 1))
    b.huff(0b11000000 + r.choice((286, 287)) - 280, 8)
    raw = b.done() + bytes(r.randrange(256) for _ in range(r.randrange(8)))
    return [must_zcall(r, raw)]


def must_cvt(r):
    """large_png's shape 4 (grey depth 1, 32768 x 32768, img_out_n 1, decoded in full) through stbi_load_from_memory
    at req 2, 3 or 4: convert_format's req * x * y overflows (lib.rs:2806-2807), which load_common returns
    (lib.rs:2891; the C's stbi__convert_format, :1763, "outofmem")."""
    return [f"S stbi_load_from_memory {B(large_png(r, shape=4))} I{r.randint(2, 4)}"]


# ---- r6 (the reviewer's go after the #263 measurement, build/stb_seedcov_263_2026-12-19; within DECISIONS #261) ----
# That measurement's draw 9 missed lib.rs:2032 (parse_zlib_header's "no preset dict"), which a case reaches only with a
# zlib header that passes the % 31 check and has FDICT set. zstream's FDICT branch never makes one: it ORs 0x20 into
# the FLG of a 78 xx header, which leaves (CMF * 256 + FLG) % 31 at 1, so that branch is refused earlier as "bad zlib
# header". It stays as it is (changing it would change every r3 case after it); only bit flips reached :2032 before r6.

def must_fdict(r):
    """A zlib header with FDICT set and a valid FCHECK (CMF 0x78, or a random CMF: FDICT is checked before CM), then
    1-8 random bytes (so the header is not at the end of the input): parse_zlib_header's "no preset dict"
    (lib.rs:2031-2032; the C's :4446). Through one stbi_zlib_* call that reads a header."""
    cmf = r.choice((0x78, 0x78, r.randrange(256)))
    flg = r.randrange(4) << 6 | 0x20
    flg |= (31 - (cmf * 256 + flg) % 31) % 31
    z = bytes([cmf, flg]) + bytes(r.randrange(256) for _ in range(r.randint(1, 8)))
    k = r.randrange(4)
    if k == 0:
        return [f"S stbi_zlib_decode_malloc {B(z)}"]
    if k == 1:
        return [f"S stbi_zlib_decode_malloc_guesssize {B(z)} I{r.choice((1, 16, 1 << 16))}"]
    if k == 2:
        return [f"S stbi_zlib_decode_malloc_guesssize_headerflag {B(z)} I{r.choice((1, 16))} I1"]
    return [f"S stbi_zlib_decode_buffer O{r.choice((0, 64, 4096))} {B(z)}"]


# ---- r6b (the reviewer's ruling after r6's one-seed dev check, build/stb_r6_devcheck_2026-12-19; within #261) ----
# That check (one seed, 1698048093529911052) missed lib.rs:2035, :2374 and :2586, which every 5-seed draw of the #263
# measurement covered. By a static count over that measurement's 50 seeds (build/stb_fdict_diag_2026-12-19,
# counts_r6b_v2.txt; not of record), 14, 5 and 13 of the 50 seeds hold no step that reaches them. Each gets a cheap
# must-reach shape, forced the same way. (r2's IHDR variation k == 4 sets the compression method to 1 or 255 whenever it
# sets a filter method, so it never reaches :2586: "bad comp method" comes first.)

def zhdr_call(r, z):
    """One stbi_zlib_* call that reads the zlib header of z (as must_fdict's calls)."""
    k = r.randrange(4)
    if k == 0:
        return f"S stbi_zlib_decode_malloc {B(z)}"
    if k == 1:
        return f"S stbi_zlib_decode_malloc_guesssize {B(z)} I{r.choice((1, 16, 1 << 16))}"
    if k == 2:
        return f"S stbi_zlib_decode_malloc_guesssize_headerflag {B(z)} I{r.choice((1, 16))} I1"
    return f"S stbi_zlib_decode_buffer O{r.choice((0, 64, 4096))} {B(z)}"


def must_badcm(r):
    """A zlib header with FDICT clear, a valid FCHECK and a compression method other than 8, then 1-8 random bytes:
    parse_zlib_header's "bad compression" (lib.rs:2034-2035; the C's :4447)."""
    cmf = r.randrange(16) << 4 | r.choice([m for m in range(16) if m != 8])
    flg = r.randrange(4) << 6
    flg |= (31 - (cmf * 256 + flg) % 31) % 31
    return [zhdr_call(r, bytes([cmf, flg]) + bytes(r.randrange(256) for _ in range(r.randint(1, 8))))]


def must_badfilter(r):
    """A small PNG whose IHDR passes every check before the filter method (valid dimensions, depth and colour type,
    compression method 0), with a filter method of 1-255: parse_png_file's "bad filter method" (lib.rs:2585-2586; the
    C's :5116). A zlib IDAT and IEND follow. Through stbi_load_from_memory (req 0-4) or stbi_info_from_memory."""
    color = r.choice(list(DEPTHS))
    depth = r.choice(DEPTHS[color])
    w, h = r.choice((1, 2, 3, 8, 33)), r.choice((1, 2, 7, 16))
    ihdr = struct.pack(">IIBBBBB", w, h, depth, color, 0, r.randint(1, 255), r.randint(0, 1))
    b = SIG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(r.randrange(64)))) + chunk(b"IEND", b"")
    if r.random() < 0.5:
        return [f"S stbi_info_from_memory {B(b)}"]
    return [f"S stbi_load_from_memory {B(b)} I{r.randint(0, 4)}"]


def must_ilace(r):
    """large_png's shape 2 header (grey depth 1 with tRNS, 32768 x 32768, interlaced: out_n 2) with a tiny zlib IDAT
    in place of the full one: create_png_image's x * y * out_bytes overflows before any pass is decoded
    (lib.rs:2372-2374; the C's stbi__create_png_image, :4871-4872, "outofmem"). Through stbi_load_from_memory (req 0-4) or
    stbi_load_16_from_memory (req 0-1); about 0.3 ms on each side (build/stb_r6b_diag_2026-12-19)."""
    ihdr = struct.pack(">IIBBBBB", 32768, 32768, 1, 0, 0, 0, 1)
    b = (SIG + chunk(b"IHDR", ihdr) + chunk(b"tRNS", bytes([0, r.randint(0, 1)]))
         + chunk(b"IDAT", zlib.compress(bytes(r.randint(1, 64)))) + chunk(b"IEND", b""))
    if r.random() < 0.5:
        return [f"S stbi_load_16_from_memory {B(b)} I{r.randint(0, 1)}"]
    return [f"S stbi_load_from_memory {B(b)} I{r.randint(0, 4)}"]


MUST_EACH = 2      # cases of each must-reach shape per seed's script
MUST = {"zlib_png": (must_plte, must_idat, must_l16, must_ztype3, must_huff286, must_cvt, must_fdict,
                     must_badcm, must_badfilter, must_ilace)}      # r5: 4-6; r6: 7; r6b: the last 3

CASE = {"zlib_png": case_zlib_png}


def generate(seed, n_cases, families=("zlib_png",)):
    """The script for `families`, n_cases each: a function of the seed alone. Each family's cases come from its own
    stream (random.Random(f"{seed}:{family}")) and its own case range, so adding a family never changes another's.
    r4: forced(seed, family, n_cases) puts the family's must-reach cases at their positions, in place of the case drawn
    there (the main stream still draws it, so every other case is unchanged)."""
    if not 0 < n_cases <= RANGE:
        raise ValueError(f"n_cases must be 1..{RANGE} (a family's case range)")
    out = []
    for fam in families:
        r = random.Random(f"{seed}:{fam}")
        base = FAMILIES[fam]
        must = forced(seed, fam, n_cases)
        for i in range(n_cases):
            out.append(f"C {base + i}")
            steps = CASE[fam](r)
            out += must.get(i, steps)
    return "\n".join(out) + "\n"


def forced(seed, fam, n_cases):
    """r4: {case index: steps} for the family's must-reach shapes, MUST_EACH of each, at positions drawn from the
    family's own must stream (min(n_cases, the number of forced cases) of them; with n_cases >= the number of
    shapes (10 at r6b) every shape is there). Shapes go round-robin over the drawn positions."""
    makers = MUST.get(fam, ())
    if not makers:
        return {}
    rm = random.Random(f"{seed}:{fam}:must")
    pos = rm.sample(range(n_cases), min(n_cases, len(makers) * MUST_EACH))
    return {p: makers[k % len(makers)](rm) for k, p in enumerate(pos)}


def corpus_inputs(stb_dir):
    """The pinned upstream images (tests/pngsuite and tests/pbm at 2c980bb), checked against corpora/stb/SHA256SUMS;
    ValueError naming the first missing or changed file. Returns [(relative path, bytes)] in SHA256SUMS order."""
    root = pathlib.Path(stb_dir)
    out = []
    for line in CORPUS_SUMS.read_text().splitlines():
        want, rel = line.split("  ", 1)
        f = root / rel
        if not f.is_file() or f.is_symlink():
            raise ValueError(f"the stb corpus: {rel} is missing")
        b = f.read_bytes()
        if hashlib.sha256(b).hexdigest() != want:
            raise ValueError(f"the stb corpus: {rel} differs from the pinned sha256")
        out.append((rel, b))
    return out


def corpus_script(inputs, start=1_000_000):      # past every family range (10 x 100,000); the driver takes < 1 << 20
    """The corpus as a script: each file through the memory loader at req_comp 0 and 4, the 16-bit loader, and info."""
    out = []
    for i, (_, b) in enumerate(inputs):
        out.append(f"C {start + i}")
        out += [f"S stbi_load_from_memory {B(b)} I0", f"S stbi_load_from_memory {B(b)} I4",
                f"S stbi_load_16_from_memory {B(b)} I0", f"S stbi_info_from_memory {B(b)}"]
    return "\n".join(out) + "\n"
