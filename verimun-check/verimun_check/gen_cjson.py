"""BV1's input generator for cJSON (QB2 (c), RD4-7): seeded call scripts for the driver (driver/cjson/driver.c).

Written from the buyer-side upstream only (cJSON.h, cJSON.c, README) and the compare rule's section 4 (domains) and
section 5 (the behaviours to reach). No seller file is read. A bundle's API description may only add inputs to it,
never narrow it (RD4-7); v1 adds none.

generate(seed, n_cases) returns the script text. The same seed always gives the same script (T-B7). The driver, not
this generator, enforces the domain: an argument outside it is a recorded skip, so this generator may be loose.
"""
import random
import re
import struct

# every function the header declares (cJSON.h, 1.7.19), with how its arguments are drawn
NODE_RETURNING = {
    "cJSON_Parse", "cJSON_ParseWithLength", "cJSON_ParseWithOpts", "cJSON_ParseWithLengthOpts", "cJSON_GetArrayItem",
    "cJSON_GetObjectItem", "cJSON_GetObjectItemCaseSensitive", "cJSON_CreateNull", "cJSON_CreateTrue",
    "cJSON_CreateFalse", "cJSON_CreateBool", "cJSON_CreateNumber", "cJSON_CreateString", "cJSON_CreateRaw",
    "cJSON_CreateArray", "cJSON_CreateObject", "cJSON_CreateStringReference", "cJSON_CreateObjectReference",
    "cJSON_CreateArrayReference", "cJSON_CreateIntArray", "cJSON_CreateFloatArray", "cJSON_CreateDoubleArray",
    "cJSON_CreateStringArray", "cJSON_DetachItemViaPointer", "cJSON_DetachItemFromArray",
    "cJSON_DetachItemFromObject", "cJSON_DetachItemFromObjectCaseSensitive", "cJSON_Duplicate",
    "cJSON_AddNullToObject", "cJSON_AddTrueToObject", "cJSON_AddFalseToObject", "cJSON_AddBoolToObject",
    "cJSON_AddNumberToObject", "cJSON_AddStringToObject", "cJSON_AddRawToObject", "cJSON_AddObjectToObject",
    "cJSON_AddArrayToObject",
}
BLOCK = object()      # pick()'s marker for a fan-out block (BV1-I1 G1, G2): a list of steps
IS_FNS = ["cJSON_IsInvalid", "cJSON_IsFalse", "cJSON_IsTrue", "cJSON_IsBool", "cJSON_IsNull", "cJSON_IsNumber",
          "cJSON_IsString", "cJSON_IsArray", "cJSON_IsObject", "cJSON_IsRaw"]
INTS = [0, 1, -1, 2, 3, 5, 6, 7, 8, 10, 100, 2**31 - 1, -2**31, 2**31 - 2, -2**31 + 1, 255, 256, 65535]
D = lambda x: struct.unpack("<Q", struct.pack("<d", x))[0]
DOUBLES = [D(0.0), D(-0.0), D(1.0), D(-1.0), D(0.5), D(1e300), D(-1e300), D(1e-300), D(5e-324), D(-5e-324),
           D(2.2250738585072014e-308), D(1.7976931348623157e308), 0x7ff0000000000000, 0xfff0000000000000,
           0x7ff8000000000000, 0x7ff8000000000001, 0xfff8000000000000, 0x7ff0000000000001, D(2147483647.0),
           D(2147483648.0), D(-2147483648.0), D(-2147483649.0), D(2147483647.5), D(9007199254740993.0), D(1 / 3),
           D(0.1), D(123456789.123456789), D(1e15), D(1e16), D(1e17), D(1e21), D(-1e-7), D(100.0), D(6.0),
           D(0.30000000000000004), D(1.0000000000000002)]
KEYS = [b"a", b"A", b"b", b"key", b"Key", b"KEY", b"", b"\xc3\xa9", b"\xc3\x89", b"x y", b"\x01", b"k\"q", b"0", b"a\\b",
        b"\xff", b"long" * 20]
