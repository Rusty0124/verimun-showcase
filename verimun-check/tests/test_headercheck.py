"""B4 / T-B3 (c): the bundle's API description against the buyer's header (needs VMC_TEST_BUNDLE_DIR and
VMC_TEST_CJSON_DIR). The honest description agrees; a parameter type changed and a name the header does not declare are
each a named FAIL; a description absent is nothing to check."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import box, headercheck  # noqa: E402

B, C = os.environ.get("VMC_TEST_BUNDLE_DIR"), os.environ.get("VMC_TEST_CJSON_DIR")


@unittest.skipUnless(B and C and box.available(), "VMC_TEST_BUNDLE_DIR / VMC_TEST_CJSON_DIR not set, or no bwrap")
class HeaderCheck(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="vmc-test-"))
        if not os.environ.get("VMC_KEEP"):
            self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "p").mkdir()

    def desc(self, name, edit):
        b = self.d / name
        (b / "harness" / "description").mkdir(parents=True)
        s = (pathlib.Path(B) / "harness" / "description" / "api.toml").read_text()
        (b / "harness" / "description" / "api.toml").write_text(edit(s))
        return b

    def test_honest(self):
        self.assertEqual(headercheck.check(pathlib.Path(B), C, "cJSON.h", [], self.d / "w", self.d / "p"), [])

    def test_type_changed(self):
        b = self.desc("t", lambda s: s.replace("cJSON_ParseWithLength(const char *value, size_t buffer_length)",
                                               "cJSON_ParseWithLength(const char *value, int buffer_length)"))
        out = headercheck.check(b, C, "cJSON.h", [], self.d / "w", self.d / "p")
        self.assertTrue(any("cJSON_ParseWithLength a type that differs" in f for f in out), out)

    def test_undeclared(self):
        b = self.desc("u", lambda s: s.replace('proto = "cJSON *cJSON_Parse(const char *value)"',
                                               'proto = "cJSON *cJSON_ParseX(const char *value)"'))
        out = headercheck.check(b, C, "cJSON.h", [], self.d / "w", self.d / "p")
        self.assertTrue(any("cJSON_ParseX not declared" in f for f in out), out)

    def test_absent(self):
        (self.d / "e").mkdir()
        self.assertEqual(headercheck.check(self.d / "e", C, "cJSON.h", [], self.d / "w", self.d / "p"), [])


if __name__ == "__main__":
    unittest.main()
