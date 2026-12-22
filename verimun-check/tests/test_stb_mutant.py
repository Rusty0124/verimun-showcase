"""stb S-D (DRAFT): the pure-Python parts. No box, no cargo.
  - drop_given: a mutant whose start line is the BEGIN line, inside, or the END line goes; one line before BEGIN and
    one after END stay; a mutant with no start line, or in another file, is refused (fail closed);
  - the classes: stb's table is dev_common's plus not-graded (15); dev_common's own table is unchanged;
  - run_sample's report counts every class of the table it is given (a fake list, corpus and child; the child is a
    Python one-liner that prints a verdict and exits with a class's code);
  - a code-review fix: port_timeouts counts the port record's "timed out" cases; compare_only's verdict ends with
    the "port per-case timeouts N" suffix, and run_sample's report counts a caught-mismatch that hung."""
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import dev_common, stb_mutant  # noqa: E402
from verimun_check.ports import stb_shim  # noqa: E402


def m(line, file="src/lib.rs"):
    return {"name": f"src/lib.rs:{line}:1: x", "file": file, "span": {"start": {"line": line}}, "diff": ""}


class DropGiven(unittest.TestCase):
    TEXT = "a\nb\n" + stb_shim.GIVEN_BEGIN + "\nc\n" + stb_shim.GIVEN_END + "\nd\n"      # BEGIN line 3, END line 5

    def test_bounds(self):
        kept, dropped = stb_mutant.drop_given([m(2), m(3), m(4), m(5), m(6)], self.TEXT)
        self.assertEqual([x["span"]["start"]["line"] for x in kept], [2, 6])
        self.assertEqual([x["span"]["start"]["line"] for x in dropped], [3, 4, 5])

    def test_refusals(self):
        with self.assertRaises(stb_mutant.LdError):
            stb_mutant.drop_given([{"name": "n", "file": "src/lib.rs"}], self.TEXT)
        with self.assertRaises(stb_mutant.LdError):
            stb_mutant.drop_given([m(2, file="src/other.rs")], self.TEXT)


class Classes(unittest.TestCase):
    def test_tables(self):
        self.assertEqual(dev_common.CLASSES, {"survived": 10, "caught-mismatch": 11, "caught-other": 12,
                                              "unviable": 13, "error": 14})
        self.assertEqual(stb_mutant.CLASSES, {**dev_common.CLASSES, "not-graded": 15})


class RunSampleClasses(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbmut-"))
        self.addCleanup(shutil.rmtree, self.t, True)

    def test_not_graded_is_counted(self):
        pinned = self.t / "pinned"
        (pinned / "core" / "src").mkdir(parents=True)
        (pinned / "core" / "src" / "lib.rs").write_text("x\n")
        sums = self.t / "sums"
        sums.write_text("".join(f"{dev_common.pins.sha256(p)}  {p.relative_to(pinned)}\n"
                                for p in sorted(pinned.rglob("*")) if p.is_file()))
        muts = [{"name": "src/lib.rs:1:1: x", "file": "src/lib.rs", "diff": "--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n"}]
        # the baseline survives (exit 10); the mutant is not-graded (exit 15)
        code = ("import sys; p=sys.argv[1]; ok=open(p+'/core/src/lib.rs').read()=='x\\n'; "
                "print('S-D VERDICT: '+('survived — b' if ok else 'not-graded — m')); sys.exit(10 if ok else 15)")

        def child(port, keep, w, s):
            return [sys.executable, "-I", "-c", code, str(port)]

        lines = dev_common.run_sample(pinned, sums, 1, 5, 0, self.t / "w", list_fn=lambda *a: (muts, "0" * 64, None),
                                      corpus_fn=lambda s: ([], "C 1\n"), child_argv=child, plan_what="test",
                                      label="S-D", child_name="stb-mutant", seed=1, corpus_seed=2, log=lambda s: None,
                                      timeout_min=60, crate_rel="core", classes=stb_mutant.CLASSES)
        self.assertIn("not-graded 1 (100%)", lines[0])
        self.assertIn("survived 0 (0%)", lines[0])


class PortTimeouts(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-stbmut-"))
        self.addCleanup(shutil.rmtree, self.t, True)

    def test_count(self):
        p = self.t / "port.jsonl"
        p.write_text('{"c":"k","b":"x","case":1,"rec":"00"}\n'
                     '{"c":"k","b":"x","case":1,"done":true,"outcome":"timed out","us":5}\n'
                     '{"c":"k","b":"x","case":2,"done":true,"outcome":"returned","us":5}\n'
                     '{"c":"k","b":"x","case":3,"done":true,"outcome":"timed out","us":5}\n'
                     '{"c":"k","b":"x","end":true,"cases":3}\n')
        self.assertEqual(stb_mutant.port_timeouts(p), 2)
        self.assertEqual(stb_mutant.port_timeouts(self.t / "none.jsonl"), 0)

    def test_the_verdict_carries_the_suffix(self):
        src = pathlib.Path(stb_mutant.__file__).read_text()
        self.assertIn("port per-case timeouts {timeouts}\", log)", src)
        self.assertIn("timeouts += port_timeouts(sd / \"port.jsonl\")", src)

    def test_the_report_counts_a_hang(self):
        pinned = self.t / "pinned"
        (pinned / "core" / "src").mkdir(parents=True)
        (pinned / "core" / "src" / "lib.rs").write_text("x\n")
        sums = self.t / "sums"
        sums.write_text("".join(f"{dev_common.pins.sha256(p)}  {p.relative_to(pinned)}\n"
                                for p in sorted(pinned.rglob("*")) if p.is_file()))
        muts = [{"name": "src/lib.rs:1:1: x", "file": "src/lib.rs", "diff": "--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n"}]
        code = ("import sys; p=sys.argv[1]; ok=open(p+'/core/src/lib.rs').read()=='x\\n'; "
                "print('S-D VERDICT: '+('survived — b; shim FAIL events 0; port per-case timeouts 0' if ok else "
                "'caught-mismatch — m; shim FAIL events 0; port per-case timeouts 2')); sys.exit(10 if ok else 11)")

        def child(port, keep, w, s):
            return [sys.executable, "-I", "-c", code, str(port)]

        lines = dev_common.run_sample(pinned, sums, 1, 5, 0, self.t / "w", list_fn=lambda *a: (muts, "0" * 64, None),
                                      corpus_fn=lambda s: ([], "C 1\n"), child_argv=child, plan_what="test",
                                      label="S-D", child_name="stb-mutant", seed=1, corpus_seed=2, log=lambda s: None,
                                      timeout_min=60, crate_rel="core", classes=stb_mutant.CLASSES)
        self.assertIn("caught-mismatch 1 (100%)", lines[0])
        self.assertIn("(caught at least partly because it hung, not only because the output differed): 1",
                      "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
