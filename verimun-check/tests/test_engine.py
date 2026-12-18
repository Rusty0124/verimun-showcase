"""Unit tests of the engine (slice 1). Run: python3 -I -m unittest discover -s tests (from verimun-check/)."""
import json
import os
import pathlib
import shutil
import socket
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, records, report, runner, safe_read  # noqa: E402


def tmpdir(tc):
    """A scratch dir for one test, removed when the test ends (VMC_KEEP=1 keeps it, for debugging)."""
    d = tempfile.mkdtemp(prefix="vmc-test-")
    if not os.environ.get("VMC_KEEP"):
        tc.addCleanup(shutil.rmtree, d, True)
    return d


def write_records(path, side, c, b, cases, end=True, extra=()):
    with open(path, "w") as f:
        f.write(json.dumps({"vmc": 1, "side": side, "c": c, "b": b}) + "\n")
        for i, steps in cases.items():
            for k, (call, obs) in enumerate(steps):
                inner = json.dumps({"step": k, "call": call, "obs": obs}).encode().hex()
                f.write(json.dumps({"c": c, "b": b, "case": i, "rec": inner}) + "\n")
            f.write(json.dumps({"c": c, "b": b, "case": i, "done": True, "outcome": "returned", "us": 1}) + "\n")
        for line in extra:
            f.write(line + "\n")
        if end:
            f.write(json.dumps({"c": c, "b": b, "end": True, "cases": len(cases)}) + "\n")