STRINGS = [b"", b"hello", b"\"quoted\"", b"back\\slash", b"\x01\x02\x1f", b"tab\there", b"\xc3\xa9\xe2\x82\xac",
           b"\xf0\x9f\x98\x80", b"\xff\xfe", b"\xed\xa0\x80", b"/", b"\x7f", b"a" * 300, b"null", b"1e5"]


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)
        self.budget = 0
        self.dirty = False

    # ---- values ----
    def int(self):
        r = self.r
        return r.choice(INTS) if r.random() < 0.7 else r.randint(-2**31, 2**31 - 1)

    def small(self):
        return self.r.choice([0, 1, 2, 3, 4, 5, 6, 6, 7, 8, 10, -1, 12, 20])

    def dbits(self):
        r = self.r
        x = r.random()
        if x < 0.55:
            return r.choice(DOUBLES)
        if x < 0.8:
            return D(r.choice([r.uniform(-1e6, 1e6), r.randint(-10**12, 10**12), r.random() * 10 ** r.randint(-320, 308)]))
        return r.getrandbits(64)

    def bytes_str(self, n=None):
        r = self.r
        x = r.random()
        if x < 0.35:
            return r.choice(STRINGS)
        if x < 0.55:
            return r.choice(KEYS)
        n = n if n is not None else r.choice([0, 1, 2, 5, 16, 64, 200])
        alpha = r.choice([b"abcxyzABC_ 0123", bytes(range(32, 127)), bytes(range(1, 256)), b"\\\"/bfnrtu"])
        return bytes(r.choice(alpha) for _ in range(n)).replace(b"\0", b"")

    # ---- JSON text (rule 5.3, 5.4, 5.12) ----
    def num_text(self):
        r = self.r
        if self.dirty and r.random() < 0.08:      # forms the C rejects or reads oddly (rule 5.3)
            return r.choice([b"01", b"1.", b".5", b"-", b"1e", b"+1", b"Infinity", b"NaN", b"0x10", b"1_0"])
        if r.random() < 0.4:
            return r.choice([b"0", b"-0", b"1", b"-1", b"6", b"1.5", b"1e5", b"1E+2", b"1e-2", b"1.0000000000000002",
                             b"123456789012345678901234567890", b"2147483647", b"2147483648", b"-2147483649", b"1e400",
                             b"-1e400", b"4.9e-324", b"0.1", b"1e-400", b"9" * 70, b"-.5", b"-.0e1",
                             b"1e12345678901", b"1e-12345678901", b"1e0000000000002"])
        return repr(r.choice([r.uniform(-1e9, 1e9), float(r.randint(-10**6, 10**6)), r.random()])).encode()

    def str_text(self):
        r = self.r
        body = self.bytes_str()
        out = bytearray()
        for c in body:
            if c in b'"\\' or c < 0x20 and r.random() < 0.8:
                out += b"\\" + (bytes([c]) if c in b'"\\' else b"u%04x" % c)
            else:
                out.append(c)
        if r.random() < 0.15:
            out += r.choice([b"\\u00e9", b"\\ud83d\\ude00", b"\\u0000", b"\\n\\t\\/\\b\\f\\r", b"\\uE000",
                             b"\\uffff", b"\\u07ff", b"\\u0800", b"\\udbff\\udfff",
                             b"\\ud83d", b"\\ude00", b"\\u00", b"\\uZZZZ", b"\\x", b"\\ud83dabcdefg", b"\\ud83d\\u0041",
                             b"\\ud83d\\uE000", b"\\udc00", b"\\ud83d\\nabcde"][:19 if self.dirty and r.random() < 0.3 else 9])      # rule 5.3
        return b'"' + bytes(out) + b'"'

    def value_text(self, depth=0, container=False):
        r = self.r
        x = r.random() * (0.65 if container else 1.0) + (0.35 if container else 0.0)
        self.budget -= 1
        if depth > 6 or self.budget <= 0 or x < 0.35:
            return r.choice([self.num_text, self.str_text, lambda: r.choice([b"true", b"false", b"null"])])()
        ws = lambda: r.choice([b"", b"", b" ", b"\n\t ", b"\r"])
        if x < 0.7:
            n = self.small() if r.random() < 0.8 else r.randint(0, 40)
            return b"[" + b",".join(ws() + self.value_text(depth + 1) + ws() for _ in range(max(n, 0))) + b"]"
        n = self.small() if r.random() < 0.8 else r.randint(0, 30)
        items = []
        for _ in range(max(n, 0)):
            k = r.choice(KEYS) if r.random() < 0.6 else self.bytes_str(3)
            kt = b'"' + k.replace(b"\\", b"\\\\").replace(b'"', b'\\"') + b'"'
            items.append(ws() + kt + ws() + b":" + ws() + self.value_text(depth + 1))
        return b"{" + b",".join(items) + b"}"

    def json_text(self):
        r = self.r
        x = r.random()
        if x < 0.03:      # a string the buffer ends inside, or with a bad escape (rule 5.3)
            return r.choice([b'"abc', b'["ab', b'{"k":"v', b'"a\\', b'"\\q"', b'["\\x"]', b'{"\\c":1}',
                             b'"ok', b'["\\u12"]'])
        if x < 0.06:
            d = r.choice([999, 1000, 1001, 1500])
            open_, close = r.choice([(b"[", b"]"), (b'{"a":', b"}")])
            return open_ * d + b"1" + close * d
        self.budget = r.choice([8, 30, 120, 600])      # nodes per text, so nesting cannot explode
        self.dirty = r.random() < 0.25                  # a text that may hold tokens the C rejects
        t = self.value_text(container=r.random() < 0.85)
        y = r.random()
        if y < 0.06 and t:
            t = t[:r.randint(0, len(t))]                          # truncated
        elif y < 0.11 and t:
            i = r.randint(0, len(t))
            t = t[:i] + bytes([r.randint(0, 255)]) + t[i:]        # one byte inserted
        elif y < 0.14:
            t = b"\xef\xbb\xbf" + t                              # a BOM
        elif y < 0.19:
            t = t + r.choice([b" ", b"x", b" 1", b"\n", b"]"])    # trailing data
        elif y < 0.22:
            t = r.choice([b" ", b"\t\n", b"\x01"]) + t
        return t.replace(b"\0", b"") if r.random() < 0.97 else t

    # ---- BV1-I1 G3: a valid JSON document, built directly, then a trailer (whitespace, NUL, junk) ----
    DOC_NUM = re.compile(rb"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?")
    TRAIL_WS = b" \t\n\r"

    def doc_scalar(self):
        r = self.r
        x = r.random()
        if x < 0.35:
            t = r.choice([b"0", b"-0", b"1", b"-1", b"6", b"1.5", b"1e5", b"1E+2", b"1e-2", b"2147483648", b"1e400",
                          b"4.9e-324", b"0.1", b"123456789012345678901234567890",
                          repr(r.uniform(-1e9, 1e9)).encode(), str(r.randint(-10**6, 10**6)).encode()])
            return t if self.DOC_NUM.fullmatch(t) else b"0"
        if x < 0.75:
            return self.doc_str(r.choice(STRINGS + KEYS))
        return r.choice([b"true", b"false", b"null"])

    @staticmethod
    def doc_str(b):
        try:
            b.decode("utf-8")
        except UnicodeDecodeError:
            b = b"x"
        out = bytearray()
        for c in b:
            out += b"\\" + bytes([c]) if c in b'"\\' else (b"\\u%04x" % c if c < 0x20 else bytes([c]))
        return b'"' + bytes(out) + b'"'

    def doc_text(self):
        """G3: an object or array at the top, maximum nesting depth drawn uniformly from 1-6, keys and values from the
        tables, optional whitespace inside; then a trailer: none, 1-4 whitespace bytes, a NUL, whitespace + NUL +
        whitespace, or whitespace + junk."""
        r = self.r
        depth = r.randint(1, 6)
        top_obj = r.random() < 0.5
        ws = lambda: r.choice([b"", b"", b" ", b"\n", b"\t ", b"\r\n"])
        run = lambda: bytes(r.choice(self.TRAIL_WS) for _ in range(r.randint(1, 4)))

        def cont(level, deep):      # a container at nesting level `level`; deep: one child path reaches `depth`
            obj = top_obj if level == 1 else r.random() < 0.5
            n = r.choice([1, 1, 2, 3, 4]) if deep and level < depth else r.choice([0, 1, 2, 3])
            spine = r.randrange(n) if deep and level < depth else -1
            items = []
            for i in range(n):
                if i == spine:
                    v = cont(level + 1, True)
                elif level < depth and r.random() < 0.3:
                    v = cont(level + 1, False)
                else:
                    v = self.doc_scalar()
                if obj:
                    v = self.doc_str(r.choice(KEYS)) + ws() + b":" + ws() + v
                items.append(ws() + v + ws())
            return (b"{" if obj else b"[") + b",".join(items) + (b"}" if obj else b"]")

        t = cont(1, True)
        tr = r.choice([lambda: b"", run, lambda: b"\0", lambda: run() + b"\0" + run(),
                       lambda: run() + r.choice([b"x", b",", b"}", b"]", b"0"])])()
        return t + tr

    def minify_text(self):
        r = self.r
        t = self.json_text()
        cs = [b"/* c */", b"// line\n", b"/* unterminated", b"/", b"//", b'"a\\\\"', b'"in /* str */ "']
        for _ in range(r.randint(0, 3)):
            i = r.randint(0, len(t))
            t = t[:i] + r.choice(cs) + t[i:]
        return t.replace(b"\0", b"")

    # ---- tokens ----
    def S(self, b):
        return "S" + b.hex()

    def strtok(self, null_p=0.08):
        return "N" if self.r.random() < null_p else self.S(self.bytes_str())

    def keytok(self, null_p=0.06):
        r = self.r
        if r.random() < null_p:
            return "N"
        return self.S(r.choice(KEYS) if r.random() < 0.8 else self.bytes_str(4))

    def F(self):
        return "F%016x" % self.dbits()


