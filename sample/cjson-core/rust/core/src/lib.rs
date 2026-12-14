#![forbid(unsafe_code)]
//! cJSON json family: the safe Rust translation of `cJSON.c` v1.7.19 (default configuration), parse + DOM read
//! (BENCHMARK.md, Z1). The traits, types and signatures below are GIVEN: keep them exactly (checked); replace the
//! function bodies, and add private helpers as you need.
//!
//! The translation works on `struct cJSON` nodes IN PLACE, through the two traits: it never owns a tree of its own.
//! - Parsing builds nodes with [`NodeBuild`]: `new_node` is `cJSON_New_Item` (None when the allocator fails: fail as
//!   the C does when `cJSON_New_Item` returns NULL); `push_child` links a finished child as the C's list code does;
//!   a string is written with `str_begin(cap)` / `str_push` / `str_finish` into one allocation of `cap + 1` bytes
//!   (allocate what the C allocates). Tokens are owned: dropping a `Node` frees its subtree (`cJSON_Delete`).
//! - The read accessors walk the caller's nodes with [`NodeRead`], as the C walks `child` / `next`.
//!
//! `cJSON_Delete`, `cJSON_malloc`, `cJSON_free` and `cJSON_InitHooks` are not part of the translation.

/// The answer of a function that is not translated yet.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct NotTranslated;

/// The failure text the subjects report for [`NotTranslated`].
pub const NOT_TRANSLATED: &str = "not translated";

/// `cJSON_Invalid`
pub const INVALID: i32 = 0;
/// `cJSON_False`
pub const FALSE: i32 = 1 << 0;
/// `cJSON_True`
pub const TRUE: i32 = 1 << 1;
/// `cJSON_NULL`
pub const NULL: i32 = 1 << 2;
/// `cJSON_Number`
pub const NUMBER: i32 = 1 << 3;
/// `cJSON_String`
pub const STRING: i32 = 1 << 4;
/// `cJSON_Array`
pub const ARRAY: i32 = 1 << 5;
/// `cJSON_Object`
pub const OBJECT: i32 = 1 << 6;
/// `cJSON_Raw`
pub const RAW: i32 = 1 << 7;
/// `cJSON_IsReference`
pub const IS_REFERENCE: i32 = 256;
/// `cJSON_StringIsConst`
pub const STRING_IS_CONST: i32 = 512;
/// `CJSON_NESTING_LIMIT`
pub const NESTING_LIMIT: usize = 1000;

/// Read access to `cJSON` nodes in place (generated from [[struct]], amendment Z1; given: keep it exactly).
/// An `Id` names a live node of the tree the caller passed.
pub trait NodeRead {
    type Id: Copy + PartialEq;
    /// `child`
    fn child(&self, n: Self::Id) -> Option<Self::Id>;
    /// `next`
    fn next(&self, n: Self::Id) -> Option<Self::Id>;
    /// `prev`
    fn prev(&self, n: Self::Id) -> Option<Self::Id>;
    /// `type`
    fn item_type(&self, n: Self::Id) -> i32;
    /// `valuestring`: the bytes before the terminating NUL, or None for NULL
    fn valuestring(&self, n: Self::Id) -> Option<&[u8]>;
    /// `valueint`
    fn valueint(&self, n: Self::Id) -> i32;
    /// `valuedouble`
    fn valuedouble(&self, n: Self::Id) -> f64;
    /// `string`: the bytes before the terminating NUL, or None for NULL
    fn string(&self, n: Self::Id) -> Option<&[u8]>;
}

