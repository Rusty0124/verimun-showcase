//! stb S-C's stand-in: a test fixture for the coverage plumbing, not a port. It wraps two stb functions
//! through the linker's --wrap and calls the C through FFI, so it changes no answer. One pure-Rust helper with branches
//! gives llvm-cov real regions. Its `initial_size == 0` arm is never reached by the generator (rule r3 §3:
//! initial_size 0 is outside the domain), which gives the unreachable list a real region to key on.
use core::ffi::{c_char, c_int};

extern "C" {
    fn __real_stbi_zlib_decode_malloc_guesssize(buf: *const c_char, len: c_int, initial: c_int, outlen: *mut c_int)
        -> *mut c_char;
    fn __real_stbi_failure_reason() -> *const c_char;
}

/// The class of a zlib initial_size: negative, zero (outside the generator's domain), or positive.
#[inline(never)]
fn size_class(n: c_int) -> u8 {
    if n < 0 {
        0
    } else if n == 0 {
        1
    } else {
        2
    }
}

/// # Safety
/// The arguments are the C function's own; the call passes them through unchanged.
#[no_mangle]
pub unsafe extern "C" fn __wrap_stbi_zlib_decode_malloc_guesssize(buf: *const c_char, len: c_int, initial: c_int,
                                                                  outlen: *mut c_int) -> *mut c_char {
    core::hint::black_box(size_class(initial));
    __real_stbi_zlib_decode_malloc_guesssize(buf, len, initial, outlen)
}

/// # Safety
/// No arguments; the C's own answer is returned.
#[no_mangle]
pub unsafe extern "C" fn __wrap_stbi_failure_reason() -> *const c_char {
    __real_stbi_failure_reason()
}
