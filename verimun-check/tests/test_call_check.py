"""The hybrid's C object (the reviewer's fix 1 on slice 3 part 3), with a control each way, on a tiny C file of its own:
  - a local call that bypasses the symbol (-fPIC -fno-semantic-interposition) is caught by bundle.call_check;
  - under engine.NOINLINE, the same caller keeps a call through a relocation against the claimed symbol (not inlined,
    not local), and call_check finds nothing;
  - without NOINLINE at -O2, the compiler may inline it: then no call is left at all, which is what the flags prevent
    (recorded, not asserted: whether this compiler inlines here is its choice)."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import engine  # noqa: E402
from verimun_check.ports import bundle  # noqa: E402

SRC = "int cJSON_IsArray(const void *p) { return p != 0; }\nint caller(const void *p) { return cJSON_IsArray(p) + 1; }\n"


class CallCheck(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):
            self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "t.c").write_text(SRC)
        self.cc = engine._cc()

    def obj(self, name, flags):
        o = self.d / f"{name}.o"
        subprocess.run([self.cc, *flags, "-c", str(self.d / "t.c"), "-o", str(o)], check=True)
        return o

    def calls_with_reloc(self, o):
        out = subprocess.run(["objdump", "-dr", str(o)], capture_output=True, text=True).stdout
        return "cJSON_IsArray" in "".join(l for l in out.splitlines() if "R_X86_64" in l)

    def test_local_call_caught(self):
        if engine.cc_kind(self.cc) != "gcc":
            self.skipTest("the local-alias control is gcc's")
        o = self.obj("local", ["-O1", "-fPIC", "-fno-semantic-interposition", "-fno-inline"])
        self.assertTrue(bundle.call_check(o, {"cJSON_IsArray"}))

    def test_noinline_set_keeps_the_symbol(self):
        o = self.obj("noinline", ["-O2", *engine.NOINLINE[engine.cc_kind(self.cc)]])
        self.assertEqual(bundle.call_check(o, {"cJSON_IsArray"}), [])
        self.assertTrue(self.calls_with_reloc(o), "under NOINLINE the caller must call through the symbol")


if __name__ == "__main__":
    unittest.main()
