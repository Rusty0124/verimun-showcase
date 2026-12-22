"""T-B13: the comparison step is separate from the ports (section P; BV1.17).
  (a) a static check: compare_proc.py, records.py and reduce.py import nothing from verimun_check.ports, and the ports import
      nothing from records' comparison or compare_proc; a planted import is caught (the control);
  (b) under strace -f, the comparison process opens only the two record files and Python's own files (the standard
      library, its own two modules), and execs nothing after its own start; a planted open of another file is caught
      (the control: the same trace rule on a process that also opens a bundle-like file)."""
import ast
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from verimun_check import engine  # noqa: E402

PKG = ROOT / "verimun_check"


def imports_of(path):
    tree = ast.parse(path.read_text())
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mod = n.module or ""
            out |= {f"{'.' * n.level}{mod}.{a.name}" if mod else f"{'.' * n.level}{a.name}" for a in n.names}
    return out


def static_breaches(pkg):
    bad = []
    for f in ("compare_proc.py", "records.py", "reduce.py"):
        for imp in imports_of(pkg / f):
            if set(imp.strip(".").split(".")) & {"ports", "engine", "check", "box", "bundle", "runner"}:
                bad.append(f"{f} imports {imp}")
    for f in (pkg / "ports").rglob("*.py"):
        for imp in imports_of(f):
            if "compare_proc" in imp or re.search(r"\brecords\b", imp):
                bad.append(f"{f.name} imports {imp}")
    return bad


def trace_breaches(trace, allowed_files):
    """Opens of anything but the allowed files and Python's own tree; execve after the first."""
    py = {sysconfig.get_paths()[k] for k in ("stdlib", "platstdlib")} | {str(PKG), sys.prefix, "/usr/lib", "/lib", "/etc/ld.so",
                                                                        "/proc/self", "/dev/", "/usr/share/zoneinfo",
                                                                        "/proc/sys/vm/overcommit_memory", "/etc/localtime"}
    py.add(str(ROOT))      # the package root itself (on sys.path), not a file in it
    bad, execs = [], 0
    for line in pathlib.Path(trace).read_text().splitlines():
        m = re.search(r'(openat|open)\((?:AT_FDCWD, )?"([^"]*)"', line)
        if m:
            path = m.group(2)
            if path in allowed_files or path == str(ROOT) or any(path.startswith(p) for p in py - {str(ROOT)}) or "ENOENT" in line:
                continue
            bad.append(path)
        if "execve(" in line and "= 0" in line:
            execs += 1
    if execs > 1:
        bad.append(f"{execs - 1} execs after the start")
    return bad


class Separation(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):
            self.addCleanup(shutil.rmtree, self.d, True)

    def test_static(self):
        self.assertEqual(static_breaches(PKG), [])
        planted = self.d / "pkg"
        shutil.copytree(PKG, planted, ignore=shutil.ignore_patterns("__pycache__"))
        line = "from verimun_check import records, reduce  # noqa: E402"
        src = (planted / "compare_proc.py").read_text()
        self.assertEqual(src.count(line), 1)      # the control must plant, or it proves nothing
        (planted / "compare_proc.py").write_text(src.replace(line, line + "\nfrom verimun_check.ports import bundle"))
        self.assertTrue(static_breaches(planted))
        # reduce.py is covered too (a second control, on a fresh copy)
        planted2 = self.d / "pkg2"
        shutil.copytree(PKG, planted2, ignore=shutil.ignore_patterns("__pycache__"))
        (planted2 / "reduce.py").write_text("from . import engine\n" + (planted2 / "reduce.py").read_text())
        self.assertTrue(any("reduce.py" in b for b in static_breaches(planted2)))

    @unittest.skipUnless(shutil.which("strace"), "no strace")
    def test_trace(self):
        o, p = self.d / "o.jsonl", self.d / "p.jsonl"
        for path, side, c in ((o, "oracle", "co"), (p, "port", "cp")):
            with open(path, "w") as f:
                f.write(json.dumps({"vmc": 1, "side": side, "c": c, "b": "b"}) + "\n")
                f.write(json.dumps({"c": c, "b": "b", "case": 0, "rec": json.dumps({"step": 0, "call": "f", "obs": {}}).encode().hex()}) + "\n")
                f.write(json.dumps({"c": c, "b": "b", "case": 0, "done": True, "outcome": "returned", "us": 1}) + "\n")
                f.write(json.dumps({"c": c, "b": "b", "end": True, "cases": 1}) + "\n")
        tr = self.d / "trace.txt"
        res = engine.compare_files(o, p, ("co", "b"), ("cp", "b"), 1, trace=tr)
        self.assertEqual(res["verdicts"][0][0], "SAME")
        self.assertEqual(trace_breaches(tr, {str(o), str(p)}), [])
        # stb S-A: the same rule with stb's reduction applied in the comparison process (reduce.py is the package's
        # own file)
        tr4 = self.d / "trace4.txt"
        res = engine.compare_files(o, p, ("co", "b"), ("cp", "b"), 1, trace=tr4, reduction="stb")
        self.assertEqual(res["verdicts"][0][0], "SAME")
        self.assertEqual(trace_breaches(tr4, {str(o), str(p)}), [])
        # the control: the same rule on a trace that also opened a bundle file
        bundle_file = self.d / "bundle_lib.rs"
        bundle_file.write_text("x")
        tr2 = self.d / "trace2.txt"
        subprocess.run(["strace", "-f", "-qq", "-e", "trace=openat,open,execve", "-o", str(tr2), sys.executable, "-I", "-c",
                        f"open({str(bundle_file)!r}).read()"], check=True)
        self.assertIn(str(bundle_file), trace_breaches(tr2, {str(o), str(p)}))


if __name__ == "__main__":
    unittest.main()
