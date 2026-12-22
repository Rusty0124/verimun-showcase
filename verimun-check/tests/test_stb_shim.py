"""stb zlib + PNG, the hybrid shim (DRAFT; texts b r1, b3 r2).
  - no box: the shim's Rust uses only the allowed core API (b1: condition 1), and none of the forbidden names
    appears anywhere in its sources; c_fallback.c's PNG steps return void (c_png is structurally a counter);
    given_region's definition (one BEGIN and one END line, inclusive, each with its newline) and its refusals;
    engine.build_worker's argv is byte-identical without libs, and libs go after the objects and -lm.
  - with the pinned core (VMC_TEST_STB_CORE: a dir holding core/Cargo.toml and core/src/lib.rs, and
    VMC_TEST_STB_CORE_SUMS): the given region's sha256 is the reviewer's pin, 3d593c1e…c4d1add3; prepare refuses an
    extra file and a changed byte.
Temp dirs are removed."""
import os
import pathlib
import re
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, engine, runner  # noqa: E402
from verimun_check.ports import stb_shim  # noqa: E402

SHIM = stb_shim.SHIM
CORE = os.environ.get("VMC_TEST_STB_CORE")
SUMS = os.environ.get("VMC_TEST_STB_CORE_SUMS")
ALLOWED = {"info", "is_16_bit", "load", "load_16", "zlib_decode_guesssize", "zlib_decode_into", "Context",
           "DecodeOptions", "Load", "Reason", "Source", "Buf"}
FORBIDDEN = ("_wire", "RecordingSource", "ReplaySource", "Transformed", "check_invariant_i", "try_zeroed", "try_grow",
             "fully_replayed", "ScheduledSource", "FileSource", "alloc::")


