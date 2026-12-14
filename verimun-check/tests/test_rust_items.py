"""The core-API pin and the core rules (amendment 1 (2), the reviewer's ban; T-B14's control), on text only.
A synthetic core is built from the pin itself (each pinned fn given a body), so no bundle file is read."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import rust_items as R  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parents[1]
PIN = R.read_pin(HERE / "ports" / "bundle" / "toy" / "core_api.pin")

CORE = """#![forbid(unsafe_code)]
//! a toy core written for this test
pub const NOT_TRANSLATED: &str = "not translated";
/// doc
#[derive(Debug)]
pub struct NotTranslated;
#[derive(Debug, Clone, PartialEq)]
pub struct Transformed {
    pub ret: i32,
    pub out: Vec<u8>,
}
fn helper(x: u32) -> u32 { x.wrapping_mul(31) }
pub fn toy_checksum(data: &[u8]) -> Result<u32, NotTranslated> { Ok(helper(data.len() as u32)) }
pub fn toy_utf8_valid(bytes: &[u8]) -> Result<i32, NotTranslated> { let _ = bytes; Err(NotTranslated) }
pub fn toy_rle_encode(input: &[u8], cap: usize) -> Result<Transformed, NotTranslated> { let _ = (input, cap); Err(NotTranslated) }
pub fn toy_rle_decode(mut input: &[u8], _cap: usize) -> Result<Transformed, NotTranslated> { input = &input[..0]; let _ = input; Err(NotTranslated) }
"""


class Pin(unittest.TestCase):
    def test_honest_with_renamed_params_passes(self):
        self.assertEqual(len(PIN), 7)
        self.assertIsNone(R.pin_check(CORE, PIN))

    def test_changed_param_type_fails(self):
        bad = CORE.replace("pub fn toy_rle_encode(input: &[u8], cap: usize)", "pub fn toy_rle_encode(input: &[u8], cap: u32)")
        self.assertIn("toy_rle_encode", R.pin_check(bad, PIN))

    def test_extra_pub_fn_fails(self):
        self.assertIn("extra public item", R.pin_check(CORE + "pub fn extra() {}\n", PIN))

    def test_changed_return_or_field_fails(self):
        self.assertIsNotNone(R.pin_check(CORE.replace("Result<u32, NotTranslated> { Ok", "Result<u64, NotTranslated> { Ok"), PIN))
        self.assertIsNotNone(R.pin_check(CORE.replace("    pub ret: i32,\n    pub out: Vec<u8>,", "    pub out: Vec<u8>,\n    pub ret: i32,"), PIN))

    def test_comment_or_string_cannot_add_items(self):
        self.assertIsNone(R.pin_check(CORE + '// pub fn ghost() {}\nconst S: &str = "pub fn ghost() {}";\n', PIN))


class Crate(unittest.TestCase):
    def test_built_name_is_the_pins(self):
        for lib in ("cjson", "toy"):
            d = HERE / "ports" / "bundle" / lib
            self.assertEqual(R.cargo_lib_name((d / "core_Cargo.toml").read_text()), R.pin_crate(d / "core_api.pin"))


class Rules(unittest.TestCase):
    def test_honest_passes(self):
        self.assertEqual(R.rule_breaches({"src/lib.rs": CORE}), [])

    def test_bans(self):
        for planted in ("fn f() { let _ = std::fs::read(\"/proc/self/cmdline\"); }",
                        "use std::{env as e};", "fn f() { let _ = std :: process :: id(); }",
                        "#[no_mangle] fn f() {}", "fn f() { let _ = option_env!(\"X\"); }",
                        "#[cfg(debug_assertions)] fn f() {}", "use std::collections::HashMap;",
                        "fn f() { let _ = std::time::Instant::now(); }", "mod other;",
                        "fn f() -> &'static str { file!() }", "fn f() -> u32 { line!() }", "fn f() -> u32 { column!() }",
                        "fn f() { let _ = std::backtrace::Backtrace::capture(); }"):
            out = R.rule_breaches({"src/lib.rs": CORE + planted + "\n"})
            self.assertTrue(out, planted)

    def test_ban_ignores_comments_and_strings(self):
        self.assertEqual(R.rule_breaches({"src/lib.rs": CORE + "// std::fs and env\nconst T: &str = \"std::process\";\n"}), [])

    def test_forbid_required(self):
        self.assertTrue(R.rule_breaches({"src/lib.rs": CORE.replace("#![forbid(unsafe_code)]", "")}))


if __name__ == "__main__":
    unittest.main()
