//! BV1's glue for cJSON bundle mode (amendment 1 (1); spec/cjson_core_api_meaning.md). BV1's own code, not the
//! seller's: the `extern "C"` cJSON functions over the copied core's pinned API, the two traits over `struct cJSON`
//! (field offsets from the probe of the buyer's header, in layout.rs, written by the engine), and every allocation
//! through the buyer's C `cJSON_malloc` / `cJSON_free`. The glue decides no value: everything comes from the core,
//! except the C's own NULL answers, `value + position`, bool to int, and the allocation (the spec's last section).
#![allow(non_snake_case, clippy::missing_safety_doc)]

use cjson_core as core;
use std::os::raw::{c_char, c_int, c_void};

mod layout;
use layout::*;

extern "C" {
    fn cJSON_malloc(size: usize) -> *mut c_void;
    fn cJSON_free(object: *mut c_void);
    fn cJSON_Delete(item: *mut c_void);
    fn abort() -> !;
    fn strlen(s: *const c_char) -> usize;
}

unsafe fn rd<T: Copy>(n: *const u8, off: usize) -> T {
    n.add(off).cast::<T>().read_unaligned()
}
unsafe fn wr<T>(n: *mut u8, off: usize, v: T) {
    n.add(off).cast::<T>().write_unaligned(v)
}

// ---- the probe (amendment 1 (3)): a NotTranslated is recorded, not fatal, between vmc_glue_probe_begin and _mask ----
static mut PROBE: bool = false;
static mut NT_MASK: u32 = 0;
/// The core functions that answered (returned Ok) during the probe case, at bits 16 + their bit, so BV1 knows which core
/// functions the probe has reached (a call the glue answers itself, on a NULL argument, never reaches the core; found
/// by BV1's practice dry run 2, T-B16): the probe goes on until every one is reached (amendment 1 (3)).
static mut OK_MASK: u32 = 0;
/// Bits of the probe mask: one per pinned core function.
pub const B_PARSE_LO: u32 = 0;
pub const B_PARSE_L: u32 = 1;
pub const B_PARSE_O: u32 = 2;
pub const B_PARSE: u32 = 3;
pub const B_SIZE: u32 = 4;
pub const B_ITEM: u32 = 5;
pub const B_OBJ: u32 = 6;
pub const B_OBJ_CS: u32 = 7;
pub const B_HAS: u32 = 8;
pub const B_STRVAL: u32 = 9;
pub const B_NUMVAL: u32 = 10;
pub const B_TYPES: u32 = 11;
pub const B_VERSION: u32 = 12;