class Records(unittest.TestCase):
    def setUp(self):
        self.d = tmpdir(self)
        self.o, self.p = os.path.join(self.d, "o"), os.path.join(self.d, "p")

    def test_same_and_different(self):
        write_records(self.o, "oracle", "co", "bo", {0: [("f", {"ret": 6})], 1: [("f", {"ret": [1, 2]})]})
        write_records(self.p, "port", "cp", "bp", {0: [("f", {"ret": 6})], 1: [("f", {"ret": [1, 3]})]})
        o, _ = records.load(self.o, "oracle", "co", "bo", ("cp",))
        p, _ = records.load(self.p, "port", "cp", "bp", ("co",))
        self.assertEqual(records.compare_case(o[0], p[0], "returned", "returned")[0], records.SAME)
        v, d = records.compare_case(o[1], p[1], "returned", "returned")
        self.assertEqual(v, records.DIFFERENT)
        self.assertIn("obs.ret[1]", d)

    def test_wrong_canary_rejected(self):
        write_records(self.p, "port", "cx", "bp", {0: [("f", {})]})
        with self.assertRaises(records.RecordError):
            records.load(self.p, "port", "cp", "bp")

    def test_other_sides_canary_rejected(self):
        write_records(self.p, "port", "co", "bp", {0: [("f", {})]})
        with self.assertRaisesRegex(records.RecordError, "other side"):
            records.load(self.p, "port", "cp", "bp", ("co",))

    def test_line_after_end_rejected(self):
        write_records(self.p, "port", "cp", "bp", {0: [("f", {})]})
        with open(self.p, "a") as f:
            f.write(json.dumps({"c": "cp", "b": "bp", "case": 5, "rec": json.dumps({"step": 0, "call": "f", "obs": {}}).encode().hex()}) + "\n")
        with self.assertRaisesRegex(records.RecordError, "after the end"):
            records.load(self.p, "port", "cp", "bp")

    def test_oracle_crash_is_out_of_domain_port_crash_is_different(self):
        o = {"steps": {0: ("f", {"r": 1})}, "done": True}
        self.assertEqual(records.compare_case(o, {"steps": {}}, "crashed", "returned")[0], records.OUT_OF_DOMAIN)
        self.assertEqual(records.compare_case(o, {"steps": {}}, "returned", "crashed")[0], records.DIFFERENT)
        self.assertEqual(records.compare_case(o, {"steps": {0: ("f", {"r": 1})}}, "returned", "timed out")[0],
                         records.DIFFERENT)

    def test_float_rejected(self):
        write_records(self.p, "port", "cp", "bp", {0: [("f", {"ret": {"x": [1, 0.5]}})]})
        with self.assertRaisesRegex(records.RecordError, "float in record"):
            records.load(self.p, "port", "cp", "bp")

    def test_double_bits(self):
        neg, pos = {"r": "d:0x8000000000000000"}, {"r": "d:0x0000000000000000"}
        nan = {"r": "d:0x7ff8000000000000"}
        self.assertEqual(records.first_difference(neg, pos), "obs.r")
        self.assertIsNone(records.first_difference(nan, dict(nan)))
        self.assertEqual(records.first_difference(nan, {"r": "d:0x7ff8000000000001"}), "obs.r")

    def test_missing_end_rejected(self):
        write_records(self.p, "port", "cp", "bp", {0: [("f", {})]}, end=False)
        with self.assertRaisesRegex(records.RecordError, "no end line"):
            records.load(self.p, "port", "cp", "bp")

    def test_wrong_count_rejected(self):
        write_records(self.p, "port", "cp", "bp", {0: [("f", {})]}, end=False,
                      extra=[json.dumps({"c": "cp", "b": "bp", "end": True, "cases": 2})])
        with self.assertRaisesRegex(records.RecordError, "counts 2 cases"):
            records.load(self.p, "port", "cp", "bp")

    def test_port_only_case_inconclusive(self):
        write_records(self.o, "oracle", "co", "bo", {0: [("f", {})]})
        write_records(self.p, "port", "cp", "bp", {0: [("f", {})], 1: [("f", {})]})
        o, _ = records.load(self.o, "oracle", "co", "bo")
        p, _ = records.load(self.p, "port", "cp", "bp")
        self.assertIn("only the port: [1]", records.case_sets(o, p))
        self.assertIn("1 cases recorded, 3 expected", records.case_sets(o, o, expected=3))
        self.assertIsNone(records.case_sets(o, o, expected=1))
        from verimun_check import cli
        keys = json.dumps({"oracle": ["co", "bo"], "port": ["cp", "bp"]})
        self.assertEqual(cli.main(["compare-records", self.o, self.p, "--keys", keys]), 1)

    def forged(self, inner=None, raw=None):
        """A port record whose case 0 step line is forged by the child: inner (an object put under rec) or raw text."""
        write_records(self.p, "port", "cp", "bp", {}, end=False)
        with open(self.p, "a") as f:
            if inner is not None:
                f.write(json.dumps({"c": "cp", "b": "bp", "case": 0, "rec": json.dumps(inner).encode().hex()}) + "\n")
            if raw is not None:
                f.write(json.dumps({"c": "cp", "b": "bp", "case": 0, "rec": raw.encode().hex()}) + "\n")
            f.write(json.dumps({"c": "cp", "b": "bp", "case": 0, "done": True, "outcome": "returned", "us": 1}) + "\n")
            f.write(json.dumps({"c": "cp", "b": "bp", "end": True, "cases": 1}) + "\n")
        return lambda: records.load(self.p, "port", "cp", "bp")

    def test_forged_child_lines_rejected(self):
        good = {"step": 0, "call": "f", "obs": {}}
        self.forged(good)()      # the control: a plain step goes through
        for extra in ({"done": True}, {"outcome": "returned"}, {"case": 3}, {"c": "co"}, {"end": True}):
            with self.assertRaises(records.RecordError, msg=extra):
                self.forged({**good, **extra})()
        # a repeated key inside rec, which json would resolve to the last one
        with self.assertRaisesRegex(records.RecordError, "repeated key"):
            self.forged(raw='{"step":0,"call":"f","obs":{"ret":1,"ret":2}}')()
        with self.assertRaisesRegex(records.RecordError, "repeated key"):
            self.forged(raw='{"step":0,"step":1,"call":"f","obs":{}}')()

    def test_inline_step_rejected(self):
        write_records(self.p, "port", "cp", "bp", {}, end=False,
                      extra=[json.dumps({"c": "cp", "b": "bp", "case": 0, "step": 0, "call": "f", "obs": {}})])
        with self.assertRaisesRegex(records.RecordError, "unknown key set"):
            records.load(self.p, "port", "cp", "bp")

    def test_outer_key_sets_strict(self):
        write_records(self.p, "port", "cp", "bp", {0: [("f", {})]}, end=False,
                      extra=[json.dumps({"c": "cp", "b": "bp", "end": True, "cases": 1, "done": True})])
        with self.assertRaisesRegex(records.RecordError, "unknown key set"):
            records.load(self.p, "port", "cp", "bp")
        with open(self.p, "w") as f:
            f.write('{"vmc":1,"side":"port","c":"cp","b":"bp","c":"cp"}\n')
        with self.assertRaisesRegex(records.RecordError, "repeated key"):
            records.load(self.p, "port", "cp", "bp")

    def test_skip_counts(self):
        cases = {0: {"steps": {0: ("f", {"skip": "x"}), 1: ("f", {"ret": 1}), 2: ("g", {"skip": "x"})}}}
        self.assertEqual(records.skip_counts(cases), {("f", "x"): 1, ("g", "x"): 1})

    def test_type_difference(self):
        self.assertEqual(records.first_difference({"a": 1}, {"a": 1.0}), "obs.a")
        self.assertEqual(records.first_difference({"a": [1]}, {"a": [1, 2]}), "obs.a[1]")