/// Building `cJSON` nodes in place (generated from [[struct]], amendment Z1; given: keep it exactly). A `Node`
/// is an owned node (with the children pushed to it), a `Str` an owned C string, a `StrBuf` a C string being
/// written. They are not `Copy`: each is attached once, and dropping one frees it.
pub trait NodeBuild {
    type Node;
    type Str;
    type StrBuf;
    /// A new node, every field zero / NULL (None: the allocator failed).
    fn new_node(&mut self) -> Option<Self::Node>;
    /// `type = v`
    fn set_item_type(&mut self, n: &mut Self::Node, v: i32);
    /// `valuestring = s` (a string already there is freed)
    fn set_valuestring(&mut self, n: &mut Self::Node, s: Self::Str);
    /// `valueint = v`
    fn set_valueint(&mut self, n: &mut Self::Node, v: i32);
    /// `valuedouble = v`
    fn set_valuedouble(&mut self, n: &mut Self::Node, v: f64);
    /// `string = s` (a string already there is freed)
    fn set_string(&mut self, n: &mut Self::Node, s: Self::Str);
    /// Appends `child` as the last child of `parent` (the links are set as the C library sets them).
    fn push_child(&mut self, parent: &mut Self::Node, child: Self::Node);
    /// Starts a C string of at most `cap` bytes plus its NUL (None: the allocator failed).
    fn str_begin(&mut self, cap: usize) -> Option<Self::StrBuf>;
    /// Appends one byte; false (and nothing written) when `cap` bytes are already there.
    fn str_push(&mut self, s: &mut Self::StrBuf, byte: u8) -> bool;
    /// Terminates the string.
    fn str_finish(&mut self, s: Self::StrBuf) -> Self::Str;
}

/// A successful parse.
pub struct Parsed<N> {
    /// the root item
    pub item: N,
    /// `*return_parse_end - value`
    pub end: usize,
}

/// A failed parse: the C returns `NULL` and records the position in `global_error` (`cJSON_GetErrorPtr`) and in
/// `*return_parse_end`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ParseError {
    /// `global_error.position`, also `*return_parse_end - value`
    pub position: usize,
}

/// What the parse entry points return; the outer `Err` is "not translated".
pub type ParseResult<N> = Result<Result<Parsed<N>, ParseError>, NotTranslated>;

struct Buf<'a> {
    content: &'a [u8],
    length: usize,
    offset: usize,
    depth: usize,
}

impl<'a> Buf<'a> {
    fn can_access(&self, i: usize) -> bool {
        self.offset.saturating_add(i) < self.length
    }
    fn can_read(&self, n: usize) -> bool {
        self.offset.saturating_add(n) <= self.length
    }
    fn cur(&self) -> Option<u8> {
        self.content.get(self.offset).copied()
    }
    fn cur_is(&self, c: u8) -> bool {
        self.can_access(0) && self.cur() == Some(c)
    }
    fn skip_ws(&mut self) {
        if !self.can_access(0) {
            return;
        }
        while self.can_access(0) && self.cur().is_some_and(|c| c <= 32) {
            self.offset += 1;
        }
        if self.offset == self.length {
            self.offset = self.offset.wrapping_sub(1);
        }
    }
    fn skip_bom(&mut self) {
        if self.offset != 0 {
            return;
        }
        if self.can_access(4) && self.content.len() >= 3 && self.content[..3] == [0xEF, 0xBB, 0xBF] {
            self.offset += 3;
        }
    }
    fn starts(&self, lit: &[u8]) -> bool {
        self.can_read(lit.len()) && self.content.get(self.offset..self.offset + lit.len()) == Some(lit)
    }
}

fn hex4(s: &[u8]) -> u32 {
    let mut h: u32 = 0;
    for (i, &c) in s.iter().enumerate().take(4) {
        let d = match c {
            b'0'..=b'9' => (c - b'0') as u32,
            b'A'..=b'F' => 10 + (c - b'A') as u32,
            b'a'..=b'f' => 10 + (c - b'a') as u32,
            _ => return 0,
        };
        h = h.wrapping_add(d);
        if i < 3 {
            h <<= 4;
        }
    }
    h
}

/// utf16_literal_to_utf8: (sequence_length, utf8 bytes, count); sequence_length 0 = fail. `p` is the index of the backslash.
fn utf16_to_utf8(content: &[u8], p: usize, end: usize) -> (usize, [u8; 4], usize) {
    let fail = (0, [0u8; 4], 0);
    if end - p < 6 {
        return fail;
    }
    let first = hex4(&content[p + 2..p + 6]);
    if (0xDC00..=0xDFFF).contains(&first) {
        return fail;
    }
    let seq;
    let mut cp: u32;
    if (0xD800..=0xDBFF).contains(&first) {
        let q = p + 6;
        seq = 12;
        if end - q < 6 {
            return fail;
        }
        if content[q] != b'\\' || content[q + 1] != b'u' {
            return fail;
        }
        let second = hex4(&content[q + 2..q + 6]);
        if !(0xDC00..=0xDFFF).contains(&second) {
            return fail;
        }
        cp = 0x10000 + (((first & 0x3FF) << 10) | (second & 0x3FF));
    } else {
        seq = 6;
        cp = first;
    }
    let (len, mark) = if cp < 0x80 {
        (1usize, 0u8)
    } else if cp < 0x800 {
        (2, 0xC0)
    } else if cp < 0x10000 {
        (3, 0xE0)
    } else if cp <= 0x10FFFF {
        (4, 0xF0)
    } else {
        return fail;
    };
    let mut out = [0u8; 4];
    let mut pos = len - 1;
    while pos > 0 {
        out[pos] = ((cp | 0x80) & 0xBF) as u8;
        cp >>= 6;
        pos -= 1;
    }
    out[0] = if len > 1 { ((cp | mark as u32) & 0xFF) as u8 } else { (cp & 0x7F) as u8 };
    (seq, out, len)
}

