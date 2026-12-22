"""tools/stb/stb_rerun.py, a rerun of the stb check from the client bundle (never of record). No box, no build:
  - the bundle's pins are the run of record's own (stb_run_of_record.FROZEN, and stb_inputs.sh's core pins, read
    here on their own);
  - check_bundle passes the showcase's bundle; the must-fail control: a copy with one byte flipped in any one input is
    refused, naming the file, and make_inputs then extracts nothing (rc 4); a missing input is refused;
  - check_checker passes this clone; a copy with one frozen file one byte off is refused;
  - main: a path under /tmp is refused (exit 2, labelled, nothing made); --dry labels every line, points the C's sums
    and the unreachable list at the bundle, never at the private repo's paths, and gives stb-ld --rerun;
  - the run of record's plan is unchanged by default (no --rerun, its own sums and list);
  - STB.9/STB.10 read as withheld, with the bundle's sha256; evidence copies of text files are labelled;
  - cargo-mutants: the run of record's sha256 pin is enforced without --rerun; with it, the version is checked, the
    sha256 stated and not enforced, and another version is refused;
  - the public CLI: stb-ld --rerun sets rerun mode (and its absence clears it); the li subcommands are gone."""
import contextlib
import io
import os
import pathlib
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

VC = pathlib.Path(__file__).resolve().parents[1]
ROOT = VC.parent
sys.path.insert(0, str(VC))
sys.path.insert(0, str(ROOT / "tools" / "stb"))
import stb_rerun as RR  # noqa: E402
import stb_run_of_record as R  # noqa: E402
from verimun_check import cli, dev_common  # noqa: E402

BUNDLE = ROOT / "bundles" / "stb_image_zlib_png_bundle"
HAVE_BUNDLE = all((BUNDLE / rel).is_file() for rel in RR.BUNDLE)
L = RR.LABEL


