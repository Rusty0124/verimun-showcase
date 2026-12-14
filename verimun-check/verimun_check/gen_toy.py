"""BV1's input generator for the toy (T-B6): seeded call scripts for driver/toy/driver.c.

Written from toy.h only (its four prototypes and comments): Adler-32 over any bytes; UTF-8 validation (overlong forms,
surrogates, code points above U+10FFFF, truncated sequences, stray continuation bytes); run-length encoding of runs up
to and past 255; decoding of valid streams, odd lengths, zero counts and outputs that do not fit. Capacities are swept
around the exact output size. The same seed always gives the same script.
"""
import random


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)

    def data(self):
        r = self.r
        k = r.random()
        if k < 0.2:
            return bytes(r.getrandbits(8) for _ in range(r.choice([0, 1, 2, 5, 16, 100, 1000])))
        if k < 0.4:      # runs
            out = bytearray()
            for _ in range(r.randint(0, 6)):
                out += bytes([r.getrandbits(8)]) * r.choice([1, 2, 3, 254, 255, 256, 511, 600])
            return bytes(out)
        if k < 0.7:
            return self.utf8()
        if k < 0.8:      # Adler-32's block boundary
            return bytes([0xFF]) * r.choice([5551, 5552, 5553, 11104, 20000])
        return bytes(r.choice(b"abc\x00\xff") for _ in range(r.randint(0, 50)))

    def utf8(self):
        r = self.r
        parts = []
        for _ in range(r.randint(0, 12)):
            x = r.random()
            if x < 0.5:
                cp = r.choice([0x41, 0x7F, 0x80, 0x7FF, 0x800, 0xFFFF, 0x10000, 0x10FFFF, 0xE9, 0x20AC, 0x1F600,
                               r.randint(0, 0x10FFFF)])
                if 0xD800 <= cp <= 0xDFFF:
                    cp = 0x41
                parts.append(chr(cp).encode("utf-8"))
            else:
                parts.append(r.choice([b"\xC0\x80", b"\xC1\xBF", b"\xE0\x80\x80", b"\xF0\x80\x80\x80", b"\xED\xA0\x80",
                                       b"\xED\xBF\xBF", b"\xF4\x90\x80\x80", b"\xF5\x80\x80\x80", b"\x80", b"\xBF",
                                       b"\xC2", b"\xE2\x82", b"\xF0\x9F\x98", b"\xFE", b"\xFF", b"\xF8\x88\x80\x80\x80"]))
        return b"".join(parts)

    def rle_stream(self):
        r = self.r
        x = r.random()
        pairs = bytearray()
        for _ in range(r.randint(0, 8)):
            pairs += bytes([r.choice([1, 2, 7, 255, r.randint(1, 255)]), r.getrandbits(8)])
        if x < 0.15 and pairs:
            pairs = pairs[:-1]                        # odd length
        elif x < 0.3:
            pairs += bytes([0, r.getrandbits(8)])     # a zero count
        return bytes(pairs)


def encoded_len(data):
    o, i = 0, 0
    while i < len(data):
        run = 1
        while i + run < len(data) and data[i + run] == data[i] and run < 255:
            run += 1
        o += 2
        i += run
    return o


def decoded_len(stream):
    return sum(stream[i] for i in range(0, len(stream) - 1, 2))


def generate(seed, n_cases, max_steps=12):
    g = Gen(seed)
    r = g.r
    out = []
    for i in range(n_cases):
        out.append(f"C {i}")
        for _ in range(r.randint(1, max_steps)):
            f = r.choice(["toy_checksum", "toy_utf8_valid", "toy_rle_encode", "toy_rle_decode", "toy_rle_encode",
                          "toy_rle_decode"])
            if f in ("toy_checksum", "toy_utf8_valid"):
                d = g.data()
                out.append(f"S {f} B{len(d)}:{d.hex()}")
                continue
            if f == "toy_rle_encode":
                d = g.data()
                need = encoded_len(d)
            else:
                d = g.rle_stream() if r.random() < 0.8 else g.data()
                need = decoded_len(d)
            cap = max(0, need + r.choice([-3, -2, -1, 0, 0, 0, 1, 2, 10, -need]))
            out.append(f"S {f} B{len(d)}:{d.hex()} Z{cap}")
        out.append("D")
    return "\n".join(out) + "\n"