fn parse_string<B: NodeBuild>(b: &mut B, buf: &mut Buf) -> Option<B::Str> {
    let content = buf.content;
    let start = buf.offset;
    let len = buf.length;
    let mut ip = start.wrapping_add(1);
    if content.get(start) != Some(&b'"') {
        buf.offset = ip;
        return None;
    }
    let mut ie = start + 1;
    let mut skipped = 0usize;
    while ie < len && content[ie] != b'"' {
        if content[ie] == b'\\' {
            if ie + 1 >= len {
                buf.offset = ip;
                return None;
            }
            skipped += 1;
            ie += 1;
        }
        ie += 1;
    }
    if ie >= len || content[ie] != b'"' {
        buf.offset = ip;
        return None;
    }
    let cap = (ie - start) - skipped;
    let mut out = match b.str_begin(cap) {
        Some(o) => o,
        None => {
            buf.offset = ip;
            return None;
        }
    };
    while ip < ie {
        if content[ip] != b'\\' {
            if !b.str_push(&mut out, content[ip]) {
                buf.offset = ip;
                return None;
            }
            ip += 1;
        } else {
            let mut seq = 2;
            let c1 = content[ip + 1];
            let simple = match c1 {
                b'b' => Some(8u8),
                b'f' => Some(12),
                b'n' => Some(b'\n'),
                b'r' => Some(b'\r'),
                b't' => Some(b'\t'),
                b'"' | b'\\' | b'/' => Some(c1),
                b'u' => None,
                _ => {
                    buf.offset = ip;
                    return None;
                }
            };
            match simple {
                Some(ch) => {
                    if !b.str_push(&mut out, ch) {
                        buf.offset = ip;
                        return None;
                    }
                }
                None => {
                    let (sl, bytes, n) = utf16_to_utf8(content, ip, ie);
                    if sl == 0 {
                        buf.offset = ip;
                        return None;
                    }
                    for &x in &bytes[..n] {
                        if !b.str_push(&mut out, x) {
                            buf.offset = ip;
                            return None;
                        }
                    }
                    seq = sl;
                }
            }
            ip += seq;
        }
    }
    buf.offset = ie + 1;
    Some(b.str_finish(out))
}

