"""The stb shim's stub control (texts b §b5, plan condition 2; design r1 d4bec55a… item 7): the pinned core with every
entry point the shim calls stubbed to a wrong answer (tests/fixtures/stb_shim_patches/stub_all.patch; the given
region stays at its pin, which prepare checks) behind the shim, against the plain C, in the box: every claimed
function (KEPT_C, which stays the C, is not claimed) FAILs, each by name. One case per function, on an input the C
handles; the case's first divergence must name that function. stbi_failure_reason's case is a bad zlib stream (both
sides return NULL, and a zlib step records no reason) followed by the reason call, so the reason call is where it
differs. With VMC_TEST_STB_CORE, VMC_TEST_STB_CORE_SUMS, VMC_TEST_STB_DIR, cargo, clang and bwrap."""
import hashlib
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, canary, check_stb, engine, gen_stb, records  # noqa: E402
from verimun_check.ports import stb_shim  # noqa: E402

PATCH = pathlib.Path(__file__).resolve().parent / "fixtures" / "stb_shim_patches" / "stub_all.patch"
CORE = os.environ.get("VMC_TEST_STB_CORE")
SUMS = os.environ.get("VMC_TEST_STB_CORE_SUMS")
STB = os.environ.get("VMC_TEST_STB_DIR")
ON = bool(CORE and SUMS and STB and shutil.which("cargo") and shutil.which("clang") and box.available())


def png(w, h, color, depth):
    ch = {0: 1, 6: 4}[color] * depth // 8
    raw = b"".join(b"\x00" + bytes((i * 7 + r * 13) & 0xFF for i in range(w * ch)) for r in range(h))
    return (gen_stb.SIG + gen_stb.chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, color, 0, 0, 0))
            + gen_stb.chunk(b"IDAT", zlib.compress(raw)) + gen_stb.chunk(b"IEND", b""))


def cases():
    """[(the function whose step must diverge first, [steps])]."""
    rgba, p16 = gen_stb.B(png(3, 2, 6, 8)), gen_stb.B(png(2, 2, 0, 16))
    data = b"stb stub control " * 20
    z = gen_stb.B(zlib.compress(data))
    co = zlib.compressobj(6, zlib.DEFLATED, -15)
    raw = gen_stb.B(co.compress(data) + co.flush())
    bad = gen_stb.B(b"\x00\x01\x02")      # not a zlib stream: both sides return NULL
    one = lambda fn, args: (fn, [f"S {fn} {args}".rstrip()])      # noqa: E731
    return [one("stbi_load_from_memory", f"{rgba} I0"), one("stbi_load_16_from_memory", f"{rgba} I0"),
            one("stbi_load_from_callbacks", f"{rgba} I0 I128"), one("stbi_load", f"{rgba} I0"),
            one("stbi_load_from_file", f"{rgba} I0 I0"), one("stbi_info_from_memory", rgba),
            one("stbi_info_from_callbacks", f"{rgba} I128"), one("stbi_info_from_file", f"{rgba} I0"),
            one("stbi_is_16_bit_from_memory", p16), one("stbi_zlib_decode_malloc_guesssize", f"{z} I16"),
            one("stbi_zlib_decode_malloc_guesssize_headerflag", f"{z} I16 I1"), one("stbi_zlib_decode_malloc", z),
            one("stbi_zlib_decode_noheader_malloc", raw), one("stbi_zlib_decode_buffer", f"O4096 {z}"),
            one("stbi_zlib_decode_noheader_buffer", f"O4096 {raw}"),
            ("stbi_failure_reason", [f"S stbi_zlib_decode_malloc {bad}", "S stbi_failure_reason"])]


class Coverage(unittest.TestCase):
    def test_every_counted_claimed_function_has_its_case(self):
        self.assertEqual(sorted(fn for fn, _ in cases()), sorted(f for f in check_stb.CLAIMED if f not in check_stb.KEPT_C))


def compare_on_patched(t, patch, cs):
    """The pinned core with `patch` applied, behind the shim, against the plain C, in the box, over the cases cs
    [(label, [steps])]. Returns engine.compare_files' result."""
    core = t / "core_copy"
    shutil.copytree(CORE, core)
    p = subprocess.run(["patch", "-p1", "-s", "--no-backup-if-mismatch", "-i", str(patch)], cwd=core,
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    sums = t / "copy_sums"
    sums.write_text("".join(f"{hashlib.sha256((core / r).read_bytes()).hexdigest()}  {r}\n" for r in stb_shim.CORE_FILES))
    priv = t / "private"
    priv.mkdir()
    stb = pathlib.Path(STB).resolve()
    stb_shim.prepare(core, sums, t / "port")      # checks the given region's pin on the patched copy
    objs, libs = stb_shim.build(t / "port", stb, priv)
    oz = check_stb.c_impl(t / "oracle", stb, priv)
    c_sha = canary.sha256_file(stb / "stb_image.h")
    ko, kp = (canary.new_canary(), c_sha), (canary.new_canary(), canary.sha256_file(objs[0]))
    ow = engine.build_worker(t / "oracle", "oracle", stb, [oz], *ko, priv, driver=check_stb.DRIVER)
    pw = engine.build_worker(t / "port", "port", stb, objs, *kp, priv, driver=check_stb.DRIVER, libs=libs)
    text = "".join(f"C {i}\n" + "".join(x + "\n" for x in steps) for i, (_, steps) in enumerate(cs))
    sc = t / "script.txt"
    sc.write_text(text)
    check_stb._side(ow, sc, t / "oracle.jsonl", priv, "oracle", ko, kp[0])
    check_stb._side(pw, sc, t / "port.jsonl", priv, "port", kp, ko[0])
    return engine.compare_files(t / "oracle.jsonl", t / "port.jsonl", ko, kp, len(cs), reduction="stb")


@unittest.skipUnless(ON, "VMC_TEST_STB_CORE, VMC_TEST_STB_CORE_SUMS, VMC_TEST_STB_DIR, cargo, clang and bwrap needed")
class StubControl(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbstub-"))
        self.addCleanup(shutil.rmtree, self.t, True)

    def test_every_claimed_function_fails_by_name(self):
        cs = cases()
        res = compare_on_patched(self.t, PATCH, cs)
        self.assertFalse(res["inconclusive"], res["inconclusive"])
        for i, (fn, _) in enumerate(cs):
            v, detail = res["verdicts"][i]
            self.assertEqual(v, records.DIFFERENT, f"case {i} ({fn}): {v} {detail}")
            self.assertIn(fn, str(detail), f"case {i}: the first divergence should name {fn}: {detail}")

    def test_a_crash_is_named_at_its_own_step(self):
        """The reviewer, on dev run (b)'s plant (c): the driver writes each step's record as it completes, so a crash
        in a Rust-backed step after a step that stays the C is named at the crashing step, not the case's first."""
        rgba, p16 = gen_stb.B(png(3, 2, 6, 8)), gen_stb.B(png(2, 2, 0, 16))
        cs = [("crash", [f"S stbi_loadf_from_memory {rgba} I0", f"S stbi_is_16_bit_from_memory {p16}"])]
        res = compare_on_patched(self.t, PATCH.with_name("t8_is16_panic.patch"), cs)
        v, detail = res["verdicts"][0]
        self.assertEqual(v, records.DIFFERENT, detail)
        self.assertEqual(detail, "step 2: the port crashed before it (stbi_is_16_bit_from_memory)")


if __name__ == "__main__":
    unittest.main()