class Box(unittest.TestCase):
    def test_env_outside_fixed_list_refused(self):
        with self.assertRaises(box.BoxError):
            box.command("/tmp/x", "/", ["true"], {"LD_PRELOAD": "x"})

    def test_starts_from_clearenv(self):
        a = box.command("/tmp/x", "/", ["true"], {"PATH": "/usr/bin"})
        self.assertIn("--clearenv", a)
        self.assertLess(a.index("--clearenv"), a.index("--setenv"))
        self.assertIn("--unshare-net", a)

    @unittest.skipUnless(box.available(), "bwrap not installed")
    def test_box_isolation(self):
        with tempfile.TemporaryDirectory() as priv, tempfile.TemporaryDirectory() as w:
            if not box.probe(priv):
                self.skipTest("bwrap cannot start here")
            home = os.path.realpath(os.environ.get("HOME", "/"))
            lst = socket.socket()      # a listener this test starts, outside the box: the box must not reach it
            lst.bind(("127.0.0.1", 0))
            lst.listen(1)
            self.addCleanup(lst.close)
            port = lst.getsockname()[1]
            script = ("import os, socket, sys\n"
                      "r = {}\n"
                      "r['env'] = sorted(os.environ)\n"
                      f"r['home'] = sorted(os.listdir({home!r})) if os.path.isdir({home!r}) else None\n"
                      f"r['priv'] = sorted(os.listdir({priv!r})) if os.path.isdir({priv!r}) else None\n"
                      f"try:\n    socket.create_connection(('127.0.0.1', {port}), timeout=2); r['net'] = True\n"
                      "except OSError:\n    r['net'] = False\n"
                      "print(repr(r))\n")
            pathlib.Path(priv, "secret").write_text("x")
            os.environ["VMC_TEST_CALLER_VAR"] = "must not reach the box"
            self.addCleanup(os.environ.pop, "VMC_TEST_CALLER_VAR", None)
            a = box.command(priv, w, ["/usr/bin/python3", "-I", "-c", script], {"PATH": "/usr/bin:/bin"}, writable=[w])
            out = runner_out(a)
            r = eval(out)  # noqa: S307 (our own repr)
            # only PATH from BV1; PWD (set at --chdir) and LC_CTYPE (Python's own C-locale coercion) come from inside
            self.assertLessEqual(set(r["env"]), {"PATH", "PWD", "LC_CTYPE"})
            self.assertIn("PATH", r["env"])
            self.assertNotIn("VMC_TEST_CALLER_VAR", r["env"])
            self.assertFalse(r["net"])
            self.assertEqual(r["priv"], [])
            # the home is an empty tmpfs; only the read-only toolchain dirs are bound back into it
            self.assertTrue(r["home"] is None or set(r["home"]) <= {".cargo", ".rustup"}, r["home"])