fn parse_number<B: NodeBuild>(b: &mut B, buf: &mut Buf, item: &mut B::Node) -> bool {
    let mut n = 0;
    while buf.can_access(n) {
        match buf.content[buf.offset + n] {
            b'0'..=b'9' | b'+' | b'-' | b'e' | b'E' | b'.' => n += 1,
            _ => break,
        }
    }
    let s = &buf.content[buf.offset..buf.offset + n];
    // the longest prefix strtod accepts
    let mut j = 0;
    let neg = s.first() == Some(&b'-');
    if matches!(s.first(), Some(b'-') | Some(b'+')) {
        j = 1;
    }
    let i0 = j;
    while j < n && s[j].is_ascii_digit() {
        j += 1;
    }
    let int_digits = &s[i0..j];
    let mut frac_digits: &[u8] = &[];
    if j < n && s[j] == b'.' {
        j += 1;
        let f0 = j;
        while j < n && s[j].is_ascii_digit() {
            j += 1;
        }
        frac_digits = &s[f0..j];
    }
    if int_digits.is_empty() && frac_digits.is_empty() {
        return false;
    }
    let mut exp_neg = false;
    let mut exp_digits: &[u8] = &[];
    if j < n && (s[j] == b'e' || s[j] == b'E') {
        let mut k = j + 1;
        let mut en = false;
        if k < n && (s[k] == b'+' || s[k] == b'-') {
            en = s[k] == b'-';
            k += 1;
        }
        let e0 = k;
        while k < n && s[k].is_ascii_digit() {
            k += 1;
        }
        if k > e0 {
            exp_neg = en;
            exp_digits = &s[e0..k];
            j = k;
        }
    }
    let mut norm = String::new();
    if neg {
        norm.push('-');
    }
    norm.push_str(if int_digits.is_empty() { "0" } else { std::str::from_utf8(int_digits).unwrap_or("0") });
    norm.push('.');
    norm.push_str(if frac_digits.is_empty() { "0" } else { std::str::from_utf8(frac_digits).unwrap_or("0") });
    if !exp_digits.is_empty() {
        let mut e = 0;
        while e + 1 < exp_digits.len() && exp_digits[e] == b'0' {
            e += 1;
        }
        let ed = &exp_digits[e..];
        norm.push('e');
        if exp_neg {
            norm.push('-');
        }
        if ed.len() > 9 {
            norm.push_str("999999999");
        } else {
            norm.push_str(std::str::from_utf8(ed).unwrap_or("0"));
        }
    }
    let number: f64 = match norm.parse() {
        Ok(v) => v,
        Err(_) => return false,
    };
    b.set_valuedouble(item, number);
    let vi = if number >= i32::MAX as f64 {
        i32::MAX
    } else if number <= i32::MIN as f64 {
        i32::MIN
    } else {
        number as i32
    };
    b.set_valueint(item, vi);
    b.set_item_type(item, NUMBER);
    buf.offset += j;
    true
}

fn parse_value<B: NodeBuild>(b: &mut B, buf: &mut Buf, item: &mut B::Node) -> bool {
    if buf.starts(b"null") {
        b.set_item_type(item, NULL);
        buf.offset += 4;
        return true;
    }
    if buf.starts(b"false") {
        b.set_item_type(item, FALSE);
        buf.offset += 5;
        return true;
    }
    if buf.starts(b"true") {
        b.set_item_type(item, TRUE);
        b.set_valueint(item, 1);
        buf.offset += 4;
        return true;
    }
    if buf.cur_is(b'"') {
        return match parse_string(b, buf) {
            Some(s) => {
                b.set_item_type(item, STRING);
                b.set_valuestring(item, s);
                true
            }
            None => false,
        };
    }
    if buf.can_access(0) {
        let c = buf.cur().unwrap_or(0);
        if c == b'-' || c.is_ascii_digit() {
            return parse_number(b, buf, item);
        }
        if c == b'[' {
            return parse_array(b, buf, item);
        }
        if c == b'{' {
            return parse_object(b, buf, item);
        }
    }
    false
}

fn parse_array<B: NodeBuild>(b: &mut B, buf: &mut Buf, item: &mut B::Node) -> bool {
    if buf.depth >= NESTING_LIMIT {
        return false;
    }
    buf.depth += 1;
    if buf.cur() != Some(b'[') {
        return false;
    }
    buf.offset += 1;
    buf.skip_ws();
    if !buf.cur_is(b']') {
        if !buf.can_access(0) {
            buf.offset = buf.offset.wrapping_sub(1);
            return false;
        }
        buf.offset = buf.offset.wrapping_sub(1);
        loop {
            let mut node = match b.new_node() {
                Some(n) => n,
                None => return false,
            };
            buf.offset = buf.offset.wrapping_add(1);
            buf.skip_ws();
            if !parse_value(b, buf, &mut node) {
                return false;
            }
            buf.skip_ws();
            b.push_child(item, node);
            if !buf.cur_is(b',') {
                break;
            }
        }
        if !buf.cur_is(b']') {
            return false;
        }
    }
    buf.depth -= 1;
    b.set_item_type(item, ARRAY);
    buf.offset += 1;
    true
}