#[no_mangle]
pub unsafe extern "C" fn vmc_glue_probe_begin() {
    PROBE = true;
    NT_MASK = 0;
    OK_MASK = 0;
}
#[no_mangle]
pub unsafe extern "C" fn vmc_glue_probe_mask() -> u32 {
    NT_MASK | (OK_MASK << 16)
}
/// A core function returned Ok: recorded on the probe.
unsafe fn seen<T>(r: Result<T, core::NotTranslated>, bit: u32) -> Result<T, core::NotTranslated> {
    if bit != B_TYPES {
        observe::set_break();      // BV1-I1: any other core call ends a run of Is* calls
    }
    if PROBE && r.is_ok() {
        OK_MASK |= 1 << bit;
    }
    r
}
/// A core function answered NotTranslated: recorded on the probe; during the cases the worker aborts (DIFFERENT).
unsafe fn not_translated(bit: u32) {
    if PROBE {
        NT_MASK |= 1 << bit;
    } else {
        abort();
    }
}
// ---- BV1-I1 I1.O: observed coverage. Only in the coverage build (RUSTFLAGS --cfg vmc_cov), and only when the
// coverage run sets VMC_OBSERVE=1: a partial call (the observation table, tools/bundle/bv1_lists/cjson_observation.tsv:
// one whose C API drops an output of its core call) has the profile counters saved before its core call and restored
// after it, so it adds no region count. Every counter section the build writes is saved: __llvm_prf_cnts and
// __llvm_prf_bits (empty unless MC/DC or bitmap coverage is on); BV1 checks the worker's ELF sections for any other.
// The Is* set rule: each Is* call is partial (it passes on one bit of type_tests' mask), except the call that completes
// a run of consecutive Is* calls on one item, unchanged (its node bytes the same), that has asked for all ten bits; that
// call's counts are kept. type_tests reads only the item, so that call reaches the regions every call of the run did.
#[cfg(vmc_cov)]
mod observe {
    extern "C" {
        fn __llvm_profile_begin_counters() -> *mut u8;
        fn __llvm_profile_end_counters() -> *mut u8;
        fn __llvm_profile_begin_bitmap() -> *mut u8;
        fn __llvm_profile_end_bitmap() -> *mut u8;
    }
    static mut ON: i8 = -1;
    static mut CNTS: Vec<u8> = Vec::new();
    static mut BITS: Vec<u8> = Vec::new();
    /// The Is* run: (item, its node bytes, the bits asked so far).
    static mut SET: Option<(usize, [u8; super::SIZE], u16)> = None;
    unsafe fn on() -> bool {
        if ON < 0 {
            ON = (std::env::var_os("VMC_OBSERVE").as_deref() == Some(std::ffi::OsStr::new("1"))) as i8;
        }
        ON == 1
    }
    unsafe fn span(b: *mut u8, e: *mut u8) -> (*mut u8, usize) {
        if b.is_null() || e.is_null() || (e as usize) < (b as usize) { (b, 0) } else { (b, e as usize - b as usize) }
    }
    unsafe fn copy(save: bool) {
        for (sec, buf) in [(span(__llvm_profile_begin_counters(), __llvm_profile_end_counters()), std::ptr::addr_of_mut!(CNTS)),
                           (span(__llvm_profile_begin_bitmap(), __llvm_profile_end_bitmap()), std::ptr::addr_of_mut!(BITS))] {
            let ((p, n), buf) = (sec, &mut *buf);
            if save {
                buf.clear();
                buf.extend_from_slice(std::slice::from_raw_parts(p, n));
            } else {
                std::ptr::copy_nonoverlapping(buf.as_ptr(), p, n);
            }
        }
    }
    /// Before a partial core call: true when the counters were saved (then `restore` follows the call).
    pub unsafe fn save() -> bool {
        if !on() {
            return false;
        }
        copy(true);
        true
    }
    pub unsafe fn restore(saved: bool) {
        if saved {
            copy(false);
        }
    }
    pub unsafe fn set_break() {
        SET = None;
    }
    /// After an Is* core call that `save` preceded: keep its counts only when it completes the set.
    pub unsafe fn is_done(saved: bool, item: *const u8, bit: u32) {
        if !saved {
            return;
        }
        let mut fp = [0u8; super::SIZE];
        std::ptr::copy_nonoverlapping(item, fp.as_mut_ptr(), super::SIZE);
        let prev = match SET {
            Some((i, f, b)) if i == item as usize && f == fp => b,
            _ => 0,
        };
        let bits = prev | (1 << bit);
        if bits == 0x3ff {
            SET = None;      // complete: this call's counts stay
        } else {
            SET = Some((item as usize, fp, bits));
            copy(false);
        }
    }
}
#[cfg(not(vmc_cov))]
mod observe {
    pub unsafe fn save() -> bool { false }
    pub unsafe fn restore(_: bool) {}
    pub unsafe fn set_break() {}
    pub unsafe fn is_done(_: bool, _: *const u8, _: u32) {}
}

/// The core broke its own contract (a position past the input, an output that does not fit): the worker aborts.
unsafe fn contract() -> ! {
    abort()
}