def runner_out(argv):
    import subprocess
    return subprocess.run(argv, capture_output=True, text=True, timeout=60).stdout


class SafeRead(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tmpdir(self))
        (self.d / "src").mkdir()
        (self.d / "src/lib.rs").write_text("fn x() {}\n")
        (self.d / "outside.txt").write_text("MARKER\n")

    def test_plain_file(self):
        with safe_read.Root(self.d) as r:
            self.assertEqual(r.read("src/lib.rs", 100), b"fn x() {}\n")

    def test_symlink_refused(self):
        os.symlink(self.d / "outside.txt", self.d / "src/link.rs")
        with safe_read.Root(self.d) as r:
            with self.assertRaisesRegex(safe_read.Refused, "symbolic link"):
                r.read("src/link.rs", 100)

    def test_symlinked_dir_refused(self):
        os.symlink(self.d / "src", self.d / "via")
        with safe_read.Root(self.d) as r:
            with self.assertRaises(safe_read.Refused):
                r.read("via/lib.rs", 100)

    def test_fifo_refused_without_blocking(self):
        os.mkfifo(self.d / "src/f.rs")
        with safe_read.Root(self.d) as r:
            with self.assertRaisesRegex(safe_read.Refused, "FIFO"):
                r.read("src/f.rs", 100)

    def test_hard_link_refused(self):
        os.link(self.d / "outside.txt", self.d / "src/h.rs")
        with safe_read.Root(self.d) as r:
            with self.assertRaisesRegex(safe_read.Refused, "hard link"):
                r.read("src/h.rs", 100)

    def test_size_cap(self):
        with safe_read.Root(self.d) as r:
            with self.assertRaisesRegex(safe_read.Refused, "over 3 bytes"):
                r.read("src/lib.rs", 3)

    def test_dotdot_refused(self):
        with safe_read.Root(self.d / "src") as r:
            with self.assertRaises(safe_read.Refused):
                r.read("../outside.txt", 100)  # selfcontained: a refused-path test input

    def test_walk_names_kinds(self):
        os.symlink("/etc/passwd", self.d / "src/p")
        os.mkfifo(self.d / "src/q")
        with safe_read.Root(self.d) as r:
            kinds = dict(r.walk("src"))
        self.assertEqual(kinds["src/p"], "a symbolic link")
        self.assertEqual(kinds["src/q"], "a FIFO")
        self.assertEqual(kinds["src/lib.rs"], "a regular file")


class Runner(unittest.TestCase):
    def test_classes(self):
        d = tmpdir(self)
        o, e = os.path.join(d, "o"), os.path.join(d, "e")
        self.assertEqual(runner.run(["true"], 10, o, e)["outcome"], "returned")
        self.assertEqual(runner.run(["sh", "-c", "kill -SEGV $$"], 10, o, e)["outcome"], "crashed")
        self.assertEqual(runner.run(["sleep", "5"], 0.5, o, e)["outcome"], "timed out")
        self.assertEqual(runner.run(["sh", "-c", "echo 'ERROR: AddressSanitizer: x' >&2"], 10, o, e)["outcome"],
                         "sanitizer")


class Report(unittest.TestCase):
    base = dict(c_path="c/", c_sha256="ab", cases=10, kept=["g"], seeds=[1], tested_build="sha256 x",
                coverage="coverage n/a", mode="bundle")

    def test_pass_and_scope(self):
        r = report.result_line(fails=[], claimed=["f"], exercised=1, **self.base)
        self.assertTrue(r.startswith("RESULT: PASS"))
        self.assertIn("1 of 1 claimed", r)

    def test_empty_claimed_never_passes(self):
        r = report.result_line(fails=[], claimed=[], exercised=0, **self.base)
        self.assertTrue(r.startswith("RESULT: FAIL"))

    def test_divergence(self):
        r = report.result_line(fails=[], claimed=["f"], first_divergence=("f", "[1,2,3,4,5,6]"), exercised=1, **self.base)
        self.assertIn("first divergence in f", r)


if __name__ == "__main__":
    unittest.main()