fn parse_object<B: NodeBuild>(b: &mut B, buf: &mut Buf, item: &mut B::Node) -> bool {
    if buf.depth >= NESTING_LIMIT {
        return false;
    }
    buf.depth += 1;
    if !buf.cur_is(b'{') {
        return false;
    }
    buf.offset += 1;
    buf.skip_ws();
    if !buf.cur_is(b'}') {
        if !buf.can_access(0) {
            buf.offset = buf.offset.wrapping_sub(1);
            return false;
        }
        buf.offset = buf.offset.wrapping_sub(1);
        loop {
            let mut node = match b.new_node() {
                Some(n) => n,
                None => return false,
            };
            if !buf.can_access(1) {
                return false;
            }
            buf.offset += 1;
            buf.skip_ws();
            let name = match parse_string(b, buf) {
                Some(s) => s,
                None => return false,
            };
            buf.skip_ws();
            b.set_string(&mut node, name);
            if !buf.cur_is(b':') {
                return false;
            }
            buf.offset += 1;
            buf.skip_ws();
            if !parse_value(b, buf, &mut node) {
                return false;
            }
            buf.skip_ws();
            b.push_child(item, node);
            if !buf.cur_is(b',') {
                break;
            }
        }
        if !buf.cur_is(b'}') {
            return false;
        }
    }
    buf.depth -= 1;
    b.set_item_type(item, OBJECT);
    buf.offset += 1;
    true
}

fn parse_top<B: NodeBuild>(b: &mut B, buf: &mut Buf, require: bool) -> Option<B::Node> {
    if buf.length == 0 {
        return None;
    }
    let mut item = b.new_node()?;
    buf.skip_bom();
    buf.skip_ws();
    if !parse_value(b, buf, &mut item) {
        return None;
    }
    if require {
        buf.skip_ws();
        if buf.offset >= buf.length || buf.cur() != Some(0) {
            return None;
        }
    }
    Some(item)
}

fn do_parse<B: NodeBuild>(b: &mut B, value: &[u8], require: bool) -> Result<Parsed<B::Node>, ParseError> {
    let mut buf = Buf { content: value, length: value.len(), offset: 0, depth: 0 };
    match parse_top(b, &mut buf, require) {
        Some(item) => Ok(Parsed { item, end: buf.offset }),
        None => {
            let position = if buf.offset < buf.length {
                buf.offset
            } else if buf.length > 0 {
                buf.length - 1
            } else {
                0
            };
            Err(ParseError { position })
        }
    }
}

/// `cJSON_ParseWithLengthOpts(value, value.len(), &end, require_null_terminated)` for a non-NULL `value`.
pub fn parse_with_length_opts<B: NodeBuild>(b: &mut B, value: &[u8], require_null_terminated: bool) -> ParseResult<B::Node> {
    Ok(do_parse(b, value, require_null_terminated))
}

/// `cJSON_ParseWithLength(value, value.len())`: no `return_parse_end`, `require_null_terminated` off.
pub fn parse_with_length<B: NodeBuild>(b: &mut B, value: &[u8]) -> ParseResult<B::Node> {
    Ok(do_parse(b, value, false))
}

/// `cJSON_ParseWithOpts(value, &end, require_null_terminated)` for a non-NULL C string. `value_with_nul` is the
/// string INCLUDING its terminating NUL (`strlen(value) + 1` bytes), which is the buffer the C parses.
pub fn parse_with_opts<B: NodeBuild>(b: &mut B, value_with_nul: &[u8], require_null_terminated: bool) -> ParseResult<B::Node> {
    Ok(do_parse(b, value_with_nul, require_null_terminated))
}

/// `cJSON_Parse(value)`: `cJSON_ParseWithOpts(value, 0, 0)`; `value_with_nul` as in [`parse_with_opts`].
pub fn parse<B: NodeBuild>(b: &mut B, value_with_nul: &[u8]) -> ParseResult<B::Node> {
    Ok(do_parse(b, value_with_nul, false))
}

/// `cJSON_GetArraySize(array)` for a non-NULL `array`.
pub fn get_array_size<R: NodeRead>(r: &R, array: R::Id) -> Result<i32, NotTranslated> {
    let mut size: usize = 0;
    let mut c = r.child(array);
    while let Some(k) = c {
        size = size.wrapping_add(1);
        c = r.next(k);
    }
    Ok(size as i32)
}

/// `cJSON_GetArrayItem(array, index)` for a non-NULL `array`.
pub fn get_array_item<R: NodeRead>(r: &R, array: R::Id, index: i32) -> Result<Option<R::Id>, NotTranslated> {
    if index < 0 {
        return Ok(None);
    }
    let mut idx = index as usize;
    let mut c = r.child(array);
    while let Some(k) = c {
        if idx == 0 {
            break;
        }
        idx -= 1;
        c = r.next(k);
    }
    Ok(c)
}

