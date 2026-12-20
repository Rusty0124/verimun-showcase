//! verimun-check's stb hybrid shim, Rust half (DRAFT; texts b r1 and b3 r2,
//! build/review/STB_zlib_png_texts_b_SD_SE_DRAFT.md and STB_zlib_png_texts_b3_r2_DRAFT.md).
//!
//! The port's Rust core behind stb_image's C ABI for the 15 zlib_png functions the port provides (the 18 claimed,
//! minus stbi_loadf_from_memory and stbi_is_hdr_from_memory, which stay the C, and stbi_failure_reason, which is the
//! C's one reason slot). Every other public name is the C (c_fallback.c).
//!
//! What it calls in the core (b1): Context::from_memory, Context::from_source, Context::buffered_unconsumed, the
//! Source trait, load, load_16, info, is_16_bit, zlib_decode_guesssize, zlib_decode_into, the Load / Decoded /
//! Reason / DecodeOptions types, and Buf::len and Buf::as_slice (the reviewer's carve-out). Nothing else of the
//! core's, and nothing of the given region beyond that carve-out: tests/test_stb_shim.py greps for it.
//!
//! The fallback (b3): a loader's NotPng runs the C's own loader on a fresh C context over the same input; info and
//! is_16 run the C's chain, with the C's PNG step for the context's state only and the core's PNG answer in its
//! place. Whatever can't be reproduced exactly fails closed: the shim writes `vmc shim: FAIL …` to stderr and
//! aborts, which the check names `FAIL [S-shim] …`.
#![deny(unsafe_op_in_unsafe_fn)]

use std::os::raw::{c_char, c_int, c_long, c_void};

use stbi_fresh_core::{
    info, is_16_bit, load, load_16, zlib_decode_guesssize, zlib_decode_into, Context, DecodeOptions, Load, Reason,
    Source,
};

// ------------------------------------------------------------------------------------------ the C we call

type File = c_void;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct IoCallbacks {
    read: Option<unsafe extern "C" fn(*mut c_void, *mut c_char, c_int) -> c_int>,
    skip: Option<unsafe extern "C" fn(*mut c_void, c_int)>,
    eof: Option<unsafe extern "C" fn(*mut c_void) -> c_int>,
}

#[repr(C)]
struct CCtx {
    _private: [u8; 0],
}