// ---- NodeRead over the caller's nodes ----
struct Rd;
fn opt(p: *const u8) -> Option<*const u8> {
    if p.is_null() { None } else { Some(p) }
}
unsafe fn cbytes<'a>(p: *const c_char) -> Option<&'a [u8]> {
    if p.is_null() { None } else { Some(std::slice::from_raw_parts(p.cast::<u8>(), strlen(p))) }
}
impl core::NodeRead for Rd {
    type Id = *const u8;
    fn child(&self, n: Self::Id) -> Option<Self::Id> {
        opt(unsafe { rd::<*const u8>(n, OFF_CHILD) })
    }
    fn next(&self, n: Self::Id) -> Option<Self::Id> {
        opt(unsafe { rd::<*const u8>(n, OFF_NEXT) })
    }
    fn prev(&self, n: Self::Id) -> Option<Self::Id> {
        opt(unsafe { rd::<*const u8>(n, OFF_PREV) })
    }
    fn item_type(&self, n: Self::Id) -> i32 {
        unsafe { rd::<c_int>(n, OFF_TYPE) }
    }
    fn valuestring(&self, n: Self::Id) -> Option<&[u8]> {
        unsafe { cbytes(rd::<*const c_char>(n, OFF_VALUESTRING)) }
    }
    fn valueint(&self, n: Self::Id) -> i32 {
        unsafe { rd::<c_int>(n, OFF_VALUEINT) }
    }
    fn valuedouble(&self, n: Self::Id) -> f64 {
        unsafe { rd::<f64>(n, OFF_VALUEDOUBLE) }
    }
    fn string(&self, n: Self::Id) -> Option<&[u8]> {
        unsafe { cbytes(rd::<*const c_char>(n, OFF_STRING)) }
    }
}

// ---- NodeBuild: nodes and strings allocated by the buyer's C ----
struct Bd;
struct Node(*mut u8);
impl Drop for Node {
    fn drop(&mut self) {
        unsafe { cJSON_Delete(self.0.cast()) }
    }
}
struct Str(*mut c_char);
impl Drop for Str {
    fn drop(&mut self) {
        unsafe { cJSON_free(self.0.cast()) }
    }
}
struct StrBuf {
    p: *mut u8,
    cap: usize,
    len: usize,
}
impl Drop for StrBuf {
    fn drop(&mut self) {
        unsafe { cJSON_free(self.p.cast()) }
    }
}
impl core::NodeBuild for Bd {
    type Node = Node;
    type Str = Str;
    type StrBuf = StrBuf;
    fn new_node(&mut self) -> Option<Node> {
        unsafe {
            let p = cJSON_malloc(SIZE).cast::<u8>();
            if p.is_null() {
                return None;
            }
            std::ptr::write_bytes(p, 0, SIZE);
            Some(Node(p))
        }
    }
    fn set_item_type(&mut self, n: &mut Node, v: i32) {
        unsafe { wr::<c_int>(n.0, OFF_TYPE, v) }
    }
    fn set_valuestring(&mut self, n: &mut Node, s: Str) {
        unsafe {
            let old = rd::<*mut c_void>(n.0, OFF_VALUESTRING);
            if !old.is_null() {
                cJSON_free(old);
            }
            wr::<*mut c_char>(n.0, OFF_VALUESTRING, s.0);
            std::mem::forget(s);
        }
    }
    fn set_valueint(&mut self, n: &mut Node, v: i32) {
        unsafe { wr::<c_int>(n.0, OFF_VALUEINT, v) }
    }
    fn set_valuedouble(&mut self, n: &mut Node, v: f64) {
        unsafe { wr::<f64>(n.0, OFF_VALUEDOUBLE, v) }
    }
    fn set_string(&mut self, n: &mut Node, s: Str) {
        unsafe {
            let old = rd::<*mut c_void>(n.0, OFF_STRING);
            if !old.is_null() {
                cJSON_free(old);
            }
            wr::<*mut c_char>(n.0, OFF_STRING, s.0);
            std::mem::forget(s);
        }
    }
    fn push_child(&mut self, parent: &mut Node, child: Node) {
        let c = child.0;
        std::mem::forget(child);
        unsafe {
            let first = rd::<*mut u8>(parent.0, OFF_CHILD);
            if first.is_null() {
                wr::<*mut u8>(parent.0, OFF_CHILD, c);
                wr::<*mut u8>(c, OFF_PREV, c);
            } else {
                let last = rd::<*mut u8>(first, OFF_PREV);
                wr::<*mut u8>(last, OFF_NEXT, c);
                wr::<*mut u8>(c, OFF_PREV, last);
                wr::<*mut u8>(first, OFF_PREV, c);
            }
        }
    }
    fn str_begin(&mut self, cap: usize) -> Option<StrBuf> {
        let total = cap.checked_add(1)?;
        let p = unsafe { cJSON_malloc(total) }.cast::<u8>();
        if p.is_null() { None } else { Some(StrBuf { p, cap, len: 0 }) }
    }
    fn str_push(&mut self, s: &mut StrBuf, byte: u8) -> bool {
        if s.len >= s.cap {
            return false;
        }
        unsafe { *s.p.add(s.len) = byte }
        s.len += 1;
        true
    }
    fn str_finish(&mut self, s: StrBuf) -> Str {
        unsafe { *s.p.add(s.len) = 0 }
        let p = s.p.cast::<c_char>();
        std::mem::forget(s);
        Str(p)
    }
}