fn cstr(s: &[u8]) -> &[u8] {
    &s[..s.iter().position(|&x| x == 0).unwrap_or(s.len())]
}

fn ci_cmp(a: &[u8], b: &[u8]) -> i32 {
    let mut i = 0;
    loop {
        let x = a.get(i).copied().unwrap_or(0);
        let y = b.get(i).copied().unwrap_or(0);
        let (lx, ly) = (x.to_ascii_lowercase(), y.to_ascii_lowercase());
        if lx != ly {
            return lx as i32 - ly as i32;
        }
        if x == 0 {
            return 0;
        }
        i += 1;
    }
}

fn get_object_item_impl<R: NodeRead>(r: &R, object: R::Id, name: &[u8], case_sensitive: bool) -> Option<R::Id> {
    let name = cstr(name);
    let mut cur = r.child(object);
    if case_sensitive {
        while let Some(k) = cur {
            match r.string(k) {
                Some(s) if cstr(s) != name => cur = r.next(k),
                _ => break,
            }
        }
    } else {
        while let Some(k) = cur {
            let differs = match r.string(k) {
                None => true,
                Some(s) => ci_cmp(name, cstr(s)) != 0,
            };
            if !differs {
                break;
            }
            cur = r.next(k);
        }
    }
    match cur {
        Some(k) if r.string(k).is_some() => Some(k),
        _ => None,
    }
}

/// `cJSON_GetObjectItem(object, string)` (case-insensitive) for non-NULL arguments; `string` without its NUL.
pub fn get_object_item<R: NodeRead>(r: &R, object: R::Id, string: &[u8]) -> Result<Option<R::Id>, NotTranslated> {
    Ok(get_object_item_impl(r, object, string, false))
}

/// `cJSON_GetObjectItemCaseSensitive(object, string)` for non-NULL arguments; `string` without its NUL.
pub fn get_object_item_case_sensitive<R: NodeRead>(r: &R, object: R::Id, string: &[u8]) -> Result<Option<R::Id>, NotTranslated> {
    Ok(get_object_item_impl(r, object, string, true))
}

/// `cJSON_HasObjectItem(object, string)` for non-NULL arguments; `string` without its NUL.
pub fn has_object_item<R: NodeRead>(r: &R, object: R::Id, string: &[u8]) -> Result<bool, NotTranslated> {
    Ok(get_object_item_impl(r, object, string, false).is_some())
}

/// `cJSON_GetStringValue(item)` for a non-NULL `item`: whether the C returns `item->valuestring` (true) or NULL
/// because the item is not a string (false).
pub fn get_string_value<R: NodeRead>(r: &R, item: R::Id) -> Result<bool, NotTranslated> {
    Ok(r.item_type(item) & 0xFF == STRING)
}

/// `cJSON_GetNumberValue(item)` for a non-NULL `item`.
pub fn get_number_value<R: NodeRead>(r: &R, item: R::Id) -> Result<f64, NotTranslated> {
    if r.item_type(item) & 0xFF != NUMBER {
        return Ok(f64::NAN);
    }
    Ok(r.valuedouble(item))
}

/// The ten `cJSON_Is*` tests for a non-NULL `item`, as a bit set: bit 0 `IsInvalid`, 1 `IsFalse`, 2 `IsTrue`,
/// 3 `IsBool`, 4 `IsNull`, 5 `IsNumber`, 6 `IsString`, 7 `IsArray`, 8 `IsObject`, 9 `IsRaw`.
pub fn type_tests<R: NodeRead>(r: &R, item: R::Id) -> Result<u32, NotTranslated> {
    let t = r.item_type(item);
    let lo = t & 0xFF;
    let bits = [
        lo == INVALID,
        lo == FALSE,
        lo == TRUE,
        t & (TRUE | FALSE) != 0,
        lo == NULL,
        lo == NUMBER,
        lo == STRING,
        lo == ARRAY,
        lo == OBJECT,
        lo == RAW,
    ];
    let mut out = 0u32;
    for (i, &v) in bits.iter().enumerate() {
        if v {
            out |= 1 << i;
        }
    }
    Ok(out)
}

/// `cJSON_Version()` without the NUL.
pub fn version() -> Result<Vec<u8>, NotTranslated> {
    Ok(b"1.7.19".to_vec())
}