def script_case(g, i, max_steps=45):      # BV1-I1 E2.2: 40 to 50; E3.1: 50 to 45
    r = g.r
    lines = [f"C {i}"]
    nodes = []          # steps that may have returned a node
    containers = []     # of those, the ones likely to be an array or an object
    steps = []

    def h(null_p=0.05, want_container=False):
        if not nodes or r.random() < null_p:
            return "N"
        pool = containers if (want_container and containers and r.random() < 0.8) else nodes
        # favour recent handles
        return "H%d" % (pool[-1 - min(int(r.expovariate(0.4)), len(pool) - 1)])

    def hc(null_p=0.05):
        return h(null_p, True)

    if r.random() < 0.2:
        steps.append(("cJSON_InitHooks", ["K" + r.choice(["cc", "c-", "-c", "--", "N"])]))
    n = r.randint(3, max_steps)

    def pick():
        x = r.random()
        if x < 0.12:                       # parse (BV1-I1 E3.1: 0.18 to 0.12)
            if r.random() < 0.03:          # a NULL text: one step (there is no text to fan out)
                f = r.choice(["cJSON_Parse", "cJSON_ParseWithLength", "cJSON_ParseWithOpts", "cJSON_ParseWithLengthOpts"])
                a = ["N"] if f in ("cJSON_Parse", "cJSON_ParseWithOpts") else ["N", "Z%d" % r.choice([0, 5])]
                if f.endswith("Opts"):
                    a += [r.choice(["O", "O", "N"]), "I%d" % r.choice([0, 1, 1, 2, -1])]
                return f, a
            t = g.doc_text() if r.random() < 0.30 else g.json_text()      # BV1-I1 G3: exactly 30% of parse texts
            return BLOCK, parse_forms(t)
        if x < 0.30:                       # read accessors and predicates
            f = r.choice(["cJSON_GetArraySize", "cJSON_GetArrayItem", "cJSON_GetObjectItem",
                          "cJSON_GetObjectItemCaseSensitive", "cJSON_HasObjectItem", "cJSON_GetStringValue",
                          "cJSON_GetNumberValue", "cJSON_IsInvalid", "cJSON_GetArrayItem", "cJSON_GetArraySize"])
            # BV1-I1 E2.1: one entry (cJSON_IsInvalid) stands for G2's block of all ten Is*, so the block takes the
            # weight of the one read-list entry it replaces
            if f == "cJSON_GetArrayItem":
                return f, [hc(), "I%d" % r.choice([0, 1, 2, 3, 4, 5, 6, 7, -1, 100, g.int()])]
            if f in ("cJSON_GetObjectItem", "cJSON_GetObjectItemCaseSensitive", "cJSON_HasObjectItem"):
                return f, [hc(), g.keytok()]
            if f in IS_FNS:                # BV1-I1 G2: all ten Is* on one handle, one after another
                hd = h()
                return BLOCK, [(x, [hd]) for x in r.sample(IS_FNS, len(IS_FNS))]
            return f, [hc() if f == "cJSON_GetArraySize" else h()]
        if x < 0.40:                       # printing
            f = r.choice(["cJSON_Print", "cJSON_PrintUnformatted", "cJSON_PrintBuffered", "cJSON_PrintPreallocated",
                          "cJSON_PrintPreallocated"])
            if f == "cJSON_PrintBuffered":
                return f, [hc(), "I%d" % r.choice([-1, 0, 1, 5, 64, 4096]), "I%d" % r.choice([0, 1])]
            if f == "cJSON_PrintPreallocated":
                if r.random() < 0.8:
                    return f, [h(), "J%d" % r.choice([-2, -1, 0, 1, 2, 3, 4, 5, 6, -3, -5, -10, -30, -100, -r.randint(1, 600)]), "I%d" % r.choice([0, 1])]
                if r.random() < 0.15:
                    return f, [h(), "N", "I0", "I%d" % r.choice([0, 1])]      # a NULL buffer, length 0
                ln = r.choice([0, 1, 5, 20, 200])
                return f, [h(), "P%d" % ln, "I%d" % r.choice([ln, ln, -1, 0]), "I%d" % r.choice([0, 1])]
            return f, [h()]
        if x < 0.58:                       # constructors
            f = r.choice(["cJSON_CreateNull", "cJSON_CreateTrue", "cJSON_CreateFalse", "cJSON_CreateBool",
                          "cJSON_CreateNumber", "cJSON_CreateString", "cJSON_CreateRaw", "cJSON_CreateArray",
                          "cJSON_CreateObject", "cJSON_CreateStringReference", "cJSON_CreateObjectReference",
                          "cJSON_CreateArrayReference", "cJSON_CreateIntArray", "cJSON_CreateFloatArray",
                          "cJSON_CreateDoubleArray", "cJSON_CreateStringArray", "cJSON_Duplicate", "cJSON_CreateArray",
                          "cJSON_CreateObject"])
            if f == "cJSON_CreateBool":
                return f, ["I%d" % r.choice([0, 1, 2, -1])]
            if f == "cJSON_CreateNumber":
                return f, [g.F()]
            if f in ("cJSON_CreateString", "cJSON_CreateRaw", "cJSON_CreateStringReference"):
                return f, [g.strtok()]
            if f in ("cJSON_CreateObjectReference", "cJSON_CreateArrayReference"):
                return f, [h()]
            if f == "cJSON_Duplicate":
                return f, [h(), "I%d" % r.choice([0, 1, 1, 2])]
            if f.endswith("Array") and f != "cJSON_CreateArray":
                m = max(g.small(), 0) if r.random() < 0.85 else r.randint(0, 50)
                cnt = r.choice([m, m, m, max(m - 1, 0), 0, -1])
                if r.random() < 0.04:
                    return f, ["N", "I%d" % r.choice([0, 1])]
                if f == "cJSON_CreateIntArray":
                    return f, ["A%d:%s" % (m, ",".join(str(g.int()) for _ in range(m))), "I%d" % cnt]
                if f == "cJSON_CreateFloatArray":
                    return f, ["R%d:%s" % (m, ",".join("%08x" % r.getrandbits(32) if r.random() < 0.3 else "%08x" % struct.unpack("<I", struct.pack("<f", r.uniform(-1e6, 1e6)))[0] for _ in range(m))), "I%d" % cnt]
                if f == "cJSON_CreateDoubleArray":
                    return f, ["Q%d:%s" % (m, ",".join("%016x" % g.dbits() for _ in range(m))), "I%d" % cnt]
                return f, ["T%d:%s" % (m, ",".join("-" if r.random() < 0.05 else g.bytes_str().hex() for _ in range(m))), "I%d" % cnt]
            return f, []
        if x < 0.90:                       # mutators
            f = r.choice(["cJSON_AddItemToArray", "cJSON_AddItemToObject", "cJSON_AddItemToObjectCS",
                          "cJSON_AddItemReferenceToArray", "cJSON_AddItemReferenceToObject", "cJSON_DetachItemViaPointer",
                          "cJSON_DetachItemFromArray", "cJSON_DeleteItemFromArray", "cJSON_DetachItemFromObject",
                          "cJSON_DetachItemFromObjectCaseSensitive", "cJSON_DeleteItemFromObject",
                          "cJSON_DeleteItemFromObjectCaseSensitive", "cJSON_InsertItemInArray",
                          "cJSON_ReplaceItemViaPointer", "cJSON_ReplaceItemInArray", "cJSON_ReplaceItemInObject",
                          "cJSON_ReplaceItemInObjectCaseSensitive", "cJSON_AddNullToObject", "cJSON_AddTrueToObject",
                          "cJSON_AddFalseToObject", "cJSON_AddBoolToObject", "cJSON_AddNumberToObject",
                          "cJSON_AddStringToObject", "cJSON_AddRawToObject", "cJSON_AddObjectToObject",
                          "cJSON_AddArrayToObject", "cJSON_SetNumberHelper", "cJSON_SetValuestring", "cJSON_Delete",
                          "cJSON_AddItemToArray", "cJSON_AddItemToObject"])
            idx = lambda: "I%d" % r.choice([0, 1, 2, 5, 6, -1, 50, g.int()])
            if f in ("cJSON_AddItemToArray", "cJSON_AddItemReferenceToArray"):
                c, it = hc(), h()
                if f == "cJSON_AddItemReferenceToArray" and it == c and r.random() < 0.9:      # a self-reference makes
                    it = h()                                                                  # the C recurse forever
                return f, [c, it]
            if f in ("cJSON_AddItemToObject", "cJSON_AddItemToObjectCS", "cJSON_AddItemReferenceToObject"):
                c, it = hc(), h()
                if f == "cJSON_AddItemReferenceToObject" and it == c and r.random() < 0.9:
                    it = h()
                return f, [c, g.keytok(), it]
            if f == "cJSON_DetachItemViaPointer":
                return f, [h(), h()]
            if f in ("cJSON_DetachItemFromArray", "cJSON_DeleteItemFromArray"):
                return f, [hc(), idx()]
            if "FromObject" in f:
                return f, [hc(), g.keytok()]
            if f in ("cJSON_InsertItemInArray", "cJSON_ReplaceItemInArray"):
                return f, [hc(), idx(), h()]
            if f == "cJSON_ReplaceItemViaPointer":
                return f, [h(), h(), h()]
            if f.startswith("cJSON_ReplaceItemInObject"):
                return f, [h(), g.keytok(), h()]
            if f in ("cJSON_AddBoolToObject",):
                return f, [h(), g.keytok(), "I%d" % r.choice([0, 1, 2])]
            if f == "cJSON_AddNumberToObject":
                return f, [h(), g.keytok(), g.F()]
            if f in ("cJSON_AddStringToObject", "cJSON_AddRawToObject"):
                return f, [h(), g.keytok(), g.strtok()]
            if f.startswith("cJSON_Add") and f.endswith("ToObject"):
                return f, [h(), g.keytok()]
            if f == "cJSON_SetNumberHelper":
                return f, [h(0), g.F()]
            if f == "cJSON_SetValuestring":
                return f, [h(), g.strtok()]
            return f, [h()]                # Delete
        f = r.choice(["cJSON_Compare", "cJSON_Minify", "cJSON_GetErrorPtr", "cJSON_Version", "cJSON_malloc",
                      "cJSON_free", "cJSON_Compare"])
        if f == "cJSON_Compare":
            return f, [h(), h(), "I%d" % r.choice([0, 1])]
        if f == "cJSON_Minify":
            return f, ["N" if r.random() < 0.03 else "W" + g.minify_text().hex()]
        if f == "cJSON_malloc":
            return f, ["Z%d" % r.choice([0, 1, 16, 4096])]
        if f == "cJSON_free":
            return f, ["N"]
        return f, []

    CONTAINER = {"cJSON_CreateArray", "cJSON_CreateObject", "cJSON_CreateIntArray", "cJSON_CreateFloatArray",
                 "cJSON_CreateDoubleArray", "cJSON_CreateStringArray", "cJSON_AddObjectToObject",
                 "cJSON_AddArrayToObject", "cJSON_Duplicate", "cJSON_CreateObjectReference", "cJSON_CreateArrayReference"}

    def note(f, a):
        k = len(steps)
        steps.append((f, a))
        if f in NODE_RETURNING:
            nodes.append(k)
            if f in CONTAINER or (f.startswith("cJSON_Parse") and a and a[0] != "N"
                                  and bytes.fromhex(a[0].split(":")[-1].lstrip("SB") or "")[:1] in (b"[", b"{")):
                containers.append(k)

    def parse_forms(t):
        """BV1-I1 G1: the ten parse forms of one text, in an order drawn from the seed: Parse(t'),
        ParseWithLength(t, cut), and ParseWithOpts(t') and ParseWithLengthOpts(t, cut) with slot O and N, each with
        require 0 and r (r drawn from 1, 2, -1). t' is t without NUL bytes; cut is drawn as before."""
        tp = t.replace(b"\0", b"")
        ln = len(t)
        cut = r.choice([ln, ln, ln, max(ln - 1, 0), r.randint(0, ln), 0, min(ln, r.randint(1, 5))])
        rq = r.choice([1, 2, -1])
        b = ["B%d:%s" % (ln, t.hex()), "Z%d" % cut]
        forms = [("cJSON_Parse", [g.S(tp)]), ("cJSON_ParseWithLength", list(b))]
        for slot in ("O", "N"):
            for q in (0, rq):
                forms.append(("cJSON_ParseWithOpts", [g.S(tp), slot, "I%d" % q]))
                forms.append(("cJSON_ParseWithLengthOpts", b + [slot, "I%d" % q]))
        r.shuffle(forms)
        return forms

    def note_parse(t):
        """The ten forms of t, noted; returns the handle of its cJSON_Parse step, moved to the end of the node list
        so that what follows (nodes[-1]) is that tree, as before the fan-out."""
        k = None
        for f, a in parse_forms(t):
            note(f, a)
            if f == "cJSON_Parse":
                k = nodes[-1]
        nodes.remove(k)
        nodes.append(k)
        return k

    for f, a in steps[:]:
        steps.pop(0)
        note(f, a)
    if r.random() < 0.35:      # a focused block: an array of a chosen size, then its accessors (rule 1.4)
        m = r.choice([0, 1, 2, 3, 5, 6, 6, 7, 8, 10])
        items = [g.value_text() for _ in range(m)]
        note_parse(b"[" + b",".join(items).replace(b"\0", b"") + b"]")
        for _ in range(r.randint(1, 4)):
            note(*r.choice([("cJSON_GetArraySize", ["H%d" % nodes[-1]]),
                            ("cJSON_GetArrayItem", ["H%d" % nodes[-1], "I%d" % r.choice([0, m - 1, m, m + 1, r.randint(0, max(m, 1))])]),
                            ("cJSON_PrintUnformatted", ["H%d" % nodes[-1]])]))
    if r.random() < 0.3:      # an object with keys from the table, then lookups in other cases (rule 5.10)
        ks = [r.choice(KEYS) for _ in range(r.randint(0, 7))]
        body = b",".join(b'"' + k.replace(b"\\", b"\\\\").replace(b'"', b'\\"') + b'":' + g.value_text() for k in ks)
        o = note_parse(b"{" + body.replace(b"\0", b"") + b"}")
        for _ in range(r.randint(1, 5)):
            k = r.choice(ks or KEYS)
            k = r.choice([k, k.upper(), k.lower(), k.swapcase(), k + b"x", k[:-1]])
            f = r.choice(["cJSON_GetObjectItem", "cJSON_GetObjectItemCaseSensitive", "cJSON_HasObjectItem",
                          "cJSON_DetachItemFromObject", "cJSON_DeleteItemFromObject",
                          "cJSON_DetachItemFromObjectCaseSensitive", "cJSON_DeleteItemFromObjectCaseSensitive",
                          "cJSON_GetObjectItem"])
            note(f, ["H%d" % o, g.S(k)])
            if r.random() < 0.3:
                note(r.choice(["cJSON_ReplaceItemInObject", "cJSON_ReplaceItemInObjectCaseSensitive"]),
                     ["H%d" % o, g.S(k), "H%d" % len(steps)])
                steps[-1], last = ("cJSON_CreateString", [g.strtok(0)]), steps[-1]
                nodes.append(len(steps) - 1)
                note(*last)
    if r.random() < 0.25:      # Compare a tree with a copy of itself and with a changed copy (rule 5.8)
        src = r.choice(containers) if containers else None
        if src is not None:
            note("cJSON_Duplicate", ["H%d" % src, "I%d" % r.choice([0, 1])])
            d = nodes[-1]
            note("cJSON_Compare", ["H%d" % src, "H%d" % d, "I%d" % r.choice([0, 1])])
            note(*r.choice([("cJSON_AddNumberToObject", ["H%d" % d, g.keytok(0), g.F()]),
                            ("cJSON_AddItemToArray", ["H%d" % d, "N"]),
                            ("cJSON_DeleteItemFromArray", ["H%d" % d, "I0"]),
                            ("cJSON_SetNumberHelper", ["H%d" % d, g.F()])]))
            note("cJSON_Compare", ["H%d" % d, "H%d" % src, "I%d" % r.choice([0, 1])])
            note("cJSON_Compare", ["H%d" % src, "H%d" % d, "I%d" % r.choice([0, 1])])
    if r.random() < 0.08:      # duplicate keys that differ in case, compared both ways (rule 5.8, 5.10)
        mk = lambda: b"{" + b",".join(b'"%s":%d' % (r.choice([b"a", b"A"]), r.choice([1, 2])) for _ in range(r.randint(1, 3))) + b"}"
        x1 = note_parse(mk())
        note_parse(mk())
        note("cJSON_Compare", ["H%d" % x1, "H%d" % nodes[-1], "I%d" % r.choice([0, 0, 1])])
        note("cJSON_Compare", ["H%d" % nodes[-1], "H%d" % x1, "I%d" % r.choice([0, 0, 1])])
    if r.random() < 0.04 and containers:      # an item replaced by itself (rule 1.6: returns 1, changes nothing)
        c0 = r.choice(containers)
        note("cJSON_GetArrayItem", ["H%d" % c0, "I0"])
        note("cJSON_ReplaceItemViaPointer", ["H%d" % c0, "H%d" % nodes[-1], "H%d" % nodes[-1]])
    if r.random() < 0.08:      # two Raw items compared (rule 5.8)
        raw = g.bytes_str()
        note("cJSON_CreateRaw", [g.S(raw)])
        a1 = nodes[-1]
        note("cJSON_CreateRaw", [g.S(raw if r.random() < 0.6 else g.bytes_str())])
        note("cJSON_Compare", ["H%d" % a1, "H%d" % nodes[-1], "I%d" % r.choice([0, 1])])
    if r.random() < 0.12:      # a constant key (AddItemToObjectCS), the item detached and added or swapped in again
        note("cJSON_CreateObject", [])
        ob = nodes[-1]
        note("cJSON_CreateNumber", [g.F()])
        it = nodes[-1]
        k = r.choice(KEYS)
        note("cJSON_AddItemToObjectCS", ["H%d" % ob, g.S(k), "H%d" % it])
        note(r.choice(["cJSON_DetachItemFromObject", "cJSON_DetachItemFromObjectCaseSensitive"]), ["H%d" % ob, g.S(k)])
        det = nodes[-1]
        note("cJSON_CreateObject", [])
        ob2 = nodes[-1]
        note(r.choice(["cJSON_AddItemToObject", "cJSON_AddItemToArray", "cJSON_ReplaceItemInObject",
                       "cJSON_ReplaceItemInObjectCaseSensitive"]), ["H%d" % ob2, g.S(r.choice(KEYS)), "H%d" % det])
        if steps[-1][0] == "cJSON_AddItemToArray":
            steps[-1] = ("cJSON_AddItemToArray", ["H%d" % ob2, "H%d" % det])
    if r.random() < 0.2:      # SetValuestring: shorter, equal, longer, overlapping (rule 4)
        note("cJSON_CreateString", [g.S(r.choice(STRINGS) or b"abcdef")])
        sn = nodes[-1]
        for _ in range(r.randint(1, 3)):
            note("cJSON_SetValuestring", ["H%d" % sn, r.choice([g.strtok(0.05), "V%d:%d" % (sn, r.choice([0, 1, 2, 3])),
                                                                g.S(b"x" * r.choice([0, 1, 5, 100]))])])
    while len(steps) < n:      # a fan-out block counts its steps, and may end the case past n
        f, a = pick()
        for st in (a if f is BLOCK else [(f, a)]):
            note(*st)
    for k, (f, a) in enumerate(steps):
        lines.append("S " + " ".join([f] + a))
    lines.append("D")
    return lines