// ---- the parse group: the four parse functions and GetErrorPtr share this error pointer ----
static mut ERR: *const c_char = std::ptr::null();

unsafe fn parse_common(value: *const c_char, len: usize, end: *mut *const c_char, req: bool, which: u32) -> *mut c_void {
    let slice = std::slice::from_raw_parts(value.cast::<u8>(), len);
    let mut b = Bd;
    // BV1-I1: partial when the end is dropped (Parse, ParseWithLength, a NULL slot)
    let saved = if end.is_null() || which == B_PARSE || which == B_PARSE_L { observe::save() } else { false };
    let r = match which {
        B_PARSE_LO => core::parse_with_length_opts(&mut b, slice, req),
        B_PARSE_L => core::parse_with_length(&mut b, slice),
        B_PARSE_O => core::parse_with_opts(&mut b, slice, req),
        _ => core::parse(&mut b, slice),
    };
    observe::restore(saved);
    match seen(r, which) {
        Err(core::NotTranslated) => {
            not_translated(which);
            std::ptr::null_mut()
        }
        Ok(Ok(core::Parsed { item, end: e })) => {
            if e > len {
                contract();
            }
            if !end.is_null() {
                *end = value.add(e);
            }
            let p = item.0;
            std::mem::forget(item);
            p.cast()
        }
        Ok(Err(core::ParseError { position })) => {
            if position > len {
                contract();
            }
            ERR = value.add(position);
            if !end.is_null() {
                *end = ERR;
            }
            std::ptr::null_mut()
        }
    }
}