class Tmp(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbshim-"))
        self.addCleanup(shutil.rmtree, self.t, True)


class Static(unittest.TestCase):
    def src(self):
        return (SHIM / "src" / "lib.rs").read_text()

    def test_only_the_allowed_core_api(self):
        s = self.src()
        used = set()
        for m in re.finditer(r"stbi_fresh_core::\{([^}]*)\}", s):
            used |= {x.strip() for x in m.group(1).split(",") if x.strip()}
        used |= set(re.findall(r"stbi_fresh_core::([A-Za-z_][A-Za-z0-9_]*)", s))
        self.assertTrue(used)
        self.assertLessEqual(used, ALLOWED, sorted(used - ALLOWED))

    def test_buf_only_len_and_as_slice(self):
        s = self.src()
        # every method call on a value the core returned goes through as_slice(); Buf's other methods never appear
        for m in ("as_mut_slice", "into_vec", "is_empty", ".limit"):
            self.assertNotIn(m, s)

    def test_no_forbidden_name(self):
        for p in [SHIM / "src" / "lib.rs", SHIM / "Cargo.toml"]:
            t = p.read_text()
            for f in FORBIDDEN:
                self.assertNotIn(f, t, f"{p.name}: {f}")

    def test_c_png_steps_return_nothing(self):
        c = (SHIM / "c_fallback.c").read_text()
        self.assertRegex(c, r"\nvoid vmc_step_png_info_state\(vmc_ctx \*c\)")
        self.assertRegex(c, r"\nvoid vmc_step_png_is16_state\(vmc_ctx \*c\)")
        self.assertIn("c->c_png = stbi__png_info(", c)
        self.assertIn("c->c_png = stbi__png_is16(", c)


class GivenRegion(unittest.TestCase):
    def test_definition(self):
        t = "a\n" + stb_shim.GIVEN_BEGIN + " x\nmid\n" + stb_shim.GIVEN_END + " y\nz\n"
        b, e, r = stb_shim.given_region(t)
        self.assertEqual((b, e), (1, 3))
        self.assertEqual(r, stb_shim.GIVEN_BEGIN + " x\nmid\n" + stb_shim.GIVEN_END + " y\n")

    def test_refusals(self):
        B, E = stb_shim.GIVEN_BEGIN, stb_shim.GIVEN_END
        for t in ("x\n", f"{B}\n", f"{E}\n{B}\n", f"{B}\n{B}\n{E}\n", f"{B}\n{E}\n{E}\n"):
            with self.assertRaises(stb_shim.ShimError):
                stb_shim.given_region(t)


class BuildWorkerArgv(Tmp):
    def capture(self, **kw):
        seen = {}
        real_cmd, real_run = box.command, runner.run

        def cmd(priv, cwd, argv, env, **k):
            seen["argv"] = list(argv)
            return ["true"]

        def run(*a, **k):
            return {"outcome": "returned", "exit": 1}

        box.command, runner.run = cmd, run
        try:
            with self.assertRaises(RuntimeError):      # the stubbed run "fails"; only the argv matters
                engine.build_worker(self.t / "w", "port", self.t, [self.t / "a.o"], "00", "11", self.t, **kw)
        finally:
            box.command, runner.run = real_cmd, real_run
        return seen["argv"]

    def test_default_unchanged_and_libs_last(self):
        a = self.capture()
        self.assertEqual(a, self.capture(libs=()))
        b = self.capture(libs=("-lgcc_s", "-lc"))
        i = a.index("-lm")
        self.assertEqual(b[: i + 1], a[: i + 1])
        self.assertEqual(b[i + 1: i + 3], ["-lgcc_s", "-lc"])
        self.assertEqual(b[i + 3:], a[i + 1:])


class NoSumsFailsClosed(Tmp):
    """The reviewer's condition: core_sums None is S-D's mutant copy only (mutant_copy=True)."""

    def test_prepare_refuses_none_without_the_flag(self):
        with self.assertRaises(stb_shim.ShimError) as e:
            stb_shim.prepare(self.t / "core_root", None, self.t / "w")
        self.assertIn("no core_SHA256SUMS given", str(e.exception))
        self.assertFalse((self.t / "w").exists())

    def test_check_stb_run_gives_a_fail_not_a_run(self):
        from verimun_check import check_stb
        c = self.t / "c"
        c.mkdir()
        (c / "stb_image.h").write_text("/* not built: the check stops before any build */\n")
        out = []
        rc = check_stb.run(c, [1], cases=1, work=self.t / "w", log=out.append,
                           port_shim={"core_root": str(self.t / "core_root"), "core_sums": None})
        self.assertEqual(rc, 1)
        self.assertTrue(any(l.startswith("FAIL [stb-port] no core_SHA256SUMS given") for l in out), out)
        self.assertTrue(out[-1].startswith("RESULT: FAIL"), out[-1])
        self.assertEqual(sorted(p.name for p in (self.t / "w").iterdir()), ["private"])      # nothing built or run


@unittest.skipUnless(CORE and SUMS, "VMC_TEST_STB_CORE and VMC_TEST_STB_CORE_SUMS needed")
class PinnedCore(Tmp):
    def test_the_given_pin(self):
        t = (pathlib.Path(CORE) / "core" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertEqual(stb_shim.given_sha256(t), "3d593c1ed78944c4d5bfe9cf2ec0ec92534a757042ba19421d1becaac4d1add3")
        self.assertEqual(stb_shim.GIVEN_SHA256, "3d593c1ed78944c4d5bfe9cf2ec0ec92534a757042ba19421d1becaac4d1add3")

    def test_prepare_refuses_an_extra_file_and_a_changed_byte(self):
        c = self.t / "c"
        shutil.copytree(CORE, c)
        stb_shim.prepare(c, SUMS, self.t / "ok")
        (c / "core" / "extra.rs").write_text("x")
        with self.assertRaises(stb_shim.ShimError):
            stb_shim.prepare(c, SUMS, self.t / "w1")
        (c / "core" / "extra.rs").unlink()
        p = c / "core" / "src" / "lib.rs"
        p.write_bytes(p.read_bytes() + b"\n")
        with self.assertRaises(stb_shim.ShimError):
            stb_shim.prepare(c, SUMS, self.t / "w2")


@unittest.skipUnless(CORE and SUMS and shutil.which("cargo") and box.available(),
                     "VMC_TEST_STB_CORE, VMC_TEST_STB_CORE_SUMS, cargo and bwrap needed")
class Clippy(Tmp):
    def test_the_shim_crate_is_clippy_clean(self):
        # the reviewer (2026-12-18): cargo clippy --offline --locked -- -D warnings on the shim crate, in the box
        priv = self.t / "private"
        priv.mkdir()
        stb_shim.prepare(CORE, SUMS, self.t / "w")
        stb_shim.clippy(self.t / "w", priv)


if __name__ == "__main__":
    unittest.main()