def generate(seed, n_cases, max_steps=45):      # BV1-I1 E2.2: 40 to 50; E3.1: 50 to 45
    g = Gen(seed)
    out = []
    for i in range(n_cases):
        out += script_case(g, i, max_steps)
    return "\n".join(out) + "\n"


def corpus_script(files, start=0):
    """RD4-7's corpora: one case per file (a list of (name, bytes)): the file parsed both ways, then printed, sized,
    walked, duplicated and compared, so that a parsed tree's every claimed accessor runs on it."""
    out = []
    for i, (name, data) in enumerate(files, start):
        nul_free = data.replace(b"\0", b"")
        out += [f"C {i}", f"S cJSON_ParseWithLength B{len(data)}:{data.hex()} Z{len(data)}",
                "S cJSON_Parse S" + nul_free.hex(), "S cJSON_PrintUnformatted H0", "S cJSON_GetArraySize H0",
                "S cJSON_GetArrayItem H0 I0", "S cJSON_GetObjectItem H0 S61", "S cJSON_IsObject H0",
                "S cJSON_GetStringValue H0", "S cJSON_GetNumberValue H0", "S cJSON_Duplicate H0 I1",
                "S cJSON_Compare H0 H9 I1", "S cJSON_GetErrorPtr"]
        for slot in ("O", "N"):      # BV1-I1 G4: the other eight forms (require 0 and 1)
            for q in (0, 1):
                out += [f"S cJSON_ParseWithOpts S{nul_free.hex()} {slot} I{q}",
                        f"S cJSON_ParseWithLengthOpts B{len(data)}:{data.hex()} Z{len(data)} {slot} I{q}"]
        out.append("D")
    return "\n".join(out) + "\n"