extern "C" {
    fn malloc(n: usize) -> *mut c_void;
    fn abort() -> !;
    fn fopen(path: *const c_char, mode: *const c_char) -> *mut File;
    fn fclose(f: *mut File) -> c_int;
    fn fread(p: *mut c_void, size: usize, n: usize, f: *mut File) -> usize;
    fn fseek(f: *mut File, off: c_long, whence: c_int) -> c_int;
    fn ftell(f: *mut File) -> c_long;
    fn fgetc(f: *mut File) -> c_int;
    fn ungetc(c: c_int, f: *mut File) -> c_int;
    fn feof(f: *mut File) -> c_int;
    fn ferror(f: *mut File) -> c_int;

    // c_fallback.c
    fn vmc_flags(flip: *mut c_int, unpremul: *mut c_int, iphone: *mut c_int);
    fn vmc_set_reason(s: *const u8, n: usize);
    fn vmc_set_reason_chunk(t: *const u8);
    fn vmc_event(line: *const u8, n: usize);
    fn vmc_ctx_mem(b: *const u8, len: c_int) -> *mut CCtx;
    fn vmc_ctx_cb(cb: *const IoCallbacks, u: *mut c_void) -> *mut CCtx;
    fn vmc_ctx_file(f: *mut File) -> *mut CCtx;
    fn vmc_ctx_free(c: *mut CCtx);
    fn vmc_ctx_reads(c: *const CCtx) -> c_int;
    fn vmc_ctx_nlog(c: *const CCtx) -> c_int;
    fn vmc_ctx_entry(c: *const CCtx, i: c_int, t: *mut c_char, n: *mut c_int, got: *mut c_int, bytes: *mut *const u8);
    fn vmc_ctx_c_png(c: *const CCtx) -> c_int;
    fn vmc_ctx_png_reason(c: *const CCtx) -> *const c_char;
    fn vmc_step_jpeg_info(c: *mut CCtx, x: *mut c_int, y: *mut c_int, comp: *mut c_int) -> c_int;
    fn vmc_step_png_info_state(c: *mut CCtx);
    fn vmc_step_png_is16_state(c: *mut CCtx);
    fn vmc_step_info_rest(c: *mut CCtx, x: *mut c_int, y: *mut c_int, comp: *mut c_int) -> c_int;
    fn vmc_step_is16_rest(c: *mut CCtx) -> c_int;

    fn vmc_c_stbi_load_from_memory(b: *const u8, len: c_int, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u8;
    fn vmc_c_stbi_load_16_from_memory(b: *const u8, len: c_int, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u16;
    fn vmc_c_stbi_load_from_callbacks(cb: *const IoCallbacks, u: *mut c_void, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u8;
    fn vmc_c_stbi_load_from_file(f: *mut File, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u8;
}

const SEEK_SET: c_int = 0;
const SEEK_CUR: c_int = 1;
const EOF: c_int = -1;
const PNG_SIG: [u8; 8] = [137, 80, 78, 71, 13, 10, 26, 10];
/// The C's callback buffer, sizeof(stbi__context.buffer_start) (:815): each of its refills asks for this many bytes.
const C_BUFLEN: usize = 128;

// ------------------------------------------------------------------------------------------ events and fails

fn event(s: &str) {
    let line = format!("vmc shim: {s}\n");
    // SAFETY: vmc_event writes n bytes from a live buffer of that length to fd 2.
    unsafe { vmc_event(line.as_ptr(), line.len()) }
}

fn shim_fail(s: &str) -> ! {
    event(&format!("FAIL {s}"));
    // SAFETY: abort never returns; the driver's parent sees a crashed case and the FAIL line above.
    unsafe { abort() }
}

fn set_reason(r: Option<Reason>) {
    match r {
        None => {}      // the C's reason, unchanged
        // SAFETY: s is a live &'static str; vmc_set_reason copies at most 63 of its n bytes.
        Some(Reason::Static(s)) => unsafe { vmc_set_reason(s.as_ptr(), s.len()) },
        // SAFETY: t is a live 4-byte array; vmc_set_reason_chunk reads exactly 4 bytes.
        Some(Reason::UnknownChunk(t)) => unsafe { vmc_set_reason_chunk(t.as_ptr()) },
    }
}

fn options() -> DecodeOptions {
    let (mut f, mut u, mut i) = (0, 0, 0);
    // SAFETY: three live c_ints, written once each.
    unsafe { vmc_flags(&mut f, &mut u, &mut i) };
    DecodeOptions { flip_vertically: f != 0, unpremultiply: u != 0, convert_iphone_to_rgb: i != 0 }
}

/// The int out-params: read the caller's values in (so "not written" stays not written), let the core write, and copy
/// back. A NULL pointer gets a local that is never copied back.
struct Outs {
    p: [*mut c_int; 3],
    v: [i32; 3],
}

impl Outs {
    /// # Safety
    /// Each non-NULL pointer is valid for reads and writes of one c_int for the call's duration.
    unsafe fn new(x: *mut c_int, y: *mut c_int, comp: *mut c_int) -> Self {
        let p = [x, y, comp];
        let mut v = [0i32; 3];
        for i in 0..3 {
            if !p[i].is_null() {
                // SAFETY: non-NULL and valid per this function's contract.
                v[i] = unsafe { *p[i] };
            }
        }
        Outs { p, v }
    }
    fn store(&self) {
        for i in 0..3 {
            if !self.p[i].is_null() {
                // SAFETY: non-NULL and valid per Outs::new's contract, which the exported caller upholds.
                unsafe { *self.p[i] = self.v[i] };
            }
        }
    }
}

/// A port result copied into C heap memory, freed by the C's stbi_image_free (free).
fn to_c_heap<T: Copy>(v: &[T]) -> *mut T {
    let n = std::mem::size_of_val(v);
    // SAFETY: malloc of n bytes (at least 1, so a zero-size result is still a non-NULL block, as the C's calloc gives).
    let p = unsafe { malloc(n.max(1)) } as *mut T;
    if p.is_null() {
        return p;
    }
    // SAFETY: p holds n bytes, v is n bytes, and they don't overlap (p is fresh).
    unsafe { std::ptr::copy_nonoverlapping(v.as_ptr(), p, v.len()) };
    p
}

/// # Safety
/// b is NULL with len <= 0, or valid for len bytes.
unsafe fn slice<'a>(b: *const u8, len: c_int) -> &'a [u8] {
    if b.is_null() || len <= 0 {
        // a negative length is the C's empty input (zbuffer_end < zbuffer: stbi__zeof at once); NULL never reaches here
        // with len > 0 in the family's scripts
        &[]
    } else {
        // SAFETY: valid for len bytes per this function's contract.
        unsafe { std::slice::from_raw_parts(b, len as usize) }
    }
}

// ------------------------------------------------------------------------------------------ Sources

/// The user's callbacks, recorded (for a loader's NotPng replay to the C).
struct UserCb {
    cb: IoCallbacks,
    u: *mut c_void,
    log: Vec<Entry>,
}

#[derive(Clone)]
enum Entry {
    Read { asked: usize, got: Vec<u8> },
    Skip(i32),
    Eof(bool),
}

impl Source for UserCb {
    fn read(&mut self, buf: &mut [u8]) -> usize {
        let f = self.cb.read.unwrap_or_else(|| shim_fail("the callbacks have no read"));
        // SAFETY: buf is live for buf.len() bytes; the user's read writes at most that many (stbi_io_callbacks' contract).
        let n = unsafe { f(self.u, buf.as_mut_ptr() as *mut c_char, buf.len() as c_int) };
        let n = n.clamp(0, buf.len() as c_int) as usize;
        self.log.push(Entry::Read { asked: buf.len(), got: buf[..n].to_vec() });
        n
    }
    fn skip(&mut self, n: i32) {
        let f = self.cb.skip.unwrap_or_else(|| shim_fail("the callbacks have no skip"));
        // SAFETY: the user's own skip with its own user pointer.
        unsafe { f(self.u, n) };
        self.log.push(Entry::Skip(n));
    }
    fn eof(&mut self) -> bool {
        let f = self.cb.eof.unwrap_or_else(|| shim_fail("the callbacks have no eof"));
        // SAFETY: the user's own eof with its own user pointer.
        let e = unsafe { f(self.u) } != 0;
        self.log.push(Entry::Eof(e));
        e
    }
}

/// FILE*, with the C's own stdio semantics (:850-868).
struct FileSrc(*mut File);

impl Source for FileSrc {
    fn read(&mut self, buf: &mut [u8]) -> usize {
        // SAFETY: buf is live for buf.len() bytes; self.0 is the caller's open FILE*.
        unsafe { fread(buf.as_mut_ptr() as *mut c_void, 1, buf.len(), self.0) }
    }
    fn skip(&mut self, n: i32) {
        // SAFETY: the caller's open FILE*; the same three calls as stbi__stdio_skip (:856-863).
        unsafe {
            fseek(self.0, n as c_long, SEEK_CUR);
            let ch = fgetc(self.0);
            if ch != EOF {
                ungetc(ch, self.0);
            }
        }
    }
    fn eof(&mut self) -> bool {
        // SAFETY: the caller's open FILE*.
        unsafe { feof(self.0) != 0 || ferror(self.0) != 0 }
    }
}

/// The chain's replay (b3 r2 step 4): the C context's recorded calls, served in order. Anything past the log, or a
/// call of another kind or size than the C made, fails closed.
struct Replay {
    c: *const CCtx,
    i: c_int,
    n: c_int,
}

impl Replay {
    fn new(c: *const CCtx) -> Self {
        // SAFETY: c is a live context from vmc_ctx_*.
        Replay { c, i: 0, n: unsafe { vmc_ctx_nlog(c) } }
    }
    fn next(&mut self, want: u8) -> (c_int, c_int, *const u8) {
        if self.i >= self.n {
            shim_fail("the port read past the C's PNG step");
        }
        let (mut t, mut n, mut got, mut b) = (0 as c_char, 0, 0, std::ptr::null());
        // SAFETY: i < nlog; four live out-params.
        unsafe { vmc_ctx_entry(self.c, self.i, &mut t, &mut n, &mut got, &mut b) };
        self.i += 1;
        if t as u8 != want {
            shim_fail("the port's callback calls differ from the C's PNG step");
        }
        (n, got, b)
    }
}

impl Source for Replay {
    fn read(&mut self, buf: &mut [u8]) -> usize {
        let (asked, got, b) = self.next(b'r');
        if asked as usize != buf.len() {
            shim_fail("the port's callback calls differ from the C's PNG step");
        }
        let got = got.clamp(0, asked) as usize;
        if got > 0 {
            // SAFETY: the C recorded got bytes at b; buf holds at least asked >= got bytes.
            unsafe { std::ptr::copy_nonoverlapping(b, buf.as_mut_ptr(), got) };
        }
        got
    }
    fn skip(&mut self, n: i32) {
        let (m, _, _) = self.next(b's');
        if m != n {
            shim_fail("the port's callback calls differ from the C's PNG step");
        }
    }
    fn eof(&mut self) -> bool {
        self.next(b'e').1 != 0
    }
}

/// A loader's NotPng, callbacks form: the C reads the recorded calls first, then the live callbacks.
struct ReplayFwd {
    log: Vec<Entry>,
    i: usize,
    cb: IoCallbacks,
    u: *mut c_void,
}

unsafe extern "C" fn rf_read(p: *mut c_void, data: *mut c_char, size: c_int) -> c_int {
    // SAFETY: p is the ReplayFwd passed with these callbacks, live for the C call.
    let r = unsafe { &mut *(p as *mut ReplayFwd) };
    if r.i < r.log.len() {
        let Entry::Read { asked, got } = &r.log[r.i] else { shim_fail("the C's callback calls differ from the port's") };
        if *asked != size as usize {
            shim_fail("the C's callback calls differ from the port's");
        }
        // SAFETY: data holds size >= got.len() bytes (the C's buffer).
        unsafe { std::ptr::copy_nonoverlapping(got.as_ptr(), data as *mut u8, got.len()) };
        r.i += 1;
        return got.len() as c_int;
    }
    let f = r.cb.read.unwrap_or_else(|| shim_fail("the callbacks have no read"));
    // SAFETY: the user's own read, forwarded with the C's buffer and size.
    unsafe { f(r.u, data, size) }
}

unsafe extern "C" fn rf_skip(p: *mut c_void, n: c_int) {
    // SAFETY: as rf_read.
    let r = unsafe { &mut *(p as *mut ReplayFwd) };
    if r.i < r.log.len() {
        match r.log[r.i] {
            Entry::Skip(m) if m == n => {
                r.i += 1;
                return;
            }
            _ => shim_fail("the C's callback calls differ from the port's"),
        }
    }
    let f = r.cb.skip.unwrap_or_else(|| shim_fail("the callbacks have no skip"));
    // SAFETY: the user's own skip.
    unsafe { f(r.u, n) }
}

unsafe extern "C" fn rf_eof(p: *mut c_void) -> c_int {
    // SAFETY: as rf_read.
    let r = unsafe { &mut *(p as *mut ReplayFwd) };
    if r.i < r.log.len() {
        match r.log[r.i] {
            Entry::Eof(e) => {
                r.i += 1;
                return e as c_int;
            }
            _ => shim_fail("the C's callback calls differ from the port's"),
        }
    }
    let f = r.cb.eof.unwrap_or_else(|| shim_fail("the callbacks have no eof"));
    // SAFETY: the user's own eof.
    unsafe { f(r.u) }
}

/// The first 8 bytes the core saw, from its recorded reads (for the NotPng guard on the callbacks form).
fn first8(log: &[Entry]) -> Vec<u8> {
    let mut v = Vec::new();
    for e in log {
        if let Entry::Read { got, .. } = e {
            v.extend_from_slice(got);
            if v.len() >= 8 {
                break;
            }
        }
    }
    v.truncate(8);
    v
}

/// # Safety
/// c is a live context whose PNG state step has run.
/// The core's NotPng means "bad png sig"; the C's PNG step on the same bytes must have set exactly that reason, or
/// the two disagree on what NotPng is, and the shim fails closed (the reviewer, on the dev run's case 3102). The C's
/// reason is compared only, never output.
unsafe fn same_notpng(c: *const CCtx, func: &str) {
    // SAFETY: c live; the pointer is NULL or one of the C's static reason strings.
    let p = unsafe { vmc_ctx_png_reason(c) };
    // SAFETY: a non-NULL p is a NUL-terminated static string (stbi__err's argument or the shim's interned copy).
    let same = !p.is_null() && unsafe { std::ffi::CStr::from_ptr(p) }.to_bytes() == b"bad png sig";
    if !same {
        shim_fail(&format!("the core's NotPng and the C's PNG step disagree on the reason ({func})"));
    }
}

fn guard(first: &[u8], func: &str) {
    if first.len() == 8 && first == PNG_SIG {
        shim_fail(&format!("the port said NotPng on a PNG signature ({func})"));
    }
    event(&format!("notpng ({func})"));
}

// ------------------------------------------------------------------------------------------ loaders

fn finish8(r: Load<stbi_fresh_core::Buf<u8>>, o: &mut Outs) -> Option<*mut u8> {
    match r {
        Load::Ok(b) => {
            o.store();
            Some(to_c_heap(b.as_slice()))
        }
        Load::Failed(why) => {
            o.store();
            set_reason(why);
            Some(std::ptr::null_mut())
        }
        Load::NotPng => None,
    }
}

/// # Safety
/// The C contract of stbi_load_from_memory: buffer valid for len bytes; x, y, comp NULL or valid.
#[no_mangle]
pub unsafe extern "C" fn stbi_load_from_memory(b: *const u8, len: c_int, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u8 {
    // SAFETY: this function's contract.
    let input = unsafe { slice(b, len) };
    // SAFETY: this function's contract.
    let mut o = unsafe { Outs::new(x, y, comp) };
    let mut ctx = Context::from_memory(input);
    let [vx, vy, vc] = &mut o.v;
    let r = load(&mut ctx, vx, vy, vc, req, &options());
    if let Some(p) = finish8(r, &mut o) {
        return p;
    }
    guard(input.get(..8).unwrap_or(input), "stbi_load_from_memory");
    // SAFETY: the same arguments the caller gave, to the C's own loader.
    unsafe { vmc_c_stbi_load_from_memory(b, len, x, y, comp, req) }
}

/// # Safety
/// As stbi_load_from_memory.
#[no_mangle]
pub unsafe extern "C" fn stbi_load_16_from_memory(b: *const u8, len: c_int, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u16 {
    // SAFETY: this function's contract.
    let input = unsafe { slice(b, len) };
    // SAFETY: this function's contract.
    let mut o = unsafe { Outs::new(x, y, comp) };
    let mut ctx = Context::from_memory(input);
    let [vx, vy, vc] = &mut o.v;
    match load_16(&mut ctx, vx, vy, vc, req, &options()) {
        Load::Ok(buf) => {
            o.store();
            to_c_heap(buf.as_slice())
        }
        Load::Failed(why) => {
            o.store();
            set_reason(why);
            std::ptr::null_mut()
        }
        Load::NotPng => {
            guard(input.get(..8).unwrap_or(input), "stbi_load_16_from_memory");
            // SAFETY: the caller's arguments, to the C's own loader.
            unsafe { vmc_c_stbi_load_16_from_memory(b, len, x, y, comp, req) }
        }
    }
}

/// # Safety
/// The C contract of stbi_load_from_callbacks: cb valid; its functions callable with u; x, y, comp NULL or valid.
#[no_mangle]
pub unsafe extern "C" fn stbi_load_from_callbacks(cb: *const IoCallbacks, u: *mut c_void, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u8 {
    // SAFETY: cb is valid per this function's contract.
    let cbv = unsafe { *cb };
    let mut src = UserCb { cb: cbv, u, log: Vec::new() };
    // SAFETY: this function's contract.
    let mut o = unsafe { Outs::new(x, y, comp) };
    let r = {
        let mut ctx = Context::from_source(&mut src);
        let [vx, vy, vc] = &mut o.v;
        load(&mut ctx, vx, vy, vc, req, &options())
    };
    if let Some(p) = finish8(r, &mut o) {
        return p;
    }
    // the unit tests' finding (t6): a core that says NotPng before it has read 8 bytes leaves the guard nothing to
    // check, and the C then decodes the PNG itself, so the case would pass. The shim reads the rest of the first 8
    // bytes itself, as the C's own refills would (C_BUFLEN each, recorded, so the C's replay sees the same calls),
    // unless the stream is already known to have ended.
    let mut head = first8(&src.log);
    let ended = src.log.iter().any(|e| matches!(e, Entry::Read { got, .. } if got.iter().next().is_none()));
    if head.len() < 8 && !ended {
        loop {
            let mut b = [0u8; C_BUFLEN];
            let n = src.read(&mut b);
            head.extend_from_slice(&b[..n]);
            if n == 0 || head.len() >= 8 {
                break;
            }
        }
        head.truncate(8);
    }
    guard(&head, "stbi_load_from_callbacks");
    let mut rf = ReplayFwd { log: src.log, i: 0, cb: cbv, u };
    let rcb = IoCallbacks { read: Some(rf_read), skip: Some(rf_skip), eof: Some(rf_eof) };
    // SAFETY: rcb's functions take &mut rf, live across the call; x, y, comp as the caller gave.
    unsafe { vmc_c_stbi_load_from_callbacks(&rcb, &mut rf as *mut ReplayFwd as *mut c_void, x, y, comp, req) }
}

/// # Safety
/// The C contract of stbi_load_from_file: f an open FILE*; x, y, comp NULL or valid.
#[no_mangle]
pub unsafe extern "C" fn stbi_load_from_file(f: *mut File, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u8 {
    // SAFETY: f is open per this function's contract.
    let start = unsafe { ftell(f) };
    // SAFETY: this function's contract.
    let mut o = unsafe { Outs::new(x, y, comp) };
    let mut src = FileSrc(f);
    let (r, unconsumed) = {
        let mut ctx = Context::from_source(&mut src);
        let [vx, vy, vc] = &mut o.v;
        let r = load(&mut ctx, vx, vy, vc, req, &options());
        (r, ctx.buffered_unconsumed())
    };
    match r {
        Load::Ok(b) => {
            o.store();
            // the C on success: seek back the unread part of its buffer (:1383-1385)
            // SAFETY: f is open.
            unsafe { fseek(f, -(unconsumed as c_long), SEEK_CUR) };
            to_c_heap(b.as_slice())
        }
        Load::Failed(why) => {
            o.store();
            set_reason(why);
            std::ptr::null_mut()
        }
        Load::NotPng => {
            let mut head = [0u8; 8];
            // SAFETY: f is open; read the first 8 bytes from the start position for the guard, then go back.
            let n = unsafe {
                fseek(f, start, SEEK_SET);
                let n = fread(head.as_mut_ptr() as *mut c_void, 1, 8, f);
                fseek(f, start, SEEK_SET);
                n
            };
            guard(&head[..n], "stbi_load_from_file");
            // SAFETY: f back at the caller's start position; the C's own loader from there.
            unsafe { vmc_c_stbi_load_from_file(f, x, y, comp, req) }
        }
    }
}

/// # Safety
/// The C contract of stbi_load: filename a NUL-terminated path; x, y, comp NULL or valid.
#[no_mangle]
pub unsafe extern "C" fn stbi_load(filename: *const c_char, x: *mut c_int, y: *mut c_int, comp: *mut c_int, req: c_int) -> *mut u8 {
    // SAFETY: filename is a C string per this function's contract; the mode is a literal.
    let f = unsafe { fopen(filename, c"rb".as_ptr()) };
    if f.is_null() {
        set_reason(Some(Reason::Static("can't fopen")));
        return std::ptr::null_mut();
    }
    // SAFETY: f is open; the rest is the caller's.
    let r = unsafe { stbi_load_from_file(f, x, y, comp, req) };
    // SAFETY: f is open and ours.
    unsafe { fclose(f) };
    r
}

// ------------------------------------------------------------------------------------------ the info / is_16 chain

enum Form<'a> {
    Mem(&'a [u8]),
    Stream,
}

/// b3 r2: one C context, the C's steps in the C's order, the core's PNG answer in place of the C's.
/// # Safety
/// c is a live context from vmc_ctx_*; x, y, comp NULL or valid.
unsafe fn info_chain(c: *mut CCtx, form: Form, x: *mut c_int, y: *mut c_int, comp: *mut c_int, func: &str) -> c_int {
    // step 1, JPEG (:7634-7636): the C's answer if it succeeds
    // SAFETY: c live; x, y, comp per the contract.
    if unsafe { vmc_step_jpeg_info(c, x, y, comp) } != 0 {
        return 1;
    }
    if let Form::Stream = form {
        // SAFETY: c live.
        if unsafe { vmc_ctx_reads(c) } > 1 {
            shim_fail(&format!("the C's JPEG probe refilled the buffer before PNG (not reproducible by the hybrid) ({func})"));
        }
    }
    // step 2, the C's PNG step for the context's state only
    // SAFETY: c live.
    unsafe { vmc_step_png_info_state(c) };
    // step 3, the core's PNG answer
    // SAFETY: the contract.
    let mut o = unsafe { Outs::new(x, y, comp) };
    let r = {
        let [vx, vy, vc] = &mut o.v;
        match form {
            Form::Mem(b) => info(&mut Context::from_memory(b), vx, vy, vc),
            Form::Stream => {
                let mut rp = Replay::new(c);
                info(&mut Context::from_source(&mut rp), vx, vy, vc)
            }
        }
    };
    // SAFETY: c live; the C's PNG result goes to this event line and nowhere else.
    let c_png = unsafe { vmc_ctx_c_png(c) };
    let port = match &r { Load::Ok(()) => "ok", Load::Failed(_) => "failed", Load::NotPng => "notpng" };
    event(&format!("c_png{c_png}_port_{port} ({func})"));
    match r {
        Load::Ok(()) => {
            o.store();
            1
        }
        Load::Failed(why) => {
            set_reason(why);
            // step 4, the C's rest (:7642-7671)
            // SAFETY: c live; x, y, comp per the contract.
            unsafe { vmc_step_info_rest(c, x, y, comp) }
        }
        Load::NotPng => {
            event(&format!("notpng ({func})"));
            // SAFETY: c live.
            unsafe { same_notpng(c, func) };
            // SAFETY: as above.
            unsafe { vmc_step_info_rest(c, x, y, comp) }
        }
    }
}

/// # Safety
/// c is a live context from vmc_ctx_*.
unsafe fn is16_chain(c: *mut CCtx, form: Form, func: &str) -> c_int {
    // SAFETY: c live.
    unsafe { vmc_step_png_is16_state(c) };
    let r = match form {
        Form::Mem(b) => is_16_bit(&mut Context::from_memory(b)),
        Form::Stream => {
            let mut rp = Replay::new(c);
            is_16_bit(&mut Context::from_source(&mut rp))
        }
    };
    // SAFETY: c live; a counter only.
    let c_png = unsafe { vmc_ctx_c_png(c) };
    let port = match &r { Load::Ok(true) => "16", Load::Ok(false) => "not16", Load::Failed(_) => "failed", Load::NotPng => "notpng" };
    event(&format!("c_png{c_png}_port_{port} ({func})"));
    match r {
        Load::Ok(true) => 1,
        Load::Ok(false) => {
            // SAFETY: c live; the C's rest (:7680-7687)
            unsafe { vmc_step_is16_rest(c) }
        }
        Load::Failed(why) => {
            set_reason(why);
            // SAFETY: as above.
            unsafe { vmc_step_is16_rest(c) }
        }
        Load::NotPng => {
            event(&format!("notpng ({func})"));
            // SAFETY: c live.
            unsafe { same_notpng(c, func) };
            // The shim's mapping of the core's typed NotPng, whose contract is "bad png sig", to the reason slot (the
            // dev run's case 3102: the C's png_is16 leaves that reason, and PSD and PNM set none). Not the C's reason:
            // same_notpng has just checked that the C's PNG step agrees, and failed closed if not.
            set_reason(Some(Reason::Static("bad png sig")));
            // SAFETY: as above.
            unsafe { vmc_step_is16_rest(c) }
        }
    }
}

/// # Safety
/// The C contract of stbi_info_from_memory.
#[no_mangle]
pub unsafe extern "C" fn stbi_info_from_memory(b: *const u8, len: c_int, x: *mut c_int, y: *mut c_int, comp: *mut c_int) -> c_int {
    // SAFETY: the contract.
    let input = unsafe { slice(b, len) };
    // SAFETY: b valid for len bytes.
    let c = unsafe { vmc_ctx_mem(b, len) };
    // SAFETY: c fresh and live; freed below.
    let r = unsafe { info_chain(c, Form::Mem(input), x, y, comp, "stbi_info_from_memory") };
    // SAFETY: c ours.
    unsafe { vmc_ctx_free(c) };
    r
}

/// # Safety
/// The C contract of stbi_info_from_callbacks.
#[no_mangle]
pub unsafe extern "C" fn stbi_info_from_callbacks(cb: *const IoCallbacks, u: *mut c_void, x: *mut c_int, y: *mut c_int, comp: *mut c_int) -> c_int {
    // SAFETY: cb and u per the contract; the C context records every call.
    let c = unsafe { vmc_ctx_cb(cb, u) };
    // SAFETY: c fresh and live; freed below.
    let r = unsafe { info_chain(c, Form::Stream, x, y, comp, "stbi_info_from_callbacks") };
    // SAFETY: c ours.
    unsafe { vmc_ctx_free(c) };
    r
}

/// # Safety
/// The C contract of stbi_info_from_file.
#[no_mangle]
pub unsafe extern "C" fn stbi_info_from_file(f: *mut File, x: *mut c_int, y: *mut c_int, comp: *mut c_int) -> c_int {
    // the C (:7701-7710): remember the position, probe, seek back
    // SAFETY: f open per the contract.
    let pos = unsafe { ftell(f) };
    // SAFETY: f open.
    let c = unsafe { vmc_ctx_file(f) };
    // SAFETY: c fresh and live; freed below.
    let r = unsafe { info_chain(c, Form::Stream, x, y, comp, "stbi_info_from_file") };
    // SAFETY: c ours; f open.
    unsafe {
        vmc_ctx_free(c);
        fseek(f, pos, SEEK_SET);
    }
    r
}

/// # Safety
/// The C contract of stbi_is_16_bit_from_memory.
#[no_mangle]
pub unsafe extern "C" fn stbi_is_16_bit_from_memory(b: *const u8, len: c_int) -> c_int {
    // SAFETY: the contract.
    let input = unsafe { slice(b, len) };
    // SAFETY: b valid for len bytes.
    let c = unsafe { vmc_ctx_mem(b, len) };
    // SAFETY: c fresh and live; freed below.
    let r = unsafe { is16_chain(c, Form::Mem(input), "stbi_is_16_bit_from_memory") };
    // SAFETY: c ours.
    unsafe { vmc_ctx_free(c) };
    r
}

// ------------------------------------------------------------------------------------------ zlib

fn zlib_malloc(input: &[u8], initial: i32, header: bool, outlen: *mut c_int) -> *mut c_char {
    match zlib_decode_guesssize(input, initial, header) {
        Ok(b) => {
            let s = b.as_slice();
            if !outlen.is_null() {
                // SAFETY: outlen non-NULL and valid per the exported caller's contract.
                unsafe { *outlen = s.len() as c_int };
            }
            to_c_heap(s) as *mut c_char
        }
        Err(why) => {
            set_reason(why);
            std::ptr::null_mut()
        }
    }
}

/// # Safety
/// The C contract: buffer valid for len bytes; outlen NULL or valid.
#[no_mangle]
pub unsafe extern "C" fn stbi_zlib_decode_malloc_guesssize(b: *const c_char, len: c_int, initial: c_int, outlen: *mut c_int) -> *mut c_char {
    // SAFETY: the contract.
    zlib_malloc(unsafe { slice(b as *const u8, len) }, initial, true, outlen)
}

/// # Safety
/// As stbi_zlib_decode_malloc_guesssize.
#[no_mangle]
pub unsafe extern "C" fn stbi_zlib_decode_malloc_guesssize_headerflag(b: *const c_char, len: c_int, initial: c_int, outlen: *mut c_int, parse_header: c_int) -> *mut c_char {
    // SAFETY: the contract.
    zlib_malloc(unsafe { slice(b as *const u8, len) }, initial, parse_header != 0, outlen)
}

/// # Safety
/// As stbi_zlib_decode_malloc_guesssize.
#[no_mangle]
pub unsafe extern "C" fn stbi_zlib_decode_malloc(b: *const c_char, len: c_int, outlen: *mut c_int) -> *mut c_char {
    // :4536-4539: guesssize with 16384
    // SAFETY: the contract.
    zlib_malloc(unsafe { slice(b as *const u8, len) }, 16384, true, outlen)
}

/// # Safety
/// As stbi_zlib_decode_malloc_guesssize.
#[no_mangle]
pub unsafe extern "C" fn stbi_zlib_decode_noheader_malloc(b: *const c_char, len: c_int, outlen: *mut c_int) -> *mut c_char {
    // :4569-4583: 16384, no header
    // SAFETY: the contract.
    zlib_malloc(unsafe { slice(b as *const u8, len) }, 16384, false, outlen)
}

fn zlib_into(out: *mut c_char, olen: c_int, input: &[u8], header: bool) -> c_int {
    let o: &mut [u8] = if out.is_null() || olen <= 0 {
        &mut []
    } else {
        // SAFETY: out valid for olen bytes per the exported caller's contract.
        unsafe { std::slice::from_raw_parts_mut(out as *mut u8, olen as usize) }
    };
    match zlib_decode_into(o, input, header) {
        Ok(n) => n as c_int,
        Err(why) => {
            set_reason(why);
            -1
        }
    }
}

/// # Safety
/// The C contract: obuffer valid for olen bytes, ibuffer for ilen bytes.
#[no_mangle]
pub unsafe extern "C" fn stbi_zlib_decode_buffer(ob: *mut c_char, olen: c_int, ib: *const c_char, ilen: c_int) -> c_int {
    // SAFETY: the contract.
    zlib_into(ob, olen, unsafe { slice(ib as *const u8, ilen) }, true)
}

/// # Safety
/// As stbi_zlib_decode_buffer.
#[no_mangle]
pub unsafe extern "C" fn stbi_zlib_decode_noheader_buffer(ob: *mut c_char, olen: c_int, ib: *const c_char, ilen: c_int) -> c_int {
    // SAFETY: the contract.
    zlib_into(ob, olen, unsafe { slice(ib as *const u8, ilen) }, false)
}
