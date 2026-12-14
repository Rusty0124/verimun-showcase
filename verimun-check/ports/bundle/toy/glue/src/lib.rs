//! BV1's glue for toy bundle mode (amendment 1 (1); spec/toy_core_api_meaning.md): the four toy functions over the
//! copied core's pinned API. The glue decides no value: it passes the input and the capacity, returns `ret`, and when
//! `ret >= 0` writes `out` (exactly `ret` bytes, at most `cap`, or the worker aborts); when `ret < 0` it writes nothing.
#![allow(clippy::missing_safety_doc)]

use std::os::raw::c_int;
use toy_core as core;

extern "C" {
    fn abort() -> !;
}

static mut PROBE: bool = false;
static mut NT_MASK: u32 = 0;
#[no_mangle]
pub unsafe extern "C" fn vmc_glue_probe_begin() {
    PROBE = true;
    NT_MASK = 0;
}
#[no_mangle]
pub unsafe extern "C" fn vmc_glue_probe_mask() -> u32 {
    NT_MASK
}
unsafe fn not_translated(bit: u32) {
    if PROBE {
        NT_MASK |= 1 << bit;
    } else {
        abort();
    }
}
unsafe fn input<'a>(p: *const u8, n: usize) -> &'a [u8] {
    if n == 0 { &[] } else { std::slice::from_raw_parts(p, n) }
}

#[no_mangle]
pub unsafe extern "C" fn toy_checksum(data: *const u8, n: usize) -> u32 {
    match core::toy_checksum(input(data, n)) {
        Ok(v) => v,
        Err(_) => {
            not_translated(0);
            0
        }
    }
}
#[no_mangle]
pub unsafe extern "C" fn toy_utf8_valid(s: *const u8, n: usize) -> c_int {
    match core::toy_utf8_valid(input(s, n)) {
        Ok(v) => v,
        Err(_) => {
            not_translated(1);
            0
        }
    }
}
unsafe fn transformed(r: Result<core::Transformed, core::NotTranslated>, out: *mut u8, cap: usize, bit: u32) -> c_int {
    match r {
        Ok(t) => {
            if t.ret >= 0 {
                let k = t.ret as usize;
                if t.out.len() != k || k > cap {
                    abort();      // the core broke its own contract: DIFFERENT
                }
                if k > 0 {
                    std::ptr::copy_nonoverlapping(t.out.as_ptr(), out, k);
                }
            }
            t.ret
        }
        Err(_) => {
            not_translated(bit);
            -1
        }
    }
}
#[no_mangle]
pub unsafe extern "C" fn toy_rle_encode(inp: *const u8, n: usize, out: *mut u8, cap: usize) -> c_int {
    transformed(core::toy_rle_encode(input(inp, n), cap), out, cap, 2)
}
#[no_mangle]
pub unsafe extern "C" fn toy_rle_decode(inp: *const u8, n: usize, out: *mut u8, cap: usize) -> c_int {
    transformed(core::toy_rle_decode(input(inp, n), cap), out, cap, 3)
}