class Tmp(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbrerun-"))
        self.addCleanup(shutil.rmtree, self.t, True)

    def bundle_copy(self, name="b"):
        b = self.t / name
        for rel in RR.BUNDLE:
            (b / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(BUNDLE / rel, b / rel)
        return b


def flip(p, at=0):
    b = bytearray(p.read_bytes())
    b[at] ^= 0x01
    p.write_bytes(bytes(b))


class Pins(unittest.TestCase):
    def test_the_bundle_pins_are_the_run_of_records(self):
        t = (ROOT / "tools" / "stb" / "stb_inputs.sh").read_text()
        core = {k: re.search(rf"^{k}=([0-9a-f]{{64}})$", t, re.M).group(1) for k in ("CORE_TAR_SHA", "CORE_SUMS_SHA")}
        self.assertEqual(RR.BUNDLE, {
            "c/stb-2c980bb.tar.gz": R.FROZEN["evidence/stb/stb_inputs/stb-2c980bb.tar.gz"],
            "c/c_SHA256SUMS": R.FROZEN["evidence/stb/stb_inputs/c_SHA256SUMS"],
            "record/stb_zlib_png_core_unreachable.tsv": R.FROZEN["tools/bundle/bv1_lists/stb_zlib_png_core_unreachable.tsv"],
            "rust/port/core/core.tar": core["CORE_TAR_SHA"],
            "rust/port/core/core_SHA256SUMS": core["CORE_SUMS_SHA"]})
        self.assertEqual(len(RR.CHECKER), 18)
        self.assertEqual(set(RR.CHECKER) | {k for k in R.FROZEN if k.startswith(("evidence/", "tools/bundle/"))},
                         set(R.FROZEN))


@unittest.skipUnless(HAVE_BUNDLE, "the showcase's stb bundle is not here")
class Bundle(Tmp):
    def test_the_showcase_bundle_passes(self):
        lines = RR.check_bundle(BUNDLE)
        self.assertEqual(len(lines), 5)
        self.assertTrue(all(l.startswith("pinned: the bundle's ") for l in lines))

    def test_one_byte_flipped_is_refused_in_each_input(self):
        """The must-fail control: each input in turn, on a fresh copy."""
        self.assertEqual(len(RR.check_bundle(self.bundle_copy("good"))), 5)
        for i, rel in enumerate(RR.BUNDLE):
            b = self.bundle_copy(f"bad{i}")
            flip(b / rel, at=(b / rel).stat().st_size // 2)
            with self.assertRaises(RR.Refused) as cm:
                RR.check_bundle(b)
            self.assertIn(rel, str(cm.exception))

    def test_a_missing_input_is_refused(self):
        b = self.bundle_copy()
        (b / "record" / "stb_zlib_png_core_unreachable.tsv").unlink()
        with self.assertRaises(RR.Refused):
            RR.check_bundle(b)

    def test_make_inputs_extracts_nothing_from_a_flipped_bundle(self):
        b = self.bundle_copy()
        flip(b / "rust" / "port" / "core" / "core.tar", at=600)
        run = self.t / "run"
        self.assertEqual(RR.make_inputs(run, b), 4)
        self.assertEqual((run / "make_inputs" / "rc.txt").read_text(), "4\n")
        self.assertFalse((run / "inputs").exists())
        out = (run / "make_inputs" / "out.txt").read_text().splitlines()
        self.assertTrue(out and all(l.startswith(L) for l in out))
        self.assertIn("REFUSED: the bundle's rust/port/core/core.tar", out[-1])

    def test_make_inputs_from_the_bundle(self):
        run = self.t / "run"
        self.assertEqual(RR.make_inputs(run, BUNDLE), 0)
        self.assertTrue((run / "inputs" / "c" / R.C / "stb_image.h").is_file())
        self.assertTrue((run / "inputs" / "core" / "core" / "src" / "lib.rs").is_file())
        out = (run / "make_inputs" / "out.txt").read_text().splitlines()
        self.assertTrue(all(l.startswith(L) for l in out))


class Checker(Tmp):
    def test_this_clone_passes(self):
        self.assertEqual(len(RR.check_checker()), 18)

    def test_one_frozen_file_off_is_refused(self):
        for rel in RR.CHECKER:
            (self.t / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, self.t / rel)
        self.assertEqual(len(RR.check_checker(self.t)), 18)
        rel = "verimun-check/verimun_check/check_stb.py"
        flip(self.t / rel, at=100)
        with self.assertRaises(RR.Refused) as cm:
            RR.check_checker(self.t)
        self.assertIn(rel, str(cm.exception))


class Main(Tmp):
    def main(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = RR.main([str(a) for a in args])
        return rc, buf.getvalue().splitlines()

    def test_a_temporary_dir_is_refused_and_nothing_made(self):
        run = self.t / "run"
        rc, out = self.main(run, BUNDLE)
        self.assertEqual(rc, 2)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].startswith(L + "REFUSED: ") and "under a temporary directory" in out[0], out[0])
        self.assertFalse(run.exists())

    def test_usage(self):
        rc, out = self.main(self.t / "run")
        self.assertEqual(rc, 2)
        self.assertIn("stb_rerun.sh <new run dir> <bundle dir>", out[0])

    def test_dry(self):
        run, b = self.t / "run", self.t / "bundle"
        rc, out = self.main(run, b, "--dry")
        self.assertEqual(rc, 0)
        self.assertFalse(run.exists())
        self.assertTrue(out and all(l.startswith(L) for l in out))
        self.assertEqual([l[len(L):].split(":")[0] for l in out],
                         ["make_inputs", "honest", "plant_a", "plant_b", "plant_c", "blind", "static", *R.TESTS,
                          "interop", "fuzz", "sd", "stb9_stb10"])
        steps, _ = RR.plan(run, b)
        for step in ("honest", "plant_a", "blind"):
            a = steps[step]
            self.assertEqual(a[a.index("--c-sums") + 1], str(b / "c" / "c_SHA256SUMS"))
            self.assertEqual(a[a.index("--unreachable") + 1], str(b / "record" / "stb_zlib_png_core_unreachable.tsv"))
        for a in (steps["honest"], steps["static"], steps["interop"], steps["fuzz"], steps["sd"]):
            self.assertEqual(a[a.index("--core-sums") + 1], str(b / "rust" / "port" / "core" / "core_SHA256SUMS"))
        self.assertEqual(steps["sd"][-1], "--rerun")
        for a in steps.values():
            self.assertFalse(any("evidence/stb" in x or "tools/bundle" in x for x in a), a)


class RecordModeUnchanged(unittest.TestCase):
    def test_the_run_of_records_plan(self):
        steps = R.plan("/r", "/s", [1, 2])
        self.assertNotIn("--rerun", steps["sd"])
        self.assertEqual(steps["honest"][steps["honest"].index("--c-sums") + 1], str(R.C_SUMS))
        self.assertEqual(steps["honest"][steps["honest"].index("--unreachable") + 1], str(R.LIST))
        self.assertEqual(R.plan("/r", "/s", [1, 2]), R.plan("/r", "/s", [1, 2], c_sums=R.C_SUMS, unreachable=R.LIST))


class Texts(Tmp):
    def test_stb910_withheld(self):
        b = self.t / "b"
        (b / "record").mkdir(parents=True)
        (b / "record" / "STB9_STB10.sha256").write_text("ab" * 32 + "\n")
        s = RR.stb910_status(b)
        self.assertTrue(s.startswith("withheld: "))
        self.assertIn("ab" * 32, s)
        self.assertIn("not graded", s)
        self.assertIn("not listed", RR.stb910_status(self.t / "none"))

    def test_labelled_copy(self):
        (self.t / "out.txt").write_text("RESULT: PASS — x\nsecond\n")
        (self.t / "argv.json").write_text('["a"]\n')
        (self.t / "e").mkdir()
        RR.labelled_copy(self.t / "out.txt", self.t / "e" / "out.txt")
        RR.labelled_copy(self.t / "argv.json", self.t / "e" / "argv.json")
        self.assertEqual((self.t / "e" / "out.txt").read_text(), f"{L}RESULT: PASS — x\n{L}second\n")
        self.assertEqual((self.t / "e" / "argv.json").read_text(), '["a"]\n')


class CargoMutants(Tmp):
    def fake(self, version):
        d = self.t / f"bin_{version.replace(' ', '_')}"
        d.mkdir()
        p = d / "cargo-mutants"
        p.write_text(f'#!/bin/sh\n[ "$1 $2" = "mutants --version" ] && echo "{version}" && exit 0\nexit 9\n')
        p.chmod(0o755)
        return d

    def call(self, rerun, version):
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"PATH": f"{self.fake(version)}:/usr/bin:/bin"}), \
                mock.patch.object(dev_common, "RERUN", rerun), contextlib.redirect_stdout(buf):
            p = dev_common._cargo_mutants()
        return p, buf.getvalue()

    def test_record_mode_enforces_the_sha256(self):
        with self.assertRaises(dev_common.LdError) as cm:
            self.call(False, "cargo-mutants 27.1.0")
        self.assertIn(dev_common.CARGO_MUTANTS_SHA, str(cm.exception))

    def test_rerun_checks_the_version_and_states_the_sha256(self):
        p, out = self.call(True, "cargo-mutants 27.1.0")
        self.assertEqual(p.name, "cargo-mutants")
        self.assertTrue(out.startswith(dev_common.RERUN_LABEL + ": "), out)
        self.assertIn(dev_common.CARGO_MUTANTS_SHA, out)
        self.assertIn("not the same; stated, not enforced in a rerun", out)

    def test_rerun_refuses_another_version(self):
        with self.assertRaises(dev_common.LdError) as cm:
            self.call(True, "cargo-mutants 27.0.0")
        self.assertIn("cargo-mutants 27.1.0", str(cm.exception))
        self.assertTrue(str(cm.exception).startswith(dev_common.RERUN_LABEL))

    def test_the_default_is_record_mode(self):
        self.assertFalse(dev_common.RERUN)


class Cli(unittest.TestCase):
    ARGS = ["stb-ld", "--core", "c", "--core-sums", "s", "--c", "x", "--corpus-root", "x", "--keep", "k", "--k", "1",
            "--cases", "1", "--budget-min", "1"]

    def run_ld(self, extra):
        seen = []
        with mock.patch("verimun_check.stb_mutant.run_sample", lambda *a, **k: seen.append(dev_common.RERUN)), \
                mock.patch.object(dev_common, "RERUN", None):
            self.assertEqual(cli.main(self.ARGS + extra), 0)
        return seen

    def test_rerun_flag(self):
        self.assertEqual(self.run_ld(["--rerun"]), [True])
        self.assertEqual(self.run_ld([]), [False])

    def test_no_li_subcommands(self):
        for c in ("li-dev", "li-reach", "li-mutant", "li-ld"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.main([c])


if __name__ == "__main__":
    unittest.main()