#[no_mangle]
pub unsafe extern "C" fn cJSON_ParseWithLengthOpts(value: *const c_char, len: usize, end: *mut *const c_char, req: c_int) -> *mut c_void {
    ERR = std::ptr::null();
    if value.is_null() {
        return std::ptr::null_mut();
    }
    parse_common(value, len, end, req != 0, B_PARSE_LO)
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_ParseWithLength(value: *const c_char, len: usize) -> *mut c_void {
    ERR = std::ptr::null();
    if value.is_null() {
        return std::ptr::null_mut();
    }
    parse_common(value, len, std::ptr::null_mut(), false, B_PARSE_L)
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_ParseWithOpts(value: *const c_char, end: *mut *const c_char, req: c_int) -> *mut c_void {
    if value.is_null() {
        return std::ptr::null_mut();      // before the reset (rule 1.1)
    }
    ERR = std::ptr::null();
    parse_common(value, strlen(value) + 1, end, req != 0, B_PARSE_O)
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_Parse(value: *const c_char) -> *mut c_void {
    if value.is_null() {
        return std::ptr::null_mut();
    }
    ERR = std::ptr::null();
    parse_common(value, strlen(value) + 1, std::ptr::null_mut(), false, B_PARSE)
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_GetErrorPtr() -> *const c_char {
    ERR
}

// ---- the read accessors ----
#[no_mangle]
pub unsafe extern "C" fn cJSON_GetArraySize(a: *const u8) -> c_int {
    if a.is_null() {
        return 0;
    }
    match seen(core::get_array_size(&Rd, a), B_SIZE) {
        Ok(v) => v,
        Err(_) => {
            not_translated(B_SIZE);
            0
        }
    }
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_GetArrayItem(a: *const u8, i: c_int) -> *const u8 {
    if a.is_null() {
        return std::ptr::null();
    }
    match seen(core::get_array_item(&Rd, a, i), B_ITEM) {
        Ok(o) => o.unwrap_or(std::ptr::null()),
        Err(_) => {
            not_translated(B_ITEM);
            std::ptr::null()
        }
    }
}
unsafe fn obj(o: *const u8, s: *const c_char, cs: bool) -> *const u8 {
    if o.is_null() || s.is_null() {
        return std::ptr::null();
    }
    let k = std::slice::from_raw_parts(s.cast::<u8>(), strlen(s));
    let r = if cs { core::get_object_item_case_sensitive(&Rd, o, k) } else { core::get_object_item(&Rd, o, k) };
    match seen(r, if cs { B_OBJ_CS } else { B_OBJ }) {
        Ok(x) => x.unwrap_or(std::ptr::null()),
        Err(_) => {
            not_translated(if cs { B_OBJ_CS } else { B_OBJ });
            std::ptr::null()
        }
    }
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_GetObjectItem(o: *const u8, s: *const c_char) -> *const u8 {
    obj(o, s, false)
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_GetObjectItemCaseSensitive(o: *const u8, s: *const c_char) -> *const u8 {
    obj(o, s, true)
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_HasObjectItem(o: *const u8, s: *const c_char) -> c_int {
    if o.is_null() || s.is_null() {
        return 0;
    }
    let k = std::slice::from_raw_parts(s.cast::<u8>(), strlen(s));
    match seen(core::has_object_item(&Rd, o, k), B_HAS) {
        Ok(b) => b as c_int,
        Err(_) => {
            not_translated(B_HAS);
            0
        }
    }
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_GetStringValue(item: *const u8) -> *const c_char {
    if item.is_null() {
        return std::ptr::null();
    }
    match seen(core::get_string_value(&Rd, item), B_STRVAL) {
        Ok(true) => rd::<*const c_char>(item, OFF_VALUESTRING),
        Ok(false) => std::ptr::null(),
        Err(_) => {
            not_translated(B_STRVAL);
            std::ptr::null()
        }
    }
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_GetNumberValue(item: *const u8) -> f64 {
    if item.is_null() {
        return f64::NAN;      // the C's (double) NAN: 0x7ff8000000000000 on this platform
    }
    match seen(core::get_number_value(&Rd, item), B_NUMVAL) {
        Ok(v) => v,
        Err(_) => {
            not_translated(B_NUMVAL);
            f64::NAN
        }
    }
}
unsafe fn is(item: *const u8, bit: u32) -> c_int {
    if item.is_null() {
        return 0;
    }
    let saved = observe::save();
    let r = core::type_tests(&Rd, item);
    observe::is_done(saved, item, bit);
    match seen(r, B_TYPES) {
        Ok(m) => ((m >> bit) & 1) as c_int,
        Err(_) => {
            not_translated(B_TYPES);
            0
        }
    }
}
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsInvalid(i: *const u8) -> c_int { is(i, 0) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsFalse(i: *const u8) -> c_int { is(i, 1) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsTrue(i: *const u8) -> c_int { is(i, 2) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsBool(i: *const u8) -> c_int { is(i, 3) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsNull(i: *const u8) -> c_int { is(i, 4) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsNumber(i: *const u8) -> c_int { is(i, 5) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsString(i: *const u8) -> c_int { is(i, 6) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsArray(i: *const u8) -> c_int { is(i, 7) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsObject(i: *const u8) -> c_int { is(i, 8) }
#[no_mangle]
pub unsafe extern "C" fn cJSON_IsRaw(i: *const u8) -> c_int { is(i, 9) }

static mut VERSION: [u8; 64] = [0; 64];
#[no_mangle]
pub unsafe extern "C" fn cJSON_Version() -> *const c_char {
    match seen(core::version(), B_VERSION) {
        Ok(v) => {
            if v.len() >= 64 {
                contract();
            }
            let buf = &mut *std::ptr::addr_of_mut!(VERSION);
            buf[..v.len()].copy_from_slice(&v);
            buf[v.len()] = 0;
            buf.as_ptr().cast()
        }
        Err(_) => {
            not_translated(B_VERSION);
            std::ptr::null()
        }
    }
}
