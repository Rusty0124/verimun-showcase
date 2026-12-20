#![forbid(unsafe_code)]
#![no_std]
//! stbi_fresh: the safe Rust translation of stb_image.h's zlib + PNG family (BENCHMARK.md S-G; see DESIGN.md next
//! to this file for the full reasoning behind every choice below). `no_std` (core + alloc). The traits, types and
//! signatures below are GIVEN: keep them exactly (checked); replace the function bodies, and add private helpers
//! as you need. **The `alloc` module below (between its marked "BEGIN GIVEN"/"END GIVEN" lines) is not yours to
//! edit — translate the functions above and below it, not the module itself.** Never name anything you define
//! `alloc`, `std` or `core` (no `fn alloc`, no variable or module of those names): the core's allow-list reads
//! every bare use of those three words as the crate itself and the safety check rejects the attempt (#250).
//! It is given and fixed by hash
//! (`stbi_fresh_alloc_check.py`) for two reasons: it's the only place allowed to name `alloc_crate`/`alloc`,
//! `Vec`, `Box`, `String` or `format!` (use `Buf<T>` for every growable buffer elsewhere), AND it holds the
//! pipeline's own wire-format wrapper functions (`*_wire`, one per `api.toml` entry) that the differential harness
//! calls directly — pinning those too stops a translation from editing the comparison itself (dropping a reason
//! or pixels from the record, say) rather than the thing being compared. Both the hash pin and an allow-list grep
//! over the rest of the file are enforced at the pipeline's safety stage (`pipeline.py`'s `safety_findings`),
//! which reuses `stbi_fresh_alloc_check.py`'s own region/hash-pin logic rather than re-implementing it.
//!
//! **Allocation order (DESIGN.md §4b):** mirror the C's own size/overflow checks (`stbi__mad3sizes_valid`-style,
//! and the `(1<<30)` dimension checks) BEFORE calling `try_zeroed`/`try_grow`, never after — a `try_grow` failure
//! is then unambiguously the C's own allocator failing, never the detector of "too large" itself. Allocation sizes
//! and their order follow the C's own, site by site (this matters under OPEN-ALLOCBOX's memory cap).
//!
//! **Out-params (DESIGN.md §5, §7a):** write `x`/`y`/`comp` at the point the C does (mid-function, e.g. where
//! `stbi__do_png` writes them, :5284-5286 in the pinned header), not deferred until a success return — a real C
//! path writes them and then still fails afterward (`outofmem` in the bit-depth conversion).
//!
//! **Silent failures (DESIGN.md §4):** `None` in `Option<Reason>` means "the C's thread-local reason is
//! unchanged" — three call sites in this family fail without calling the C's error setter at all; inventing or
//! reusing a reason there grades DIFFERENT.
//!
//! **Never return `NOT_TRANSLATED`:** each given function's placeholder body returns it (as
//! `Err(Some(NOT_TRANSLATED))`/`Load::Failed(Some(NOT_TRANSLATED))`) so the wrapper calling it directly can tell
//! "not translated yet" apart from a real answer that looks the same. Remove that return along with the rest of
//! the placeholder body when you translate the function — a real translation never produces it, on any path. If
//! the harness reports a function you DID implement as "not translated," a given function it calls (directly or
//! through another one of yours) still returns this marker somewhere on the path the input took.
//!
//! **Two more terminal conditions a safety rejection does not get a repair round for (Fopus's fix-check F1,
//! 2026-12-17):** (a) the `pub use alloc::{...};` statement right after the "END GIVEN" line below is ALSO
//! pinned, byte for byte, against this same given file's own copy of it — do not edit it, reflow it onto a
//! different number of lines, or put anything between the "END GIVEN" line and it, even a comment or a blank
//! line, or the attempt is rejected. (b) Never write the name `NOT_TRANSLATED` anywhere in a function's CODE
//! (comments are stripped before this check runs, so only the code itself matters) — a body that merely names
//! it there is treated the same as one that still returns it (a stub), whether or not that code path is
//! reachable.

// BEGIN GIVEN: stbi_fresh alloc + harness wire module — given and fixed by hash (DESIGN.md §4b, §12; Fopus
// N3/N4/N5; Mopus). Two reasons this one region covers both:
// (1) it (including its own `extern crate alloc`) is the only place in this file allowed to name the real
//     allocation crate, `Vec`, `Box`, `String` or `format!` — a grep over the rest of the file enforces that
//     (stbi_fresh_alloc_check.py); referring to THIS module from outside (`alloc::Buf`, `alloc::try_zeroed`, ...)
//     is fine and expected, it's how the rest of the file uses the only growable buffer type it's allowed.
// (2) it holds the pipeline's own wire-format wrapper functions (`*_wire`, DESIGN.md §12) that `new_target.py`'s
//     generated harness calls directly (`{crate}_core::{name}(&req.data, cap)` — confirmed by reading
//     `gen_harness_rs`, :491-567: for `pattern = "transform"` the generated call goes straight into the core
//     crate, never through a `rust_adapter`, so there is no `adapter.rs` in this target at all; `adapter::{name}`
//     is only used for `pattern = "tree"`). Pinning the wrappers is not just tidy, it's required: if a
//     translation could edit them, it could make the comparison trivially easy to pass — for example by quietly
//     dropping the reason or the pixel bytes from a record — without the given functions above actually being
//     correct. With the wrappers pinned, a translation can only change what the given functions themselves
//     return; it cannot change how that return value is compared. **The wrappers do no deciding of their own:**
//     each one only parses its fixed data-prefix (DESIGN.md §12), builds a `Context` when needed, calls exactly
//     one given function, and encodes its result per §12's layout — no branching on the payload's own content
//     beyond that fixed-shape parse. The one exception is a bounds check against a malformed/too-short `data` or
//     an undersized `cap`, which returns a uniform `ret = -1, out: empty` regardless of what the bytes are (a
//     safety clamp against a misconfigured test case, not a decision about what's inside it).
// This block itself is checked against its own recorded sha256 at the pipeline's safety stage (which calls into
// this same logic via `stbi_fresh_alloc_check.py`, not a second implementation of it): the translator may not edit
// anything between this line and the matching "END GIVEN" line below. An edited region is an invalid attempt, not
// a translation — the allow-list by construction (N4) only holds if the thing doing the allowing can't itself be
// rewritten, and the wire format's integrity only holds if the wrappers can't be either.
//
// `limit` is not `capacity()`: `Vec::try_reserve_exact` only guarantees capacity >= what was asked for — the
// allocator may give more, and capacity "can not be relied upon to be precisely minimal" (its own documentation).
// `Buf::limit` instead mirrors the C's own tracked bound (`stbi__zexpand`'s own doubling `limit`/`zout_end`,
// :4273-4293) exactly: the caller raises `limit` itself, following the C's own growth arithmetic, before calling
// `try_grow` with a new length past it — `try_grow` never consults the underlying allocator's actual capacity.
mod alloc {
    extern crate alloc as alloc_crate;
    use alloc_crate::vec::Vec;

    /// A fallibly-allocated, fallibly-grown buffer. Built only by `try_zeroed`, grown only by `try_grow`.
    pub struct Buf<T> {
        v: Vec<T>,
        /// The C's own current size bound for this allocation. Set to `n` by `try_zeroed`; the caller raises it
        /// before a `try_grow` past it.
        pub limit: usize,
    }

    impl<T> Buf<T> {
        pub fn len(&self) -> usize {
            self.v.len()
        }

        pub fn is_empty(&self) -> bool {
            self.v.is_empty()
        }

        pub fn as_slice(&self) -> &[T] {
            &self.v
        }

        pub fn as_mut_slice(&mut self) -> &mut [T] {
            &mut self.v
        }

        /// Consumes the `Buf`, handing the real `Vec<T>` to the shim (a separate, `std` crate, free to use `Vec`
        /// itself at its own FFI boundary — the allow-list above is a `core/src` rule, not a workspace-wide one).
        pub fn into_vec(self) -> Vec<T> {
            self.v
        }
    }

    /// `n` `T::default()`-filled elements, or `None` when the allocator refuses `n` (a fallible probe first); then
    /// zeroed lazily, as the C's calloc (`vec!` of a zero takes `alloc_zeroed`). `limit` starts at `n`.
    pub fn try_zeroed<T: Copy + Default>(n: usize) -> Option<Buf<T>> {
        let mut v: Vec<T> = Vec::new();
        v.try_reserve_exact(n).ok()?;
        drop(v);
        Some(Buf { v: alloc_crate::vec![T::default(); n], limit: n })
    }

    /// Grows (or shrinks) `v` to exactly `new_len` elements, `T::default()`-filled on growth. `false` (`v`
    /// unchanged) if `new_len` exceeds `v.limit`, or the allocator fails — never a panic or abort.
    pub fn try_grow<T: Copy + Default>(v: &mut Buf<T>, new_len: usize) -> bool {
        if new_len > v.limit {
            return false;
        }
        if new_len <= v.v.len() {
            v.v.truncate(new_len);
            return true;
        }
        let additional = new_len - v.v.len();
        if v.v.try_reserve_exact(additional).is_err() {
            return false;
        }
        v.v.resize(new_len, T::default());
        true
    }

    // ---------------------------------------------------------------------------------- harness wire (DESIGN.md §12)

    /// What `new_target.py`'s generated harness compares: `ret` and the WHOLE `out` (the support crate's `wire::compare`
    /// compares every byte and the length; #248 corrects this comment, which used to say "the first `ret` bytes").
    /// So `out` must be exactly the bytes the C oracle returns: the record's first `ret` bytes (`cut` below), and
    /// empty when `ret < 0`. This is the generated `pattern = "transform"` shape exactly (`gen_core_rs`); defined
    /// here, not regenerated, because `rust_api` is copied to `core/src/lib.rs` verbatim.
    pub struct Transformed {
        pub ret: i32,
        pub out: Vec<u8>,
    }

    /// `driver.c`'s own sentinel for an out-param the C did not write (`driver.c:64`), reused here so the
    /// pipeline's wire records and the checker's own records agree on what "unwritten" looks like.
    const SENT: i32 = 0x5A5A_5A5A;

    fn put_i32(out: &mut [u8], at: usize, v: i32) {
        out[at..at + 4].copy_from_slice(&v.to_le_bytes());
    }

    fn put_u32(out: &mut [u8], at: usize, v: u32) {
        out[at..at + 4].copy_from_slice(&v.to_le_bytes());
    }

    fn put_i64(out: &mut [u8], at: usize, v: i64) {
        out[at..at + 8].copy_from_slice(&v.to_le_bytes());
    }

    fn err_record() -> Transformed {
        Transformed { ret: -1, out: Vec::new() }
    }

    /// #248 (Mopus, 2026-12-17): a record is exactly its first `n` bytes (`n` = the record's own `ret`), the same
    /// bytes the C oracle returns. Every record above is built in a `cap`-sized buffer; returning that whole
    /// buffer made every such record differ from the C's in length (attempt 1c, 628,506 divergences), because the
    /// comparison (the support crate's `wire::compare`) compares the whole `out`, not a `ret`-long prefix.
    fn cut(b: Buf<u8>, n: usize) -> Vec<u8> {
        let mut v = b.into_vec();
        v.truncate(n);
        v
    }

    /// A `Reason` the real C can never produce (its own strings are all literal C string constants or the
    /// `"XXXX PNG chunk not known"` template below). A given function's placeholder body returns this instead of
    /// its usual stand-in (`Err(None)`/`Load::NotPng`) so the wrapper calling it directly can tell "not translated
    /// yet" apart from a real answer that happens to look the same -- the gap the control stage found (Mopus,
    /// 2026-12-17): every wrapper below turned any `Err` into a normal error record, so an untranslated stub
    /// matched the C's own failing cases. The check is on this VALUE, carried through an ordinary return, in
    /// whichever thread made the call -- no shared state, nothing to race. `render_reason` is total over
    /// `Reason`, so if a check below were ever missed or edited out, this would still render as reason bytes the
    /// C never produces, rather than silently matching -- fail-closed in depth, not just at the check.
    ///
    /// `None` (in `Err(None)`/`Load::Failed(None)`) keeps its separate, existing meaning unchanged: the C's own
    /// thread-local reason is unchanged at that failure site (the file header's "Silent failures" paragraph
    /// above). `Some(NOT_TRANSLATED)` is never a reason the C itself set.
    pub const NOT_TRANSLATED: super::Reason = super::Reason::Static("not translated");

    /// `Reason::UnknownChunk` has no representation of its own in the C — it writes the chunk's 4 type bytes into
    /// the same static buffer as every other unknown-chunk failure, `"XXXX PNG chunk not known"` (:5247-5251), and
    /// reports that string. So both sides render it to exactly that string before putting it on the wire (DESIGN.md
    /// §12a); the Rust side does it here so the wire format doesn't need a separate `UnknownChunk` tag at all.
    fn render_reason(r: super::Reason) -> Option<Buf<u8>> {
        match r {
            super::Reason::Static(s) => {
                let bytes = s.as_bytes();
                let mut b = try_zeroed::<u8>(bytes.len())?;
                b.as_mut_slice().copy_from_slice(bytes);
                Some(b)
            }
            super::Reason::UnknownChunk(chunk) => {
                const TEMPLATE: &[u8] = b"XXXX PNG chunk not known";
                // #248 (Mopus; found by G-W): the C reports this buffer as a C string, so a 0 byte among the
                // chunk's 4 type bytes ends it there (`stbi_failure_reason()` + strlen, adapter.h). Render only
                // up to that 0, exactly the bytes the C oracle puts on the wire.
                let n = chunk.iter().position(|&c| c == 0).unwrap_or(TEMPLATE.len());
                let mut b = try_zeroed::<u8>(n)?;
                for (i, d) in b.as_mut_slice().iter_mut().enumerate() {
                    *d = if i < 4 { chunk[i] } else { TEMPLATE[i] };
                }
                Some(b)
            }
        }
    }

    /// `stbi_zlib_decode_malloc_guesssize` (`data = [initial_size: i32 LE][payload]`, `parse_header` forced true,
    /// matching the C's own `stbi__do_zlib(&a, p, initial_size, 1, 1)`).
    pub fn zlib_decode_malloc_guesssize_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 4 {
            return Ok(err_record());
        }
        let initial_size = i32::from_le_bytes([data[0], data[1], data[2], data[3]]);
        if initial_size == 0 {
            // Fopus G5: stbi__zexpand (:4281-4284) doubles a limit of 0 forever -- malloc(0) succeeds (a real,
            // non-NULL block) and the C hangs, never returning. gen_stb excludes this exact value from its own
            // domain for that reason (gen_stb.py, rule r4 §3) -- reachable here only because the gen stage
            // mutates the data prefix's raw bytes with no notion of this family's semantics, and a single byte
            // flip on initial_size's own 4 bytes can zero it. A faithful translation would hang too, and a Rust
            // timeout ends the whole run (FAILED), not just this one case -- rejected uniformly on both sides
            // (adapter.h's own zlib-guess clamp) as the §12 safety clamp this already is for a malformed/
            // undersized cap: out of domain, same as initial_size < 0 staying in-domain as Err(None) (:4522-4523).
            return Ok(err_record());
        }
        encode_zlib_guess(super::zlib_decode_guesssize(&data[4..], initial_size, true), cap)
    }

    /// `stbi_zlib_decode_malloc_guesssize_headerflag` (`data = [initial_size: i32 LE][parse_header: u8][payload]`).
    pub fn zlib_decode_guesssize_headerflag_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 5 {
            return Ok(err_record());
        }
        let initial_size = i32::from_le_bytes([data[0], data[1], data[2], data[3]]);
        if initial_size == 0 {
            return Ok(err_record());      // Fopus G5: same hang, same fix (zlib_decode_malloc_guesssize_wire's own comment)
        }
        let parse_header = data[4] != 0;
        encode_zlib_guess(super::zlib_decode_guesssize(&data[5..], initial_size, parse_header), cap)
    }

    /// `stbi_zlib_decode_malloc` (`initial_size = 16384`, `parse_header = true`, confirmed :4538).
    pub fn zlib_decode_malloc_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        encode_zlib_guess(super::zlib_decode_guesssize(data, 16384, true), cap)
    }

    /// `stbi_zlib_decode_noheader_malloc` (`initial_size = 16384`, `parse_header = false`, confirmed :4571-4575).
    pub fn zlib_decode_noheader_malloc_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        encode_zlib_guess(super::zlib_decode_guesssize(data, 16384, false), cap)
    }

    fn encode_zlib_guess(r: super::Decoded<Buf<u8>>, cap: usize) -> Result<Transformed, super::NotTranslated> {
        // Mopus 2026-12-17: the check comes first, before try_zeroed(cap) -- an allocation failure below must
        // not silently hide the marker behind err_record().
        if let Err(Some(reason)) = &r {
            if *reason == super::NOT_TRANSLATED {
                return Err(super::NotTranslated);
            }
        }
        let mut rec = match try_zeroed::<u8>(cap) {
            Some(b) => b,
            None => return Ok(err_record()),
        };
        Ok(match r {
            Err(None) => {
                put_i32(rec.as_mut_slice(), 0, 0);
                Transformed { ret: 4, out: cut(rec, 4) }
            }
            Err(Some(reason)) => {
                let rb = match render_reason(reason) {
                    Some(b) => b,
                    None => return Ok(err_record()),
                };
                let rbytes = rb.as_slice();
                let need = 8 + rbytes.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_u32(s, 4, rbytes.len() as u32);
                s[8..8 + rbytes.len()].copy_from_slice(rbytes);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
            Ok(buf) => {
                let bytes = buf.as_slice();
                let need = 4 + bytes.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 2);
                s[4..4 + bytes.len()].copy_from_slice(bytes);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
        })
    }

    /// `stbi_zlib_decode_buffer` (`data = [olen: u32 LE][payload]`, `parse_header = true`): the C's own
    /// `ret`/`out` convention IS this wire format's — no custom record needed (DESIGN.md §12a).
    pub fn zlib_decode_buffer_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        encode_zlib_into(data, cap, true)
    }

    /// `stbi_zlib_decode_noheader_buffer` (`data = [olen: u32 LE][payload]`, `parse_header = false`).
    pub fn zlib_decode_noheader_buffer_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        encode_zlib_into(data, cap, false)
    }

    fn encode_zlib_into(data: &[u8], cap: usize, parse_header: bool) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 4 {
            return Ok(err_record());
        }
        let olen = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
        if olen > cap {
            return Ok(err_record());
        }
        let mut out_buf = match try_zeroed::<u8>(olen) {
            Some(b) => b,
            None => return Ok(err_record()),
        };
        match super::zlib_decode_into(out_buf.as_mut_slice(), &data[4..], parse_header) {
            Ok(n) => Ok(Transformed { ret: n as i32, out: cut(out_buf, n) }),      // #248: the C commits only `ret` bytes
            Err(Some(reason)) if reason == super::NOT_TRANSLATED => Err(super::NotTranslated),
            Err(_) => Ok(err_record()),
        }
    }

    /// Shared body for `load_from_memory_wire` and `flagged_load_from_memory_wire` (DESIGN.md §12b): given an
    /// already-merged `DecodeOptions`, build the `Context`, call `load`, and encode the §12b record. Factored out
    /// so the two wire functions, which differ only in how `opts` gets computed, don't duplicate this match.
    fn load_record(ctx: &mut super::Context, desired_channels: i32, opts: &super::DecodeOptions, cap: usize) -> Result<Transformed, super::NotTranslated> {
        if cap < 20 {
            return Ok(err_record());
        }
        let mut x: i32 = SENT;
        let mut y: i32 = SENT;
        let mut comp: i32 = SENT;
        let result = super::load(ctx, &mut x, &mut y, &mut comp, desired_channels, opts);
        if let super::Load::Failed(Some(reason)) = &result {
            if *reason == super::NOT_TRANSLATED {
                return Err(super::NotTranslated);
            }
        }

        let mut rec = match try_zeroed::<u8>(cap) {
            Some(b) => b,
            None => return Ok(err_record()),
        };
        {
            let s = rec.as_mut_slice();
            put_i32(s, 4, x);
            put_i32(s, 8, y);
            put_i32(s, 12, comp);
        }
        Ok(match result {
            super::Load::NotPng => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 0);
                put_i32(s, 16, 0);
                Transformed { ret: 20, out: cut(rec, 20) }
            }
            super::Load::Failed(None) => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 16, 0);
                Transformed { ret: 20, out: cut(rec, 20) }
            }
            super::Load::Failed(Some(reason)) => {
                let rb = match render_reason(reason) {
                    Some(b) => b,
                    None => return Ok(err_record()),
                };
                let rbytes = rb.as_slice();
                let need = 24 + rbytes.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 16, 1);
                put_u32(s, 20, rbytes.len() as u32);
                s[24..24 + rbytes.len()].copy_from_slice(rbytes);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
            super::Load::Ok(pixels) => {
                let px = pixels.as_slice();
                let need = 20 + px.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 2);
                put_i32(s, 16, 0);
                s[20..20 + px.len()].copy_from_slice(px);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
        })
    }

    /// `stbi_load_from_memory` (`data = [desired_channels: i32 LE][flip: u8][unpremultiply: u8][iphone: u8]
    /// [the PNG payload]`). Record layout: DESIGN.md §12b.
    ///
    /// Fopus G7 (corrected, `REVIEW_stb_sg_family_fixes2_2026-12-17_fopus.md`): `load`'s own doc comment (below,
    /// `load()`) has the real shape -- the signature read TWICE (`png_test` + `rewind`, then the full parse's
    /// own re-read), IHDR read ONCE, no header-scan probe added. This wrapper's own `load_from_callbacks_wire`
    /// chunk=1/chunk=7 tests pin exactly that: a VALID signature under a short chunk still gets "bad png sig",
    /// which only happens because the second read sees a stale buffer window, not because of any extra scan.
    ///
    /// Fopus G9: `desired_channels` here is whatever bytes the mutation stage leaves in `data[0..4]` -- values
    /// outside `0..=4` are reachable and fine, NOT a bug to clamp on this (wire) side. The real C handles them
    /// without the `STBI_ASSERT` at `:1761`/`:1818` ever running: `stbi__do_png` returns `"bad req_comp"`
    /// (`:5266`) first. `load`'s own translation must keep that check -- this wire function is the only
    /// in-pipeline path that can reach it with an out-of-range value, since `gen_stb`'s own PNG generator (rule
    /// r4) keeps `req_comp` inside `0..=4` and never produces this case itself.
    pub fn load_from_memory_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 7 {
            return Ok(err_record());
        }
        let desired_channels = i32::from_le_bytes([data[0], data[1], data[2], data[3]]);
        let opts = super::DecodeOptions {
            flip_vertically: data[4] != 0,
            unpremultiply: data[5] != 0,
            convert_iphone_to_rgb: data[6] != 0,
        };
        {
            let mut ctx = super::Context::from_memory(&data[7..]);
            load_record(&mut ctx, desired_channels, &opts, cap)
        }
    }

    // ---------------------------------------------------------- record/replay (DESIGN.md §12d r2, Fopus R1)

    /// One call the shim's `Source` wrapper observed, in the order it happened. `Read` keeps the bytes actually
    /// returned (not just how many), since a hand-off's replay must hand the C's own `Context` the identical
    /// bytes the Rust `Context` saw, not merely a same-length buffer (Fopus R1: §7b needed "the bytes actually
    /// returned", not just lengths). Lives inside this pinned module because it needs `Vec` (owned bytes);
    /// `ScheduledSource`/`FileSource` (outside this module, DESIGN.md §12d r2) are the plain, non-allocating
    /// sources this wraps.
    pub enum RecordedCall {
        Read { requested: usize, bytes: Vec<u8> },
        Skip { n: i32 },
        Eof { answer: bool },
    }

    /// Wraps a live `Source`, recording every call against it in order. Forwards each call's real result
    /// unchanged -- recording never changes what the wrapped `Context` observes.
    pub struct RecordingSource<'a> {
        inner: &'a mut dyn super::Source,
        pub log: Vec<RecordedCall>,
    }
    impl<'a> RecordingSource<'a> {
        pub fn new(inner: &'a mut dyn super::Source) -> Self {
            RecordingSource { inner, log: Vec::new() }
        }
    }
    impl<'a> super::Source for RecordingSource<'a> {
        fn read(&mut self, buf: &mut [u8]) -> usize {
            let n = self.inner.read(buf);
            self.log.push(RecordedCall::Read { requested: buf.len(), bytes: buf[..n].to_vec() });
            n
        }
        fn skip(&mut self, n: i32) {
            self.inner.skip(n);
            self.log.push(RecordedCall::Skip { n });
        }
        fn eof(&mut self) -> bool {
            let a = self.inner.eof();
            self.log.push(RecordedCall::Eof { answer: a });
            a
        }
    }

    /// Which invariant a replay broke (DESIGN.md §12d r2 R1): a translation's `Context` making a DIFFERENT call
    /// than what was recorded against the real source, at the same position in the sequence -- surfaced, never
    /// silently absorbed into "whatever bytes came back".
    #[derive(Clone, Copy, Debug, PartialEq, Eq)]
    pub enum ReplayMismatch {
        /// The recorded call at this position was a different kind (e.g. `skip` where a `read` was recorded).
        WrongKind,
        /// A `read`/`skip` call's own length didn't match the recorded one at this position.
        WrongLength,
    }

    /// Serves a recorded call list first -- asserting each call's kind and length against the recorded one at
    /// the same position, recording the first mismatch rather than guessing or silently diverging -- then passes
    /// through to a live fallback `Source` once the list is exhausted (DESIGN.md §12d r2 R1's hand-off design).
    pub struct ReplaySource<'a> {
        recorded: &'a [RecordedCall],
        idx: usize,
        live: &'a mut dyn super::Source,
        pub mismatch: Option<ReplayMismatch>,
    }
    impl<'a> ReplaySource<'a> {
        pub fn new(recorded: &'a [RecordedCall], live: &'a mut dyn super::Source) -> Self {
            ReplaySource { recorded, idx: 0, live, mismatch: None }
        }
        /// Fopus G8: whether every recorded call was replayed, not just whether the ones that WERE replayed
        /// matched (`mismatch`) -- a translation that stops early (reads less than the recording) leaves
        /// `mismatch` at `None` and would otherwise look like a clean match.
        pub fn fully_replayed(&self) -> bool {
            self.idx == self.recorded.len()
        }
    }
    impl<'a> super::Source for ReplaySource<'a> {
        fn read(&mut self, buf: &mut [u8]) -> usize {
            if self.idx < self.recorded.len() {
                let call = &self.recorded[self.idx];
                self.idx += 1;
                return match call {
                    RecordedCall::Read { requested, bytes } => {
                        if *requested != buf.len() && self.mismatch.is_none() {
                            self.mismatch = Some(ReplayMismatch::WrongLength);
                        }
                        let n = bytes.len().min(buf.len());
                        buf[..n].copy_from_slice(&bytes[..n]);
                        n
                    }
                    _ => {
                        if self.mismatch.is_none() {
                            self.mismatch = Some(ReplayMismatch::WrongKind);
                        }
                        0
                    }
                };
            }
            self.live.read(buf)
        }
        fn skip(&mut self, n: i32) {
            if self.idx < self.recorded.len() {
                let call = &self.recorded[self.idx];
                self.idx += 1;
                match call {
                    RecordedCall::Skip { n: rn } => {
                        if *rn != n && self.mismatch.is_none() {
                            self.mismatch = Some(ReplayMismatch::WrongLength);
                        }
                    }
                    _ => {
                        if self.mismatch.is_none() {
                            self.mismatch = Some(ReplayMismatch::WrongKind);
                        }
                    }
                }
                return;
            }
            self.live.skip(n)
        }
        fn eof(&mut self) -> bool {
            if self.idx < self.recorded.len() {
                let call = &self.recorded[self.idx];
                self.idx += 1;
                return match call {
                    RecordedCall::Eof { answer } => *answer,
                    _ => {
                        if self.mismatch.is_none() {
                            self.mismatch = Some(ReplayMismatch::WrongKind);
                        }
                        false
                    }
                };
            }
            self.live.eof()
        }
    }

    /// Invariant (i) (DESIGN.md §12d r2 R1): for this family, a recorded prefix destined for a probe/`NotPng`
    /// hand-off is only `read(128)`/`skip(n)` calls -- `png_test` is eight `get8`s (never a short read request)
    /// and a header scan's `SCAN_header` returns before any `getn` shorter than a full refill; no PNG/zlib code
    /// calls `eof()` at all. Returns the index of the first call that isn't one of those, if any.
    pub fn check_invariant_i(log: &[RecordedCall]) -> Option<usize> {
        for (i, call) in log.iter().enumerate() {
            match call {
                RecordedCall::Read { requested, .. } if *requested == 128 => {}
                RecordedCall::Skip { .. } => {}
                _ => return Some(i),
            }
        }
        None
    }

    /// A per-flag, per-"thread" set-once override tracker (DESIGN.md §3, Fopus F9): mirrors the C's own
    /// `thread_overridden ? local : global` merge for exactly one flag. There is no real OS thread here -- this
    /// harness only ever calls these setters from one thread -- so one `FlagState` per flag, constructed fresh
    /// (`Default`) at the start of every wire call, already is "reset before each case": there is no persistent
    /// state across calls to reset, unlike the C oracle's real globals (DESIGN.md §12e).
    #[derive(Clone, Copy, Default)]
    struct FlagState {
        global: bool,
        local: bool,
        set: bool,
    }
    impl FlagState {
        fn apply(&mut self, kind: u8, value: bool) {
            if kind == 0 {
                self.global = value;
            } else {
                self.local = value;
                self.set = true;
            }
        }
        fn merged(&self) -> bool {
            if self.set {
                self.local
            } else {
                self.global
            }
        }
    }

    /// `stbi_load_from_memory`, with a leading op sequence exercising `DecodeOptions`' set-once-per-thread merge
    /// (DESIGN.md §3/§12e) instead of three pre-merged flag bytes: `data = [n_ops: u8][ops: (flag: u8, kind: u8,
    /// value: u8) × n_ops][desired_channels: i32 LE][the PNG payload]`. `flag`: 0 = flip_vertically, 1 =
    /// unpremultiply, 2 = convert_iphone_to_rgb. `kind`: 0 = the plain (global) setter, 1 = the `_thread` setter.
    /// Record layout: identical to `load_from_memory_wire` (§12b) -- this only changes how `opts` is computed,
    /// not what gets compared once it is.
    pub fn flagged_load_from_memory_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.is_empty() {
            return Ok(err_record());
        }
        let n_ops = data[0] as usize;
        let mut i = 1usize;
        let mut flip = FlagState::default();
        let mut unpremul = FlagState::default();
        let mut iphone = FlagState::default();
        for _ in 0..n_ops {
            if i + 3 > data.len() {
                return Ok(err_record());
            }
            let (flag, kind, value) = (data[i], data[i + 1], data[i + 2] != 0);
            match flag {
                0 => flip.apply(kind, value),
                1 => unpremul.apply(kind, value),
                2 => iphone.apply(kind, value),
                _ => return Ok(err_record()),
            }
            i += 3;
        }
        if i + 4 > data.len() {
            return Ok(err_record());
        }
        let desired_channels = i32::from_le_bytes([data[i], data[i + 1], data[i + 2], data[i + 3]]);
        i += 4;
        let opts = super::DecodeOptions {
            flip_vertically: flip.merged(),
            unpremultiply: unpremul.merged(),
            convert_iphone_to_rgb: iphone.merged(),
        };
        {
            let mut ctx = super::Context::from_memory(&data[i..]);
            load_record(&mut ctx, desired_channels, &opts, cap)
        }
    }

    /// `stbi_load_16_from_memory` (`data` = the same prefix as `load_from_memory_wire`). Record layout:
    /// DESIGN.md §12d's "16-bit loaders" -- `load_from_memory_wire`'s exact header, pixels as `u16` LE pairs
    /// instead of `u8` (twice the byte length for the same `x`/`y`/`n`).
    pub fn load_16_from_memory_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 7 {
            return Ok(err_record());
        }
        let desired_channels = i32::from_le_bytes([data[0], data[1], data[2], data[3]]);
        let opts = super::DecodeOptions {
            flip_vertically: data[4] != 0,
            unpremultiply: data[5] != 0,
            convert_iphone_to_rgb: data[6] != 0,
        };
        let mut ctx = super::Context::from_memory(&data[7..]);
        load16_record(&mut ctx, desired_channels, &opts, cap)
    }

    /// Shared body for `load_16_from_memory_wire`/`load_16_from_callbacks_wire` (DESIGN.md §12d/§12f): `load_record`'s
    /// exact structure, `u16` LE pixel pairs instead of `u8`.
    fn load16_record(ctx: &mut super::Context, desired_channels: i32, opts: &super::DecodeOptions, cap: usize) -> Result<Transformed, super::NotTranslated> {
        if cap < 20 {
            return Ok(err_record());
        }
        let mut x: i32 = SENT;
        let mut y: i32 = SENT;
        let mut comp: i32 = SENT;
        let result = super::load_16(ctx, &mut x, &mut y, &mut comp, desired_channels, opts);
        if let super::Load::Failed(Some(reason)) = &result {
            if *reason == super::NOT_TRANSLATED {
                return Err(super::NotTranslated);
            }
        }

        let mut rec = match try_zeroed::<u8>(cap) {
            Some(b) => b,
            None => return Ok(err_record()),
        };
        {
            let s = rec.as_mut_slice();
            put_i32(s, 4, x);
            put_i32(s, 8, y);
            put_i32(s, 12, comp);
        }
        Ok(match result {
            super::Load::NotPng => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 0);
                put_i32(s, 16, 0);
                Transformed { ret: 20, out: cut(rec, 20) }
            }
            super::Load::Failed(None) => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 16, 0);
                Transformed { ret: 20, out: cut(rec, 20) }
            }
            super::Load::Failed(Some(reason)) => {
                let rb = match render_reason(reason) {
                    Some(b) => b,
                    None => return Ok(err_record()),
                };
                let rbytes = rb.as_slice();
                let need = 24 + rbytes.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 16, 1);
                put_u32(s, 20, rbytes.len() as u32);
                s[24..24 + rbytes.len()].copy_from_slice(rbytes);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
            super::Load::Ok(pixels) => {
                let px = pixels.as_slice();
                let need = 20 + px.len() * 2;
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 2);
                put_i32(s, 16, 0);
                for (i, &sample) in px.iter().enumerate() {
                    let b = sample.to_le_bytes();
                    s[20 + i * 2] = b[0];
                    s[20 + i * 2 + 1] = b[1];
                }
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
        })
    }

    /// `stbi_info_from_memory` (memory-mode hybrid order, DESIGN.md §7a/§12d). `data` = the PNG payload directly
    /// (no prefix: `info` takes no `DecodeOptions`). Record layout: `load_from_memory_wire`'s exact header,
    /// through the reason field -- never a pixels payload (`Load<()>` carries none).
    ///
    /// No hybrid logic on THIS (Rust wire) side: `info`'s own `Load<()>` already is the 3-way split the record
    /// needs (`NotPng`/`Failed`/`Ok`) -- the hybrid order (probe-before-gate, NotPng always a full hand-off to
    /// the real C, Failed shortcut only in memory mode) is the ORACLE's (`adapter.h`'s) own job, classifying
    /// itself into the same 3-way split before calling the real `stbi_info_from_memory`, exactly as
    /// `load_from_memory_wire`'s oracle counterpart already does (§12b's "the C side's load_tag").
    ///
    /// Fopus G7 (corrected): ONE read. `stbi__png_info_raw` (`:5310-5320`) runs the header scan directly, no
    /// `png_test`, no `rewind` -- `load_from_memory_wire` above is the opposite shape (the signature read TWICE,
    /// a `rewind` between the two reads). See `info()`'s own doc comment below for the full wording.
    pub fn info_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        let mut ctx = super::Context::from_memory(data);
        info_record(&mut ctx, cap)
    }

    /// Shared body for `info_wire`/`info_from_callbacks_wire` (DESIGN.md §12b/§12d r2): no hybrid logic here
    /// either, same reasoning as `info_wire`'s own doc comment -- `info`'s `Load<()>` already is the record's
    /// 3-way split.
    fn info_record(ctx: &mut super::Context, cap: usize) -> Result<Transformed, super::NotTranslated> {
        if cap < 20 {
            return Ok(err_record());
        }
        let mut x: i32 = SENT;
        let mut y: i32 = SENT;
        let mut comp: i32 = SENT;
        let result = super::info(ctx, &mut x, &mut y, &mut comp);
        if let super::Load::Failed(Some(reason)) = &result {
            if *reason == super::NOT_TRANSLATED {
                return Err(super::NotTranslated);
            }
        }

        let mut rec = match try_zeroed::<u8>(cap) {
            Some(b) => b,
            None => return Ok(err_record()),
        };
        {
            let s = rec.as_mut_slice();
            put_i32(s, 4, x);
            put_i32(s, 8, y);
            put_i32(s, 12, comp);
        }
        Ok(match result {
            super::Load::NotPng => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 0);
                put_i32(s, 16, 0);
                Transformed { ret: 20, out: cut(rec, 20) }
            }
            super::Load::Failed(None) => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 16, 0);
                Transformed { ret: 20, out: cut(rec, 20) }
            }
            super::Load::Failed(Some(reason)) => {
                let rb = match render_reason(reason) {
                    Some(b) => b,
                    None => return Ok(err_record()),
                };
                let rbytes = rb.as_slice();
                let need = 24 + rbytes.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 16, 1);
                put_u32(s, 20, rbytes.len() as u32);
                s[24..24 + rbytes.len()].copy_from_slice(rbytes);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
            super::Load::Ok(()) => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 2);
                put_i32(s, 16, 0);
                Transformed { ret: 20, out: cut(rec, 20) }
            }
        })
    }

    /// `stbi_is_16_bit_from_memory` (memory-mode hybrid order, DESIGN.md §7a/§12d). `data` = the PNG payload
    /// directly. No `x`/`y`/`comp` (`is_16_bit` takes a bare `&mut Context`): a smaller record of its own --
    /// `out[0..4]` = `load_tag` (`i32` LE, same 0/1/2 convention), `out[4..8]` = `reason_tag` (`i32` LE, same 0/1
    /// convention), `out[8..12+len]` = the reason's length-prefixed bytes when `reason_tag == 1` (12a/12b's own
    /// scheme), and -- only on `Ok`, where `reason_tag` is forced to 0 same as `load_from_memory_wire`'s Ok case
    /// -- one more byte, `0`/`1` for the bool result, placed right after the (empty) reason section.
    ///
    /// Fopus G7 (corrected): same one-read shape as `info_wire` -- `stbi__png_info_raw` directly, no `png_test`,
    /// no `rewind`, never `load`'s two-read shape.
    pub fn is_16_bit_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        let mut ctx = super::Context::from_memory(data);
        is16_record(&mut ctx, cap)
    }

    /// Shared body for `is_16_bit_wire`/`is_16_bit_from_callbacks_wire` (DESIGN.md §12d r2).
    fn is16_record(ctx: &mut super::Context, cap: usize) -> Result<Transformed, super::NotTranslated> {
        if cap < 8 {
            return Ok(err_record());
        }
        let result = super::is_16_bit(ctx);
        if let super::Load::Failed(Some(reason)) = &result {
            if *reason == super::NOT_TRANSLATED {
                return Err(super::NotTranslated);
            }
        }

        let mut rec = match try_zeroed::<u8>(cap) {
            Some(b) => b,
            None => return Ok(err_record()),
        };
        Ok(match result {
            super::Load::NotPng => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 0);
                put_i32(s, 4, 0);
                Transformed { ret: 8, out: cut(rec, 8) }
            }
            super::Load::Failed(None) => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 4, 0);
                Transformed { ret: 8, out: cut(rec, 8) }
            }
            super::Load::Failed(Some(reason)) => {
                let rb = match render_reason(reason) {
                    Some(b) => b,
                    None => return Ok(err_record()),
                };
                let rbytes = rb.as_slice();
                let need = 12 + rbytes.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 4, 1);
                put_u32(s, 8, rbytes.len() as u32);
                s[12..12 + rbytes.len()].copy_from_slice(rbytes);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
            super::Load::Ok(value) => {
                if cap < 9 {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 2);
                put_i32(s, 4, 0);
                s[8] = value as u8;
                Transformed { ret: 9, out: cut(rec, 9) }
            }
        })
    }

    // ---------------------------------------------------------- callback forms (DESIGN.md §12d r2)

    /// `stbi_load_from_callbacks` (`data = [chunk_count: u16 LE][chunk_sizes: u16 LE × chunk_count]
    /// [desired_channels: i32 LE][flip: u8][unpremultiply: u8][iphone: u8][the PNG payload]`, DESIGN.md §12d
    /// r2's read-chunk schedule). Record layout: identical to `load_from_memory_wire` (§12b) -- callbacks have
    /// no position to report, so no `offset` field here (only the FILE* forms get one, §12d r2).
    pub fn load_from_callbacks_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 2 {
            return Ok(err_record());
        }
        let chunk_count = u16::from_le_bytes([data[0], data[1]]) as usize;
        let sched_len = 2 + chunk_count * 2;
        if data.len() < sched_len + 7 {
            return Ok(err_record());
        }
        let f = sched_len;
        let desired_channels = i32::from_le_bytes([data[f], data[f + 1], data[f + 2], data[f + 3]]);
        let opts = super::DecodeOptions {
            flip_vertically: data[f + 4] != 0,
            unpremultiply: data[f + 5] != 0,
            convert_iphone_to_rgb: data[f + 6] != 0,
        };
        let payload = &data[f + 7..];
        let mut src = super::ScheduledSource::new(payload, &data[..sched_len]);
        let mut ctx = super::Context::from_source(&mut src);
        load_record(&mut ctx, desired_channels, &opts, cap)
    }

    /// `stbi_load_16_from_callbacks` (same data-prefix as `load_from_callbacks_wire`). Record layout: identical
    /// to `load_16_from_memory_wire` (`u16` LE pixel pairs) -- no `offset` field, same reasoning as
    /// `load_from_callbacks_wire`.
    pub fn load_16_from_callbacks_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 2 {
            return Ok(err_record());
        }
        let chunk_count = u16::from_le_bytes([data[0], data[1]]) as usize;
        let sched_len = 2 + chunk_count * 2;
        if data.len() < sched_len + 7 {
            return Ok(err_record());
        }
        let f = sched_len;
        let desired_channels = i32::from_le_bytes([data[f], data[f + 1], data[f + 2], data[f + 3]]);
        let opts = super::DecodeOptions {
            flip_vertically: data[f + 4] != 0,
            unpremultiply: data[f + 5] != 0,
            convert_iphone_to_rgb: data[f + 6] != 0,
        };
        let payload = &data[f + 7..];
        let mut src = super::ScheduledSource::new(payload, &data[..sched_len]);
        let mut ctx = super::Context::from_source(&mut src);
        load16_record(&mut ctx, desired_channels, &opts, cap)
    }

    /// `stbi_info_from_callbacks` (`data` = the read-chunk schedule, no desired_channels/flags: `info` takes no
    /// `DecodeOptions`). Record layout: identical to `info_wire`.
    pub fn info_from_callbacks_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 2 {
            return Ok(err_record());
        }
        let chunk_count = u16::from_le_bytes([data[0], data[1]]) as usize;
        let sched_len = 2 + chunk_count * 2;
        if data.len() < sched_len {
            return Ok(err_record());
        }
        let payload = &data[sched_len..];
        let mut src = super::ScheduledSource::new(payload, &data[..sched_len]);
        let mut ctx = super::Context::from_source(&mut src);
        info_record(&mut ctx, cap)
    }

    /// `stbi_is_16_bit_from_callbacks` (`data` = the read-chunk schedule, then the payload). Record layout:
    /// identical to `is_16_bit_wire`.
    pub fn is_16_bit_from_callbacks_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 2 {
            return Ok(err_record());
        }
        let chunk_count = u16::from_le_bytes([data[0], data[1]]) as usize;
        let sched_len = 2 + chunk_count * 2;
        if data.len() < sched_len {
            return Ok(err_record());
        }
        let payload = &data[sched_len..];
        let mut src = super::ScheduledSource::new(payload, &data[..sched_len]);
        let mut ctx = super::Context::from_source(&mut src);
        is16_record(&mut ctx, cap)
    }

    // ---------------------------------------------------------- FILE* forms (DESIGN.md §12d r2)

    /// `stbi_load_from_file` (`data = [desired_channels: i32 LE][flip: u8][unpremultiply: u8][iphone: u8]
    /// [the PNG payload]` -- no schedule, a real file has no short-read behavior to synthesize, §12d r2).
    /// Record layout: `load_from_memory_wire`'s header with one new field, `offset: i64 LE` at bytes `16..24`
    /// (the reason/pixels fields that followed `load_from_memory_wire`'s `reason_tag @ 16` all shift down by 8,
    /// DESIGN.md §12d r2's "position on the wire"). `offset` is graded on every outcome (R5), not only `Ok`.
    pub fn load_from_file_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 7 || cap < 28 {
            return Ok(err_record());
        }
        let desired_channels = i32::from_le_bytes([data[0], data[1], data[2], data[3]]);
        let opts = super::DecodeOptions {
            flip_vertically: data[4] != 0,
            unpremultiply: data[5] != 0,
            convert_iphone_to_rgb: data[6] != 0,
        };
        let mut src = super::FileSource::new(&data[7..]);
        let mut x: i32 = SENT;
        let mut y: i32 = SENT;
        let mut comp: i32 = SENT;
        let (result, unconsumed) = {
            let mut ctx = super::Context::from_source(&mut src);
            let result = super::load(&mut ctx, &mut x, &mut y, &mut comp, desired_channels, &opts);
            if let super::Load::Failed(Some(reason)) = &result {
                if *reason == super::NOT_TRANSLATED {
                    return Err(super::NotTranslated);
                }
            }
            (result, ctx.buffered_unconsumed())
            // ctx (and its borrow of src) ends here -- Fopus G1: the stream position is src's own cursor
            // (every read's returned length plus every skip's n, FileSource::consumed() below), not the C's
            // :5567 formula (callback_already_read + (img_buffer - img_buffer_original)) the first version of
            // this function wrongly used -- that formula is BMP's "header bytes read so far", a DIFFERENT
            // purpose: it omits getn's direct reads and skip's io.skip entirely, and after a rewind adds the
            // rewound window's consumed part, not what really happened; wrong on nearly every FILE* PNG whose
            // IDAT crosses the first 128-byte fill, on success and on failure alike (Fopus's worked case: a
            // 300-byte PNG with a 200-byte IDAT, C ftell 253, the old formula's answer 93).
        };
        // On Ok the C ungets the unconsumed buffered bytes (§12d r2's loader asymmetry); on Failed/NotPng it
        // doesn't, and `offset` is still graded (R5).
        let offset = src.consumed() as i64 - if matches!(result, super::Load::Ok(_)) { unconsumed as i64 } else { 0 };

        let mut rec = match try_zeroed::<u8>(cap) {
            Some(b) => b,
            None => return Ok(err_record()),
        };
        {
            let s = rec.as_mut_slice();
            put_i32(s, 4, x);
            put_i32(s, 8, y);
            put_i32(s, 12, comp);
            put_i64(s, 16, offset);
        }
        Ok(match result {
            super::Load::NotPng => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 0);
                put_i32(s, 24, 0);
                Transformed { ret: 28, out: cut(rec, 28) }
            }
            super::Load::Failed(None) => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 24, 0);
                Transformed { ret: 28, out: cut(rec, 28) }
            }
            super::Load::Failed(Some(reason)) => {
                let rb = match render_reason(reason) {
                    Some(b) => b,
                    None => return Ok(err_record()),
                };
                let rbytes = rb.as_slice();
                let need = 32 + rbytes.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 24, 1);
                put_u32(s, 28, rbytes.len() as u32);
                s[32..32 + rbytes.len()].copy_from_slice(rbytes);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
            super::Load::Ok(pixels) => {
                let px = pixels.as_slice();
                let need = 28 + px.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 2);
                put_i32(s, 24, 0);
                s[28..28 + px.len()].copy_from_slice(px);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
        })
    }

    /// `stbi_load_16_from_file` (same data-prefix as `load_from_file_wire`). Record layout: `load_from_file_wire`'s
    /// header (`offset: i64 LE` at `16..24`, reason at `24..`), pixels as `u16` LE pairs from `28` onward instead
    /// of `u8` -- same shift as `load_16_from_memory_wire` over `load_from_memory_wire`, now with the offset field.
    pub fn load_16_from_file_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if data.len() < 7 || cap < 28 {
            return Ok(err_record());
        }
        let desired_channels = i32::from_le_bytes([data[0], data[1], data[2], data[3]]);
        let opts = super::DecodeOptions {
            flip_vertically: data[4] != 0,
            unpremultiply: data[5] != 0,
            convert_iphone_to_rgb: data[6] != 0,
        };
        let mut src = super::FileSource::new(&data[7..]);
        let mut x: i32 = SENT;
        let mut y: i32 = SENT;
        let mut comp: i32 = SENT;
        let (result, unconsumed) = {
            let mut ctx = super::Context::from_source(&mut src);
            let result = super::load_16(&mut ctx, &mut x, &mut y, &mut comp, desired_channels, &opts);
            if let super::Load::Failed(Some(reason)) = &result {
                if *reason == super::NOT_TRANSLATED {
                    return Err(super::NotTranslated);
                }
            }
            (result, ctx.buffered_unconsumed())      // Fopus G1: same fix as load_from_file_wire
        };
        let offset = src.consumed() as i64 - if matches!(result, super::Load::Ok(_)) { unconsumed as i64 } else { 0 };

        let mut rec = match try_zeroed::<u8>(cap) {
            Some(b) => b,
            None => return Ok(err_record()),
        };
        {
            let s = rec.as_mut_slice();
            put_i32(s, 4, x);
            put_i32(s, 8, y);
            put_i32(s, 12, comp);
            put_i64(s, 16, offset);
        }
        Ok(match result {
            super::Load::NotPng => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 0);
                put_i32(s, 24, 0);
                Transformed { ret: 28, out: cut(rec, 28) }
            }
            super::Load::Failed(None) => {
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 24, 0);
                Transformed { ret: 28, out: cut(rec, 28) }
            }
            super::Load::Failed(Some(reason)) => {
                let rb = match render_reason(reason) {
                    Some(b) => b,
                    None => return Ok(err_record()),
                };
                let rbytes = rb.as_slice();
                let need = 32 + rbytes.len();
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 1);
                put_i32(s, 24, 1);
                put_u32(s, 28, rbytes.len() as u32);
                s[32..32 + rbytes.len()].copy_from_slice(rbytes);
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
            super::Load::Ok(pixels) => {
                let px = pixels.as_slice();
                let need = 28 + px.len() * 2;
                if need > cap {
                    return Ok(err_record());
                }
                let s = rec.as_mut_slice();
                put_i32(s, 0, 2);
                put_i32(s, 24, 0);
                for (i, &sample) in px.iter().enumerate() {
                    let b = sample.to_le_bytes();
                    s[28 + i * 2] = b[0];
                    s[28 + i * 2 + 1] = b[1];
                }
                Transformed { ret: need as i32, out: cut(rec, need) }
            }
        })
    }

    /// `stbi_info_from_file` (`data` = the PNG payload directly). Record layout: `info_wire`'s header with
    /// `offset: i64 LE` at `16..24` (same shift as `load_from_file_wire`). Always `0` here: the C restores
    /// position unconditionally (`:7701-7709`/`:7722-7729`), true of the Rust side by construction too (nothing
    /// here moves `src`'s position permanently) -- included anyway so the record's shape doesn't depend on which
    /// function produced it, and graded the same way (DESIGN.md §12d r2 R5: "a probe's offset is always 0 ... by
    /// construction", not assumed to be a fact about the C without saying so).
    pub fn info_from_file_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if cap < 28 {
            return Ok(err_record());
        }
        let mut src = super::FileSource::new(data);
        let mut ctx = super::Context::from_source(&mut src);
        let base = info_record(&mut ctx, cap - 8)?;
        Ok(insert_offset(base, 16, 0))
    }

    /// `stbi_is_16_bit_from_file` (`data` = the PNG payload directly). Record layout: `is_16_bit_wire`'s header
    /// with `offset: i64 LE` inserted right after `reason_tag` (at `8..16`; the reason/value fields that
    /// followed shift down by 8) -- always `0`, same reasoning as `info_from_file_wire`.
    pub fn is_16_bit_from_file_wire(data: &[u8], cap: usize) -> Result<Transformed, super::NotTranslated> {
        if cap < 16 {
            return Ok(err_record());
        }
        let mut src = super::FileSource::new(data);
        let mut ctx = super::Context::from_source(&mut src);
        let base = is16_record(&mut ctx, cap - 8)?;
        Ok(insert_offset(base, 8, 0))
    }

    /// Splices an 8-byte `i64` LE `offset` field into a record built by `info_record`/`is16_record` (which know
    /// nothing about FILE* position -- they're shared with the callback/memory forms), right after byte `at`,
    /// shifting everything from `at` onward down by 8. Used only by the FILE* probe wire functions above, both
    /// of which always pass `offset = 0` (see their own doc comments for why).
    fn insert_offset(r: Transformed, at: usize, offset: i64) -> Transformed {
        if r.ret < 0 {
            return r; // err_record(): no header to splice into
        }
        let total = r.out.len() + 8;
        let mut buf = match try_zeroed::<u8>(total) {
            Some(b) => b,
            None => return err_record(),
        };
        {
            let s = buf.as_mut_slice();
            s[..at].copy_from_slice(&r.out[..at]);
            s[at..at + 8].copy_from_slice(&offset.to_le_bytes());
            s[at + 8..].copy_from_slice(&r.out[at..]);
        }
        Transformed { ret: r.ret + 8, out: buf.into_vec() }
    }
}
// END GIVEN: stbi_fresh alloc + harness wire module

pub use alloc::{
    check_invariant_i, flagged_load_from_memory_wire, info_from_callbacks_wire, info_from_file_wire, info_wire,
    is_16_bit_from_callbacks_wire, is_16_bit_from_file_wire, is_16_bit_wire, load_16_from_callbacks_wire,
    load_16_from_file_wire, load_16_from_memory_wire, load_from_callbacks_wire, load_from_file_wire,
    load_from_memory_wire, try_grow, try_zeroed, zlib_decode_buffer_wire, zlib_decode_guesssize_headerflag_wire,
    zlib_decode_malloc_guesssize_wire, zlib_decode_malloc_wire, zlib_decode_noheader_buffer_wire,
    zlib_decode_noheader_malloc_wire, Buf, NOT_TRANSLATED, RecordedCall, RecordingSource, ReplayMismatch,
    ReplaySource, Transformed,
};

use core::marker::PhantomData;

/// The answer of a function that is not translated yet.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct NotTranslated;

// ---------------------------------------------------------------------------------------------------------- Reason

/// A failure reason (DESIGN.md §4). Mirrors the C's `stbi_failure_reason()`: a short, non-UTF8-guaranteed string,
/// `UnknownChunk` holding the one case that's built at runtime (the chunk's 4 type bytes, read big-endian /
/// stream order, :4617) rather than a literal.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reason {
    Static(&'static str),
    UnknownChunk([u8; 4]),
}

/// zlib's two-way result: `Err(None)` means the C's reason is unchanged (DESIGN.md §4).
pub type Decoded<T> = Result<T, Option<Reason>>;

/// The PNG loaders'/probes' three-way outcome (DESIGN.md §7, §7a). `NotPng` means the signature test itself
/// failed (the hybrid shim must try the C's remaining formats, never the `Failed` shortcut); `Failed` means the
/// signature matched and the PNG body did not decode.
#[derive(Debug)]
pub enum Load<T> {
    NotPng,
    Failed(Option<Reason>),
    Ok(T),
}

// ------------------------------------------------------------------------------------------------- DecodeOptions

/// The C's global/thread-local flip/unpremultiply/iphone flags, pushed into an explicit argument because `no_std`
/// has no thread-locals (DESIGN.md §3). The shim computes this per call from its own set-once-per-flag merge of
/// the plain and `_thread` setters; the core never reads a global.
#[derive(Clone, Copy, Debug, Default)]
pub struct DecodeOptions {
    pub flip_vertically: bool,
    pub unpremultiply: bool,
    pub convert_iphone_to_rgb: bool,
}

// ------------------------------------------------------------------------------------------------------- Source

/// A byte source for the callback/FILE* forms, mirroring the C's `stbi_io_callbacks` (DESIGN.md §2). The shim
/// implements this once over the user's real callbacks and once over `FILE*` (`stbi__stdio_read/skip/eof`,
/// :850-868).
pub trait Source {
    /// The C's `io.read`: fill as much of `buf` as available, return the count actually read (0 at EOF).
    fn read(&mut self, buf: &mut [u8]) -> usize;
    /// The C's `io.skip`. The C never calls this with a negative count itself (`:1647-1650` handles negative
    /// skips inside `Context::skip` instead); a `Source` impl need not handle one either.
    fn skip(&mut self, n: i32);
    /// The C's `io.eof`.
    fn eof(&mut self) -> bool;
}

// ------------------------------------------------------------------------------------------------------- Context

const BUFLEN: usize = 128;

/// Mirrors `stbi__context` (:810-824): a 128-byte buffer for the callback/FILE* forms, or a borrowed slice for
/// the memory form — the two modes stay distinct, as the C's own `stbi__start_mem`/`stbi__start_callbacks` are.
/// `pos`/`end` index into whichever backing store is active; `orig_pos`/`orig_end` are the first buffer's window,
/// for `rewind` (DESIGN.md §2, `stbi__rewind` only ever rewinds to the start of the first buffer, :886-893).
pub struct Context<'a> {
    mem: Option<&'a [u8]>,
    buffer_start: [u8; BUFLEN],
    source: Option<&'a mut dyn Source>,
    read_from_callbacks: bool,
    callback_already_read: i32,
    pos: usize,
    end: usize,
    orig_pos: usize,
    orig_end: usize,
    _marker: PhantomData<&'a ()>,
}

impl<'a> Context<'a> {
    /// `stbi__start_mem` (:826-833).
    pub fn from_memory(buf: &'a [u8]) -> Self {
        Context {
            mem: Some(buf),
            buffer_start: [0; BUFLEN],
            source: None,
            read_from_callbacks: false,
            callback_already_read: 0,
            pos: 0,
            end: buf.len(),
            orig_pos: 0,
            orig_end: buf.len(),
            _marker: PhantomData,
        }
    }

    /// `stbi__start_callbacks` (:836-846): fills the buffer with one read before returning.
    pub fn from_source(src: &'a mut dyn Source) -> Self {
        let mut c = Context {
            mem: None,
            buffer_start: [0; BUFLEN],
            source: Some(src),
            read_from_callbacks: true,
            callback_already_read: 0,
            pos: 0,
            end: 0,
            orig_pos: 0,
            orig_end: 0,
            _marker: PhantomData,
        };
        c.refill_buffer();
        c.orig_pos = 0;
        c.orig_end = c.end;
        c
    }

    /// `img_buffer_end - img_buffer` (the FILE* seek-back amount on success, DESIGN.md §7b).
    pub fn buffered_unconsumed(&self) -> usize {
        self.end - self.pos
    }

    fn active_slice(&self, lo: usize, hi: usize) -> &[u8] {
        match self.mem {
            Some(m) => &m[lo..hi],
            None => &self.buffer_start[lo..hi],
        }
    }

    /// `stbi__refill_buffer` (:1597-1612).
    fn refill_buffer(&mut self) {
        let n = {
            let src = self.source.as_deref_mut().expect("refill_buffer: a memory Context has no Source");
            src.read(&mut self.buffer_start[..BUFLEN])
        };
        self.callback_already_read += (self.pos as i64 - self.orig_pos as i64) as i32;
        if n == 0 {
            self.read_from_callbacks = false;
            self.pos = 0;
            self.end = 1;
            self.buffer_start[0] = 0;
        } else {
            self.pos = 0;
            self.end = n;
        }
    }

    /// `stbi__get8` (:1613-1621).
    pub fn get8(&mut self) -> u8 {
        if self.pos < self.end {
            let b = self.active_slice(self.pos, self.pos + 1)[0];
            self.pos += 1;
            return b;
        }
        if self.read_from_callbacks {
            self.refill_buffer();
            let b = self.buffer_start[self.pos];
            self.pos += 1;
            return b;
        }
        0
    }

    /// `stbi__at_eof` (:1623-1634). `self.source.is_some()` mirrors the C's `s->io.read != NULL`: true for the
    /// whole lifetime of a callback-built `Context`, even after `read_from_callbacks` has gone false.
    pub fn at_eof(&mut self) -> bool {
        if let Some(src) = self.source.as_deref_mut() {
            if !src.eof() {
                return false;
            }
            if !self.read_from_callbacks {
                return true;
            }
        }
        self.pos >= self.end
    }

    /// `stbi__skip` (:1638-1654). `n` is `i32` (not `u32`/`usize`) because the C passes a PNG chunk length
    /// (`stbi__uint32`, read big-endian, :5100/:5255) straight into this `int` parameter — a length >= 2^31
    /// becomes negative and must hit the `n < 0` branch below, exactly as the C does.
    pub fn skip(&mut self, n: i32) {
        if n == 0 {
            return;
        }
        if n < 0 {
            self.pos = self.end;
            return;
        }
        let n = n as usize;
        if self.source.is_some() {
            let blen = self.end - self.pos;
            if blen < n {
                self.pos = self.end;
                if let Some(src) = self.source.as_deref_mut() {
                    src.skip((n - blen) as i32);
                }
                return;
            }
        }
        self.pos += n;
    }

    /// `stbi__getn` (:1663-1680).
    pub fn getn(&mut self, buf: &mut [u8]) -> bool {
        let n = buf.len();
        if self.source.is_some() {
            let blen = self.end - self.pos;
            if blen < n {
                buf[..blen].copy_from_slice(self.active_slice(self.pos, self.end));
                let count = self.source.as_deref_mut().unwrap().read(&mut buf[blen..]);
                let res = count == n - blen;
                self.pos = self.end;
                return res;
            }
        }
        if self.pos + n <= self.end {
            buf.copy_from_slice(self.active_slice(self.pos, self.pos + n));
            self.pos += n;
            true
        } else {
            false
        }
    }

    /// `stbi__rewind` (:886-893): only ever back to the start of the first buffer.
    pub fn rewind(&mut self) {
        self.pos = self.orig_pos;
        self.end = self.orig_end;
    }

    /// `stbi__get16be` (:1694-1697).
    pub fn get16be(&mut self) -> i32 {
        let z = self.get8() as i32;
        (z << 8) + self.get8() as i32
    }

    /// `stbi__get32be` (:1704-1708).
    pub fn get32be(&mut self) -> u32 {
        let z = self.get16be() as u32;
        (z << 16) + self.get16be() as u32
    }
}

// --------------------------------------------------------------------------------------------- zlib (DESIGN.md §9)

/// `stbi_zlib_decode_malloc_guesssize`/`_headerflag` (`parse_header` forwarded); `stbi_zlib_decode_malloc`/
/// `_noheader_malloc` are this function called with `initial_size = 16384` (confirmed, :4538, :4571-4575) and
/// `parse_header` true/false. `initial_size < 0` (in-domain, rule r4 §3) is `Err(None)` without allocating,
/// mirroring `malloc((size_t)-1)` failing (DESIGN.md §4a).
pub fn zlib_decode_guesssize(input: &[u8], initial_size: i32, parse_header: bool) -> Decoded<Buf<u8>> {
    if initial_size < 0 {
        return Err(None);
    }
    let buf = match try_zeroed::<u8>(initial_size as usize) {
        Some(b) => b,
        None => return Err(None),
    };
    let mut none: [u8; 0] = [];
    let mut z = Z::new(input, &mut none, Some(buf), true);
    z.parse_zlib(parse_header)?;
    let zout = z.zout;
    let mut out = match z.heap.take() {
        Some(b) => b,
        None => return Err(None),
    };
    if !try_grow(&mut out, zout) {
        return Err(None);
    }
    Ok(out)
}

/// `stbi_zlib_decode_buffer`/`_noheader_buffer`: write at most `output.len()` bytes; `Ok(n)` is the C's `ret >= 0`
/// bytes-written count, `Err` the C's `-1`. Writing past `output` is simply impossible in safe Rust.
pub fn zlib_decode_into(output: &mut [u8], input: &[u8], parse_header: bool) -> Result<usize, Option<Reason>> {
    let mut z = Z::new(input, output, None, false);
    z.parse_zlib(parse_header)?;
    Ok(z.zout)
}

// ------------------------------------------------------------------ test-only Source impls (DESIGN.md §12d r2)

// ------------------------------------------------------------------------------------------ private helpers

fn rs(s: &'static str) -> Option<Reason> {
    Some(Reason::Static(s))
}

type Zr<T> = Result<T, Option<Reason>>;

const ZNSYMS: usize = 288;
const MAX_DIMENSIONS: u32 = 1 << 24;

fn mul2_valid(a: i32, b: i32) -> bool {
    if a < 0 || b < 0 {
        return false;
    }
    if b == 0 {
        return true;
    }
    a <= i32::MAX / b
}

fn add_valid(a: i32, b: i32) -> bool {
    if b < 0 {
        return false;
    }
    a <= i32::MAX - b
}

fn mad2_valid(a: i32, b: i32, add: i32) -> bool {
    mul2_valid(a, b) && add_valid(a.wrapping_mul(b), add)
}

fn mad3_valid(a: i32, b: i32, c: i32, add: i32) -> bool {
    mul2_valid(a, b) && mul2_valid(a.wrapping_mul(b), c) && add_valid(a.wrapping_mul(b).wrapping_mul(c), add)
}

fn mad2_size(a: i32, b: i32, add: i32) -> Option<usize> {
    if mad2_valid(a, b, add) {
        Some(a.wrapping_mul(b).wrapping_add(add) as usize)
    } else {
        None
    }
}

fn mad3_size(a: i32, b: i32, c: i32, add: i32) -> Option<usize> {
    if mad3_valid(a, b, c, add) {
        Some(a.wrapping_mul(b).wrapping_mul(c).wrapping_add(add) as usize)
    } else {
        None
    }
}

// ---- zlib

struct ZHuff {
    fast: [u16; 512],
    firstcode: [u16; 16],
    maxcode: [i32; 17],
    firstsymbol: [u16; 16],
    size: [u8; ZNSYMS],
    value: [u16; ZNSYMS],
}

impl ZHuff {
    fn new() -> Self {
        ZHuff {
            fast: [0; 512],
            firstcode: [0; 16],
            maxcode: [0; 17],
            firstsymbol: [0; 16],
            size: [0; ZNSYMS],
            value: [0; ZNSYMS],
        }
    }
}

fn bitreverse16(n: i32) -> i32 {
    let mut n = n;
    n = ((n & 0xAAAA) >> 1) | ((n & 0x5555) << 1);
    n = ((n & 0xCCCC) >> 2) | ((n & 0x3333) << 2);
    n = ((n & 0xF0F0) >> 4) | ((n & 0x0F0F) << 4);
    n = ((n & 0xFF00) >> 8) | ((n & 0x00FF) << 8);
    n
}

fn bit_reverse(v: i32, bits: i32) -> i32 {
    bitreverse16(v) >> (16 - bits)
}

#[allow(clippy::needless_range_loop)]
fn zbuild_huffman(z: &mut ZHuff, sizelist: &[u8]) -> Zr<()> {
    let mut sizes = [0i32; 17];
    let mut next_code = [0i32; 16];
    z.fast = [0; 512];
    for &s in sizelist.iter() {
        if let Some(c) = sizes.get_mut(s as usize) {
            *c += 1;
        }
    }
    sizes[0] = 0;
    for i in 1..16usize {
        if sizes[i] > (1i32 << i) {
            return Err(rs("bad sizes"));
        }
    }
    let mut code = 0i32;
    let mut k = 0i32;
    for i in 1..16usize {
        next_code[i] = code;
        z.firstcode[i] = code as u16;
        z.firstsymbol[i] = k as u16;
        code += sizes[i];
        if sizes[i] != 0 && code > (1i32 << i) {
            return Err(rs("bad codelengths"));
        }
        z.maxcode[i] = code << (16 - i);
        code <<= 1;
        k += sizes[i];
    }
    z.maxcode[16] = 0x10000;
    for (i, &sv) in sizelist.iter().enumerate() {
        let s = sv as usize;
        if s != 0 && s < 16 {
            let c = next_code[s] - z.firstcode[s] as i32 + z.firstsymbol[s] as i32;
            let fastv = ((s << 9) | i) as u16;
            if c >= 0 && (c as usize) < ZNSYMS {
                z.size[c as usize] = s as u8;
                z.value[c as usize] = i as u16;
            }
            if s <= 9 {
                let mut j = bit_reverse(next_code[s], s as i32);
                while j < 512 {
                    z.fast[j as usize] = fastv;
                    j += 1i32 << s;
                }
            }
            next_code[s] += 1;
        }
    }
    Ok(())
}

const ZLENGTH_BASE: [i32; 31] = [
    3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258, 0, 0,
];
const ZLENGTH_EXTRA: [i32; 31] = [
    0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0, 0, 0,
];
const ZDIST_BASE: [i32; 32] = [
    1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193,
    12289, 16385, 24577, 0, 0,
];
const ZDIST_EXTRA: [i32; 32] = [
    0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13, 0, 0,
];
const LENGTH_DEZIGZAG: [u8; 19] = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15];

struct Z<'a, 'b> {
    input: &'a [u8],
    zpos: usize,
    num_bits: i32,
    hit_zeof_once: bool,
    code_buffer: u32,
    zout: usize,
    fixed: &'b mut [u8],
    heap: Option<Buf<u8>>,
    expandable: bool,
    z_length: ZHuff,
    z_distance: ZHuff,
    z_code: ZHuff,
}

impl<'a, 'b> Z<'a, 'b> {
    fn new(input: &'a [u8], fixed: &'b mut [u8], heap: Option<Buf<u8>>, expandable: bool) -> Self {
        Z {
            input,
            zpos: 0,
            num_bits: 0,
            hit_zeof_once: false,
            code_buffer: 0,
            zout: 0,
            fixed,
            heap,
            expandable,
            z_length: ZHuff::new(),
            z_distance: ZHuff::new(),
            z_code: ZHuff::new(),
        }
    }

    fn zend(&self) -> usize {
        match &self.heap {
            Some(b) => b.len(),
            None => self.fixed.len(),
        }
    }

    fn out(&mut self) -> &mut [u8] {
        match self.heap.as_mut() {
            Some(b) => b.as_mut_slice(),
            None => &mut *self.fixed,
        }
    }

    fn zeof(&self) -> bool {
        self.zpos >= self.input.len()
    }

    fn zget8(&mut self) -> u8 {
        if self.zeof() {
            0
        } else {
            let b = self.input[self.zpos];
            self.zpos += 1;
            b
        }
    }

    fn fill_bits(&mut self) {
        loop {
            if self.code_buffer >= 1u32.wrapping_shl(self.num_bits as u32) {
                self.zpos = self.input.len();
                return;
            }
            let b = self.zget8() as u32;
            self.code_buffer |= b.wrapping_shl(self.num_bits as u32);
            self.num_bits += 8;
            if self.num_bits > 24 {
                break;
            }
        }
    }

    fn zreceive(&mut self, n: i32) -> u32 {
        if self.num_bits < n {
            self.fill_bits();
        }
        let k = self.code_buffer & ((1u32 << n) - 1);
        self.code_buffer >>= n;
        self.num_bits -= n;
        k
    }

    /// `which`: 0 = length table, 1 = distance table, 2 = code-length table.
    fn zhuffman_decode(&mut self, which: u8) -> i32 {
        if self.num_bits < 16 {
            if self.zeof() {
                if !self.hit_zeof_once {
                    self.hit_zeof_once = true;
                    self.num_bits += 16;
                } else {
                    return -1;
                }
            } else {
                self.fill_bits();
            }
        }
        let t = match which {
            0 => &self.z_length,
            1 => &self.z_distance,
            _ => &self.z_code,
        };
        let b = t.fast[(self.code_buffer & 511) as usize];
        if b != 0 {
            let s = (b >> 9) as i32;
            self.code_buffer >>= s;
            self.num_bits -= s;
            return (b & 511) as i32;
        }
        let k = bit_reverse(self.code_buffer as i32, 16);
        let mut s = 10usize;
        loop {
            if s > 16 {
                return -1;
            }
            if k < t.maxcode[s] {
                break;
            }
            s += 1;
        }
        if s >= 16 {
            return -1;
        }
        let b = (k >> (16 - s)) - t.firstcode[s] as i32 + t.firstsymbol[s] as i32;
        if !(0..ZNSYMS as i32).contains(&b) {
            return -1;
        }
        if t.size[b as usize] != s as u8 {
            return -1;
        }
        self.code_buffer >>= s;
        self.num_bits -= s as i32;
        t.value[b as usize] as i32
    }

    fn zexpand(&mut self, zout: usize, n: i32) -> Zr<()> {
        self.zout = zout;
        if !self.expandable {
            return Err(rs("output buffer limit"));
        }
        let cur = zout as u32;
        let mut limit = self.zend() as u32;
        let nn = n as u32;
        if u32::MAX - cur < nn {
            return Err(rs("outofmem"));
        }
        while cur + nn > limit {
            if limit > u32::MAX / 2 || limit == 0 {
                return Err(rs("outofmem"));
            }
            limit *= 2;
        }
        match self.heap.as_mut() {
            Some(b) => {
                b.limit = limit as usize;
                if !try_grow(b, limit as usize) {
                    return Err(rs("outofmem"));
                }
            }
            None => return Err(rs("outofmem")),
        }
        Ok(())
    }

    #[allow(clippy::manual_memcpy, clippy::needless_range_loop)]
    fn parse_huffman_block(&mut self) -> Zr<()> {
        let mut zout = self.zout;
        loop {
            let mut z = self.zhuffman_decode(0);
            if z < 256 {
                if z < 0 {
                    return Err(rs("bad huffman code"));
                }
                if zout >= self.zend() {
                    self.zexpand(zout, 1)?;
                    zout = self.zout;
                }
                self.out()[zout] = z as u8;
                zout += 1;
            } else {
                if z == 256 {
                    self.zout = zout;
                    if self.hit_zeof_once && self.num_bits < 16 {
                        return Err(rs("unexpected end"));
                    }
                    return Ok(());
                }
                if z >= 286 {
                    return Err(rs("bad huffman code"));
                }
                z -= 257;
                let zi = z as usize;
                let mut len = ZLENGTH_BASE[zi];
                if ZLENGTH_EXTRA[zi] != 0 {
                    len += self.zreceive(ZLENGTH_EXTRA[zi]) as i32;
                }
                z = self.zhuffman_decode(1);
                if !(0..30).contains(&z) {
                    return Err(rs("bad huffman code"));
                }
                let zi = z as usize;
                let mut dist = ZDIST_BASE[zi];
                if ZDIST_EXTRA[zi] != 0 {
                    dist += self.zreceive(ZDIST_EXTRA[zi]) as i32;
                }
                if (zout as i64) < dist as i64 {
                    return Err(rs("bad dist"));
                }
                if len as usize > self.zend() - zout {
                    self.zexpand(zout, len)?;
                    zout = self.zout;
                }
                let start = zout - dist as usize;
                let n = len as usize;
                let out = self.out();
                if dist == 1 {
                    let v = out[start];
                    out[zout..zout + n].fill(v);
                } else {
                    for k in 0..n {
                        out[zout + k] = out[start + k];
                    }
                }
                zout += n;
            }
        }
    }

    fn compute_huffman_codes(&mut self) -> Zr<()> {
        let hlit = self.zreceive(5) as usize + 257;
        let hdist = self.zreceive(5) as usize + 1;
        let hclen = self.zreceive(4) as usize + 4;
        let ntot = hlit + hdist;
        let mut codelength_sizes = [0u8; 19];
        for &dz in LENGTH_DEZIGZAG.iter().take(hclen) {
            let s = self.zreceive(3);
            codelength_sizes[dz as usize] = s as u8;
        }
        zbuild_huffman(&mut self.z_code, &codelength_sizes)?;
        let mut lencodes = [0u8; 286 + 32 + 137];
        let mut n = 0usize;
        while n < ntot {
            let c = self.zhuffman_decode(2);
            if !(0..19).contains(&c) {
                return Err(rs("bad codelengths"));
            }
            if c < 16 {
                lencodes[n] = c as u8;
                n += 1;
            } else {
                let mut fill = 0u8;
                let cnt: usize;
                if c == 16 {
                    cnt = self.zreceive(2) as usize + 3;
                    if n == 0 {
                        return Err(rs("bad codelengths"));
                    }
                    fill = lencodes[n - 1];
                } else if c == 17 {
                    cnt = self.zreceive(3) as usize + 3;
                } else {
                    cnt = self.zreceive(7) as usize + 11;
                }
                if ntot - n < cnt {
                    return Err(rs("bad codelengths"));
                }
                lencodes[n..n + cnt].fill(fill);
                n += cnt;
            }
        }
        if n != ntot {
            return Err(rs("bad codelengths"));
        }
        zbuild_huffman(&mut self.z_length, &lencodes[..hlit])?;
        zbuild_huffman(&mut self.z_distance, &lencodes[hlit..hlit + hdist])?;
        Ok(())
    }

    fn parse_uncompressed_block(&mut self) -> Zr<()> {
        let rem = self.num_bits & 7;
        if rem != 0 {
            self.zreceive(rem);
        }
        let mut header = [0u8; 4];
        let mut k = 0usize;
        while self.num_bits > 0 {
            if k < 4 {
                header[k] = (self.code_buffer & 255) as u8;
                k += 1;
            }
            self.code_buffer >>= 8;
            self.num_bits -= 8;
        }
        if self.num_bits < 0 {
            return Err(rs("zlib corrupt"));
        }
        while k < 4 {
            header[k] = self.zget8();
            k += 1;
        }
        let len = header[1] as i32 * 256 + header[0] as i32;
        let nlen = header[3] as i32 * 256 + header[2] as i32;
        if nlen != (len ^ 0xffff) {
            return Err(rs("zlib corrupt"));
        }
        let n = len as usize;
        if self.zpos + n > self.input.len() {
            return Err(rs("read past buffer"));
        }
        if self.zout + n > self.zend() {
            let zo = self.zout;
            self.zexpand(zo, len)?;
        }
        let input = self.input;
        let zo = self.zout;
        let zp = self.zpos;
        self.out()[zo..zo + n].copy_from_slice(&input[zp..zp + n]);
        self.zpos += n;
        self.zout += n;
        Ok(())
    }

    fn parse_zlib_header(&mut self) -> Zr<()> {
        let cmf = self.zget8() as i32;
        let cm = cmf & 15;
        let flg = self.zget8() as i32;
        if self.zeof() {
            return Err(rs("bad zlib header"));
        }
        if (cmf * 256 + flg) % 31 != 0 {
            return Err(rs("bad zlib header"));
        }
        if flg & 32 != 0 {
            return Err(rs("no preset dict"));
        }
        if cm != 8 {
            return Err(rs("bad compression"));
        }
        Ok(())
    }

    fn parse_zlib(&mut self, parse_header: bool) -> Zr<()> {
        if parse_header {
            self.parse_zlib_header()?;
        }
        self.num_bits = 0;
        self.code_buffer = 0;
        self.hit_zeof_once = false;
        loop {
            let fin = self.zreceive(1);
            let typ = self.zreceive(2);
            if typ == 0 {
                self.parse_uncompressed_block()?;
            } else if typ == 3 {
                return Err(None);
            } else {
                if typ == 1 {
                    let mut dl = [0u8; ZNSYMS];
                    for (i, d) in dl.iter_mut().enumerate() {
                        *d = if i < 144 {
                            8
                        } else if i < 256 {
                            9
                        } else if i < 280 {
                            7
                        } else {
                            8
                        };
                    }
                    zbuild_huffman(&mut self.z_length, &dl)?;
                    zbuild_huffman(&mut self.z_distance, &[5u8; 32])?;
                } else {
                    self.compute_huffman_codes()?;
                }
                self.parse_huffman_block()?;
            }
            if fin != 0 {
                break;
            }
        }
        Ok(())
    }
}

// ---- PNG

#[derive(Clone, Copy, PartialEq, Eq)]
enum Scan {
    Header,
    Load,
}

struct Png {
    img_x: u32,
    img_y: u32,
    img_n: i32,
    img_out_n: i32,
    depth: i32,
    out: Option<Buf<u8>>,
}

impl Png {
    fn new() -> Self {
        Png { img_x: 0, img_y: 0, img_n: 0, img_out_n: 0, depth: 0, out: None }
    }
}

enum LErr {
    NotPng,
    Failed(Option<Reason>),
}

const fn png_type(a: u8, b: u8, c: u8, d: u8) -> u32 {
    ((a as u32) << 24) + ((b as u32) << 16) + ((c as u32) << 8) + (d as u32)
}

const T_CGBI: u32 = png_type(b'C', b'g', b'B', b'I');
const T_IHDR: u32 = png_type(b'I', b'H', b'D', b'R');
const T_PLTE: u32 = png_type(b'P', b'L', b'T', b'E');
const T_TRNS: u32 = png_type(b't', b'R', b'N', b'S');
const T_IDAT: u32 = png_type(b'I', b'D', b'A', b'T');
const T_IEND: u32 = png_type(b'I', b'E', b'N', b'D');

const DEPTH_SCALE: [u8; 9] = [0, 0xff, 0x55, 0, 0x11, 0, 0, 0, 0x01];
const FIRST_ROW_FILTER: [u8; 5] = [0, 1, 0, 5, 1];

fn check_png_header(ctx: &mut Context) -> bool {
    const SIG: [u8; 8] = [137, 80, 78, 71, 13, 10, 26, 10];
    for &b in SIG.iter() {
        if ctx.get8() != b {
            return false;
        }
    }
    true
}

fn png_test(ctx: &mut Context) -> bool {
    let r = check_png_header(ctx);
    ctx.rewind();
    r
}

fn paeth(a: i32, b: i32, c: i32) -> i32 {
    let thresh = c * 3 - (a + b);
    let lo = if a < b { a } else { b };
    let hi = if a < b { b } else { a };
    let t0 = if hi <= thresh { lo } else { c };
    if thresh <= lo {
        hi
    } else {
        t0
    }
}

fn alpha_expand8(dest: &mut [u8], src: &[u8], x: usize, img_n: i32) {
    for i in (0..x).rev() {
        if img_n == 1 {
            dest[i * 2 + 1] = 255;
            dest[i * 2] = src[i];
        } else {
            dest[i * 4 + 3] = 255;
            dest[i * 4 + 2] = src[i * 3 + 2];
            dest[i * 4 + 1] = src[i * 3 + 1];
            dest[i * 4] = src[i * 3];
        }
    }
}

fn alpha_expand8_inplace(dest: &mut [u8], x: usize, img_n: i32) {
    for i in (0..x).rev() {
        if img_n == 1 {
            dest[i * 2 + 1] = 255;
            dest[i * 2] = dest[i];
        } else {
            dest[i * 4 + 3] = 255;
            dest[i * 4 + 2] = dest[i * 3 + 2];
            dest[i * 4 + 1] = dest[i * 3 + 1];
            dest[i * 4] = dest[i * 3];
        }
    }
}

#[allow(clippy::too_many_arguments, clippy::needless_range_loop)]
fn create_png_image_raw(z: &mut Png, raw: &[u8], out_n: i32, x: u32, y: u32, depth: i32, color: i32) -> Zr<()> {
    let raw_len = raw.len() as u32;
    let bytes: i32 = if depth == 16 { 2 } else { 1 };
    let stride: u32 = x.wrapping_mul(out_n as u32).wrapping_mul(bytes as u32);
    let img_n = z.img_n;
    let output_bytes = out_n.wrapping_mul(bytes);
    let mut filter_bytes = img_n.wrapping_mul(bytes);
    let mut width = x as i32;

    let sz = match mad3_size(x as i32, y as i32, output_bytes, 0) {
        Some(s) => s,
        None => return Err(rs("outofmem")),
    };
    let mut out_buf = match try_zeroed::<u8>(sz) {
        Some(b) => b,
        None => return Err(rs("outofmem")),
    };

    if !mad3_valid(img_n, x as i32, depth, 7) {
        return Err(rs("too large"));
    }
    let img_width_bytes: u32 = (img_n as u32).wrapping_mul(x).wrapping_mul(depth as u32).wrapping_add(7) >> 3;
    if !mad2_valid(img_width_bytes as i32, y as i32, img_width_bytes as i32) {
        return Err(rs("too large"));
    }
    let img_len: u32 = img_width_bytes.wrapping_add(1).wrapping_mul(y);
    if raw_len < img_len {
        return Err(rs("not enough pixels"));
    }
    let fsz = match mad2_size(img_width_bytes as i32, 2, 0) {
        Some(s) => s,
        None => return Err(rs("outofmem")),
    };
    let mut filter_buf = match try_zeroed::<u8>(fsz) {
        Some(b) => b,
        None => return Err(rs("outofmem")),
    };
    let iwb = img_width_bytes as usize;

    if depth < 8 {
        filter_bytes = 1;
        width = img_width_bytes as i32;
    }
    let fb = filter_bytes as usize;
    let mut rpos = 0usize;

    for j in 0..y {
        let (row0, row1) = filter_buf.as_mut_slice().split_at_mut(iwb);
        let (cur, prior) = if j & 1 == 0 { (row0, row1) } else { (row1, row0) };
        let dest_off = (stride as usize) * (j as usize);
        let nk = ((width.wrapping_mul(filter_bytes)) as usize).min(iwb);
        let mut filter = match raw.get(rpos) {
            Some(&f) => f as usize,
            None => return Err(rs("not enough pixels")),
        };
        rpos += 1;
        if filter > 4 {
            return Err(rs("invalid filter"));
        }
        if j == 0 {
            filter = FIRST_ROW_FILTER[filter] as usize;
        }
        let rw = match raw.get(rpos..rpos + nk) {
            Some(r) => r,
            None => return Err(rs("not enough pixels")),
        };
        match filter {
            0 => {
                cur[..nk].copy_from_slice(rw);
            }
            1 => {
                cur[..fb].copy_from_slice(&rw[..fb]);
                for k in fb..nk {
                    cur[k] = rw[k].wrapping_add(cur[k - fb]);
                }
            }
            2 => {
                for k in 0..nk {
                    cur[k] = rw[k].wrapping_add(prior[k]);
                }
            }
            3 => {
                for k in 0..fb {
                    cur[k] = rw[k].wrapping_add(prior[k] >> 1);
                }
                for k in fb..nk {
                    let s = (prior[k] as i32 + cur[k - fb] as i32) >> 1;
                    cur[k] = rw[k].wrapping_add(s as u8);
                }
            }
            4 => {
                for k in 0..fb {
                    cur[k] = rw[k].wrapping_add(prior[k]);
                }
                for k in fb..nk {
                    let p = paeth(cur[k - fb] as i32, prior[k] as i32, prior[k - fb] as i32);
                    cur[k] = rw[k].wrapping_add(p as u8);
                }
            }
            _ => {
                cur[..fb].copy_from_slice(&rw[..fb]);
                for k in fb..nk {
                    cur[k] = rw[k].wrapping_add(cur[k - fb] >> 1);
                }
            }
        }
        rpos += nk;

        let dest = &mut out_buf.as_mut_slice()[dest_off..dest_off + stride as usize];
        if depth < 8 {
            let scale: u8 = if color == 0 { DEPTH_SCALE[depth as usize] } else { 1 };
            let nsmp = (x as usize) * (img_n as usize);
            let mut inb: u8 = 0;
            let mut ip = 0usize;
            for i in 0..nsmp {
                match depth {
                    4 => {
                        if i & 1 == 0 {
                            inb = cur[ip];
                            ip += 1;
                        }
                        dest[i] = scale.wrapping_mul(inb >> 4);
                        inb <<= 4;
                    }
                    2 => {
                        if i & 3 == 0 {
                            inb = cur[ip];
                            ip += 1;
                        }
                        dest[i] = scale.wrapping_mul(inb >> 6);
                        inb <<= 2;
                    }
                    _ => {
                        if i & 7 == 0 {
                            inb = cur[ip];
                            ip += 1;
                        }
                        dest[i] = scale.wrapping_mul(inb >> 7);
                        inb <<= 1;
                    }
                }
            }
            if img_n != out_n {
                alpha_expand8_inplace(dest, x as usize, img_n);
            }
        } else if depth == 8 {
            if img_n == out_n {
                let n = (x as usize) * (img_n as usize);
                dest[..n].copy_from_slice(&cur[..n]);
            } else {
                alpha_expand8(dest, cur, x as usize, img_n);
            }
        } else if depth == 16 {
            let nsmp = (x as usize) * (img_n as usize);
            if img_n == out_n {
                for i in 0..nsmp {
                    dest[i * 2] = cur[i * 2 + 1];
                    dest[i * 2 + 1] = cur[i * 2];
                }
            } else if img_n == 1 {
                for i in 0..(x as usize) {
                    dest[i * 4] = cur[i * 2 + 1];
                    dest[i * 4 + 1] = cur[i * 2];
                    dest[i * 4 + 2] = 0xff;
                    dest[i * 4 + 3] = 0xff;
                }
            } else {
                for i in 0..(x as usize) {
                    for c in 0..3 {
                        dest[i * 8 + c * 2] = cur[i * 6 + c * 2 + 1];
                        dest[i * 8 + c * 2 + 1] = cur[i * 6 + c * 2];
                    }
                    dest[i * 8 + 6] = 0xff;
                    dest[i * 8 + 7] = 0xff;
                }
            }
        }
    }
    z.out = Some(out_buf);
    Ok(())
}

fn create_png_image(z: &mut Png, data: &[u8], out_n: i32, depth: i32, color: i32, interlaced: bool) -> Zr<()> {
    let bytes: i32 = if depth == 16 { 2 } else { 1 };
    let out_bytes = out_n.wrapping_mul(bytes);
    let img_x = z.img_x;
    let img_y = z.img_y;
    if !interlaced {
        return create_png_image_raw(z, data, out_n, img_x, img_y, depth, color);
    }
    let fsz = match mad3_size(img_x as i32, img_y as i32, out_bytes, 0) {
        Some(s) => s,
        None => return Err(rs("outofmem")),
    };
    let mut fin = match try_zeroed::<u8>(fsz) {
        Some(b) => b,
        None => return Err(rs("outofmem")),
    };
    const XORIG: [i64; 7] = [0, 4, 0, 2, 0, 1, 0];
    const YORIG: [i64; 7] = [0, 0, 4, 0, 2, 0, 1];
    const XSPC: [i64; 7] = [8, 8, 4, 4, 2, 2, 1];
    const YSPC: [i64; 7] = [8, 8, 8, 4, 4, 2, 2];
    let mut off = 0usize;
    for p in 0..7usize {
        let x = (img_x as i64 - XORIG[p] + XSPC[p] - 1) / XSPC[p];
        let y = (img_y as i64 - YORIG[p] + YSPC[p] - 1) / YSPC[p];
        if x != 0 && y != 0 {
            let img_len: u32 = (((z.img_n as u32).wrapping_mul(x as u32).wrapping_mul(depth as u32)).wrapping_add(7) >> 3)
                .wrapping_add(1)
                .wrapping_mul(y as u32);
            let rest = data.get(off..).unwrap_or(&[]);
            create_png_image_raw(z, rest, out_n, x as u32, y as u32, depth, color)?;
            let pass = match z.out.take() {
                Some(b) => b,
                None => return Err(None),
            };
            let ob = out_bytes as usize;
            let ps = pass.as_slice();
            let fs = fin.as_mut_slice();
            for j in 0..y {
                for i in 0..x {
                    let out_y = j * YSPC[p] + YORIG[p];
                    let out_x = i * XSPC[p] + XORIG[p];
                    let d = (out_y as usize * img_x as usize + out_x as usize) * ob;
                    let s = ((j * x + i) as usize) * ob;
                    fs[d..d + ob].copy_from_slice(&ps[s..s + ob]);
                }
            }
            off += img_len as usize;
        }
    }
    z.out = Some(fin);
    Ok(())
}

#[allow(clippy::chunks_exact_to_as_chunks)]
fn compute_transparency(z: &mut Png, tc: &[u8; 3], out_n: i32) {
    let pc = z.img_x.wrapping_mul(z.img_y) as usize;
    let p = match z.out.as_mut() {
        Some(b) => b.as_mut_slice(),
        None => return,
    };
    if out_n == 2 {
        for c in p.chunks_exact_mut(2).take(pc) {
            c[1] = if c[0] == tc[0] { 0 } else { 255 };
        }
    } else {
        for c in p.chunks_exact_mut(4).take(pc) {
            if c[0] == tc[0] && c[1] == tc[1] && c[2] == tc[2] {
                c[3] = 0;
            }
        }
    }
}

#[allow(clippy::chunks_exact_to_as_chunks)]
fn compute_transparency16(z: &mut Png, tc: &[u16; 3], out_n: i32) {
    let pc = z.img_x.wrapping_mul(z.img_y) as usize;
    let p = match z.out.as_mut() {
        Some(b) => b.as_mut_slice(),
        None => return,
    };
    let rd = |c: &[u8], i: usize| u16::from_le_bytes([c[i * 2], c[i * 2 + 1]]);
    if out_n == 2 {
        for c in p.chunks_exact_mut(4).take(pc) {
            let v = if rd(c, 0) == tc[0] { 0u16 } else { 65535u16 };
            let b = v.to_le_bytes();
            c[2] = b[0];
            c[3] = b[1];
        }
    } else {
        for c in p.chunks_exact_mut(8).take(pc) {
            if rd(c, 0) == tc[0] && rd(c, 1) == tc[1] && rd(c, 2) == tc[2] {
                c[6] = 0;
                c[7] = 0;
            }
        }
    }
}

fn expand_png_palette(z: &mut Png, palette: &[u8; 1024], pal_img_n: i32) -> Zr<()> {
    let pixel_count = z.img_x.wrapping_mul(z.img_y);
    let sz = match mad2_size(pixel_count as i32, pal_img_n, 0) {
        Some(s) => s,
        None => return Err(rs("outofmem")),
    };
    let mut p = match try_zeroed::<u8>(sz) {
        Some(b) => b,
        None => return Err(rs("outofmem")),
    };
    {
        let orig = match z.out.as_ref() {
            Some(b) => b.as_slice(),
            None => return Err(None),
        };
        let w = if pal_img_n == 3 { 3usize } else { 4usize };
        for (i, d) in p.as_mut_slice().chunks_exact_mut(w).enumerate().take(pixel_count as usize) {
            let n = orig.get(i).copied().unwrap_or(0) as usize * 4;
            d.copy_from_slice(&palette[n..n + w]);
        }
    }
    z.out = Some(p);
    Ok(())
}

#[allow(clippy::chunks_exact_to_as_chunks)]
fn de_iphone(z: &mut Png, unpremultiply: bool) {
    let pc = z.img_x.wrapping_mul(z.img_y) as usize;
    let out_n = z.img_out_n;
    let p = match z.out.as_mut() {
        Some(b) => b.as_mut_slice(),
        None => return,
    };
    if out_n == 3 {
        for c in p.chunks_exact_mut(3).take(pc) {
            c.swap(0, 2);
        }
    } else if unpremultiply {
        for c in p.chunks_exact_mut(4).take(pc) {
            let a = c[3] as u32;
            let t = c[0];
            if a != 0 {
                let half = a / 2;
                c[0] = ((c[2] as u32 * 255 + half) / a) as u8;
                c[1] = ((c[1] as u32 * 255 + half) / a) as u8;
                c[2] = ((t as u32 * 255 + half) / a) as u8;
            } else {
                c[0] = c[2];
                c[2] = t;
            }
        }
    } else {
        for c in p.chunks_exact_mut(4).take(pc) {
            c.swap(0, 2);
        }
    }
}

#[allow(clippy::needless_range_loop)]
fn parse_png_file(ctx: &mut Context, z: &mut Png, scan: Scan, req_comp: i32, opts: &DecodeOptions) -> Zr<()> {
    let mut palette = [0u8; 1024];
    let mut pal_img_n: i32 = 0;
    let mut has_trans = false;
    let mut tc = [0u8; 3];
    let mut tc16 = [0u16; 3];
    let mut ioff: u32 = 0;
    let mut idata_limit: u32 = 0;
    let mut pal_len: u32 = 0;
    let mut first = true;
    let mut interlace = 0i32;
    let mut color = 0i32;
    let mut is_iphone = false;
    let mut idata: Option<Buf<u8>> = None;

    z.out = None;

    if !check_png_header(ctx) {
        return Err(rs("bad png sig"));
    }

    loop {
        let length = ctx.get32be();
        let ctype = ctx.get32be();
        match ctype {
            T_CGBI => {
                is_iphone = true;
                ctx.skip(length as i32);
            }
            T_IHDR => {
                if !first {
                    return Err(rs("multiple IHDR"));
                }
                first = false;
                if length != 13 {
                    return Err(rs("bad IHDR len"));
                }
                z.img_x = ctx.get32be();
                z.img_y = ctx.get32be();
                if z.img_y > MAX_DIMENSIONS {
                    return Err(rs("too large"));
                }
                if z.img_x > MAX_DIMENSIONS {
                    return Err(rs("too large"));
                }
                z.depth = ctx.get8() as i32;
                if !matches!(z.depth, 1 | 2 | 4 | 8 | 16) {
                    return Err(rs("1/2/4/8/16-bit only"));
                }
                color = ctx.get8() as i32;
                if color > 6 {
                    return Err(rs("bad ctype"));
                }
                if color == 3 && z.depth == 16 {
                    return Err(rs("bad ctype"));
                }
                if color == 3 {
                    pal_img_n = 3;
                } else if color & 1 != 0 {
                    return Err(rs("bad ctype"));
                }
                if ctx.get8() != 0 {
                    return Err(rs("bad comp method"));
                }
                if ctx.get8() != 0 {
                    return Err(rs("bad filter method"));
                }
                interlace = ctx.get8() as i32;
                if interlace > 1 {
                    return Err(rs("bad interlace method"));
                }
                if z.img_x == 0 || z.img_y == 0 {
                    return Err(rs("0-pixel image"));
                }
                if pal_img_n == 0 {
                    z.img_n = (if color & 2 != 0 { 3 } else { 1 }) + (if color & 4 != 0 { 1 } else { 0 });
                    if (1u32 << 30) / z.img_x / (z.img_n as u32) < z.img_y {
                        return Err(rs("too large"));
                    }
                } else {
                    z.img_n = 1;
                    if (1u32 << 30) / z.img_x / 4 < z.img_y {
                        return Err(rs("too large"));
                    }
                }
            }
            T_PLTE => {
                if first {
                    return Err(rs("first not IHDR"));
                }
                if length > 256 * 3 {
                    return Err(rs("invalid PLTE"));
                }
                pal_len = length / 3;
                if pal_len * 3 != length {
                    return Err(rs("invalid PLTE"));
                }
                for i in 0..(pal_len as usize) {
                    palette[i * 4] = ctx.get8();
                    palette[i * 4 + 1] = ctx.get8();
                    palette[i * 4 + 2] = ctx.get8();
                    palette[i * 4 + 3] = 255;
                }
            }
            T_TRNS => {
                if first {
                    return Err(rs("first not IHDR"));
                }
                if idata.is_some() {
                    return Err(rs("tRNS after IDAT"));
                }
                if pal_img_n != 0 {
                    if scan == Scan::Header {
                        z.img_n = 4;
                        return Ok(());
                    }
                    if pal_len == 0 {
                        return Err(rs("tRNS before PLTE"));
                    }
                    if length > pal_len {
                        return Err(rs("bad tRNS len"));
                    }
                    pal_img_n = 4;
                    for i in 0..(length as usize) {
                        palette[i * 4 + 3] = ctx.get8();
                    }
                } else {
                    if z.img_n & 1 == 0 {
                        return Err(rs("tRNS with alpha"));
                    }
                    if length != (z.img_n as u32) * 2 {
                        return Err(rs("bad tRNS len"));
                    }
                    has_trans = true;
                    if scan == Scan::Header {
                        z.img_n += 1;
                        return Ok(());
                    }
                    let nk = (z.img_n as usize).min(3);
                    if z.depth == 16 {
                        for k in 0..nk {
                            tc16[k] = ctx.get16be() as u16;
                        }
                    } else {
                        let sc = DEPTH_SCALE.get(z.depth as usize).copied().unwrap_or(0);
                        for k in 0..nk {
                            tc[k] = ((ctx.get16be() & 255) as u8).wrapping_mul(sc);
                        }
                    }
                }
            }
            T_IDAT => {
                if first {
                    return Err(rs("first not IHDR"));
                }
                if pal_img_n != 0 && pal_len == 0 {
                    return Err(rs("no PLTE"));
                }
                if scan == Scan::Header {
                    if pal_img_n != 0 {
                        z.img_n = pal_img_n;
                    }
                    return Ok(());
                }
                if length > (1u32 << 30) {
                    return Err(rs("IDAT size limit"));
                }
                let sum = ioff.wrapping_add(length);
                if (sum as i32) < (ioff as i32) {
                    return Err(None);
                }
                if sum > idata_limit {
                    if idata_limit == 0 {
                        idata_limit = if length > 4096 { length } else { 4096 };
                    }
                    while sum > idata_limit {
                        idata_limit = idata_limit.wrapping_mul(2);
                        if idata_limit == 0 {
                            return Err(rs("outofmem"));
                        }
                    }
                    match idata.as_mut() {
                        None => match try_zeroed::<u8>(idata_limit as usize) {
                            Some(b) => idata = Some(b),
                            None => return Err(rs("outofmem")),
                        },
                        Some(b) => {
                            b.limit = idata_limit as usize;
                            if !try_grow(b, idata_limit as usize) {
                                return Err(rs("outofmem"));
                            }
                        }
                    }
                }
                let ok = match idata.as_mut() {
                    Some(b) => {
                        let lo = ioff as usize;
                        match b.as_mut_slice().get_mut(lo..lo + length as usize) {
                            Some(t) => ctx.getn(t),
                            None => false,
                        }
                    }
                    None => ctx.getn(&mut []),
                };
                if !ok {
                    return Err(rs("outofdata"));
                }
                ioff = ioff.wrapping_add(length);
            }
            T_IEND => {
                if first {
                    return Err(rs("first not IHDR"));
                }
                if scan != Scan::Load {
                    return Ok(());
                }
                let idata_buf = match idata.take() {
                    Some(b) => b,
                    None => return Err(rs("no IDAT")),
                };
                let bpl = z.img_x.wrapping_mul(z.depth as u32).wrapping_add(7) / 8;
                let raw_len = bpl.wrapping_mul(z.img_y).wrapping_mul(z.img_n as u32).wrapping_add(z.img_y);
                let input = match idata_buf.as_slice().get(..ioff as usize) {
                    Some(s) => s,
                    None => return Err(None),
                };
                let expanded = zlib_decode_guesssize(input, raw_len as i32, !is_iphone)?;
                drop(idata_buf);
                z.img_out_n = if (req_comp == z.img_n + 1 && req_comp != 3 && pal_img_n == 0) || has_trans {
                    z.img_n + 1
                } else {
                    z.img_n
                };
                let out_n = z.img_out_n;
                let depth = z.depth;
                create_png_image(z, expanded.as_slice(), out_n, depth, color, interlace != 0)?;
                if has_trans {
                    if depth == 16 {
                        compute_transparency16(z, &tc16, out_n);
                    } else {
                        compute_transparency(z, &tc, out_n);
                    }
                }
                if is_iphone && opts.convert_iphone_to_rgb && z.img_out_n > 2 {
                    de_iphone(z, opts.unpremultiply);
                }
                if pal_img_n != 0 {
                    z.img_n = pal_img_n;
                    z.img_out_n = pal_img_n;
                    if req_comp >= 3 {
                        z.img_out_n = req_comp;
                    }
                    let pn = z.img_out_n;
                    expand_png_palette(z, &palette, pn)?;
                } else if has_trans {
                    z.img_n += 1;
                }
                drop(expanded);
                ctx.get32be();
                return Ok(());
            }
            _ => {
                if first {
                    return Err(rs("first not IHDR"));
                }
                if ctype & (1 << 29) == 0 {
                    return Err(Some(Reason::UnknownChunk([
                        (ctype >> 24) as u8,
                        (ctype >> 16) as u8,
                        (ctype >> 8) as u8,
                        ctype as u8,
                    ])));
                }
                ctx.skip(length as i32);
            }
        }
        ctx.get32be();
    }
}

#[allow(clippy::needless_range_loop)]
fn convert_format(data: Buf<u8>, img_n: i32, req: i32, x: u32, y: u32, bytes: usize) -> Result<Buf<u8>, Reason> {
    let oom = Reason::Static("outofmem");
    let size = if bytes == 1 {
        match mad3_size(req, x as i32, y as i32, 0) {
            Some(s) => s,
            None => return Err(oom),
        }
    } else {
        (req as usize) * (x as usize) * (y as usize) * 2
    };
    let mut good = match try_zeroed::<u8>(size) {
        Some(b) => b,
        None => return Err(oom),
    };
    if !(1..=4).contains(&img_n) || !(1..=4).contains(&req) {
        return Err(Reason::Static("unsupported"));
    }
    let inn = img_n as usize;
    let outn = req as usize;
    let maxv: u32 = if bytes == 1 { 255 } else { 65535 };
    let src = data.as_slice();
    let dst = good.as_mut_slice();
    for (sp, dp) in src.chunks_exact(inn * bytes).zip(dst.chunks_exact_mut(outn * bytes)) {
        let rd = |c: usize| -> u32 {
            if bytes == 1 {
                sp[c] as u32
            } else {
                u16::from_le_bytes([sp[2 * c], sp[2 * c + 1]]) as u32
            }
        };
        let s0 = rd(0);
        let s1 = if inn > 1 { rd(1) } else { 0 };
        let s2 = if inn > 2 { rd(2) } else { 0 };
        let s3 = if inn > 3 { rd(3) } else { 0 };
        let yv = (s0 * 77 + s1 * 150 + s2 * 29) >> 8;
        let vals: [u32; 4] = match (img_n, req) {
            (1, 2) => [s0, maxv, 0, 0],
            (1, 3) => [s0, s0, s0, 0],
            (1, 4) => [s0, s0, s0, maxv],
            (2, 1) => [s0, 0, 0, 0],
            (2, 3) => [s0, s0, s0, 0],
            (2, 4) => [s0, s0, s0, s1],
            (3, 4) => [s0, s1, s2, maxv],
            (3, 1) => [yv, 0, 0, 0],
            (3, 2) => [yv, maxv, 0, 0],
            (4, 1) => [yv, 0, 0, 0],
            (4, 2) => [yv, s3, 0, 0],
            (4, 3) => [s0, s1, s2, 0],
            _ => return Err(Reason::Static("unsupported")),
        };
        for c in 0..outn {
            if bytes == 1 {
                dp[c] = vals[c] as u8;
            } else {
                let b = (vals[c] as u16).to_le_bytes();
                dp[2 * c] = b[0];
                dp[2 * c + 1] = b[1];
            }
        }
    }
    Ok(good)
}

fn load_common(
    ctx: &mut Context,
    x: &mut i32,
    y: &mut i32,
    comp: &mut i32,
    req: i32,
    opts: &DecodeOptions,
) -> Result<(Buf<u8>, bool), LErr> {
    if !png_test(ctx) {
        return Err(LErr::NotPng);
    }
    if !(0..=4).contains(&req) {
        return Err(LErr::Failed(rs("bad req_comp")));
    }
    let mut p = Png::new();
    if let Err(r) = parse_png_file(ctx, &mut p, Scan::Load, req, opts) {
        return Err(LErr::Failed(r));
    }
    let is16 = p.depth == 16;
    let mut result = match p.out.take() {
        Some(b) => b,
        None => return Err(LErr::Failed(None)),
    };
    if req != 0 && req != p.img_out_n {
        result = match convert_format(result, p.img_out_n, req, p.img_x, p.img_y, if is16 { 2 } else { 1 }) {
            Ok(b) => b,
            Err(r) => return Err(LErr::Failed(Some(r))),
        };
        p.img_out_n = req;
    }
    *x = p.img_x as i32;
    *y = p.img_y as i32;
    *comp = p.img_n;
    Ok((result, is16))
}

fn vertical_flip<T: Copy>(data: &mut [T], w: i32, h: i32, channels: i32) {
    if w < 0 || h < 0 || channels < 0 {
        return;
    }
    let rl = (w as usize) * (channels as usize);
    for row in 0..((h >> 1) as usize) {
        let r0 = row * rl;
        let r1 = (h as usize - row - 1) * rl;
        if r1 + rl > data.len() || r0 + rl > r1 {
            break;
        }
        let (a, b) = data.split_at_mut(r1);
        a[r0..r0 + rl].swap_with_slice(&mut b[..rl]);
    }
}

fn convert_16_to_8(orig: &Buf<u8>, w: i32, h: i32, channels: i32) -> Option<Buf<u8>> {
    let img_len = w.wrapping_mul(h).wrapping_mul(channels);
    if img_len < 0 {
        return None;
    }
    let mut r = try_zeroed::<u8>(img_len as usize)?;
    let o = orig.as_slice();
    for (i, d) in r.as_mut_slice().iter_mut().enumerate() {
        *d = o.get(2 * i + 1).copied().unwrap_or(0);
    }
    Some(r)
}

/// The test's own deterministic callback (DESIGN.md §12d r2): serves `read` from an embedded payload using a
/// chunk-size schedule, each call returning `min(requested, chunk, remaining)` bytes before advancing to the
/// next chunk size. On schedule exhaustion, the LAST chunk size repeats (R8) -- not EOF, since the real driver's
/// own callback never signals EOF before the payload's real end either. A chunk value of 0 means "no limit" for
/// that call (gen_stb's own `CHUNKS` convention). `skip` clamps at the payload end, matching the driver's own
/// callback (`driver.c:264`). Not part of the given, translatable API -- this drives the test, the same way
/// `iso_run_listing`'s `find` payload drives STB.10's isolation test without being part of stbi_fresh itself.
pub struct ScheduledSource<'a> {
    payload: &'a [u8],
    pos: usize,
    chunk_sizes_le: &'a [u8],      // raw bytes: chunk_count (u16 LE) pairs, read directly, no allocation
    chunk_count: usize,
    chunk_idx: usize,
}

impl<'a> ScheduledSource<'a> {
    /// `chunk_sizes_le` is the data-prefix's own `[chunk_count: u16 LE][chunk_sizes: u16 LE × chunk_count]`
    /// (unparsed): read directly here, never copied into an owned buffer (this struct lives outside `mod
    /// alloc`, so it cannot use `Vec` even transiently).
    pub fn new(payload: &'a [u8], chunk_sizes_le: &'a [u8]) -> Self {
        let chunk_count = if chunk_sizes_le.len() >= 2 {
            u16::from_le_bytes([chunk_sizes_le[0], chunk_sizes_le[1]]) as usize
        } else {
            0
        };
        ScheduledSource { payload, pos: 0, chunk_sizes_le, chunk_count, chunk_idx: 0 }
    }

    /// Total bytes consumed so far (every `read`'s returned length plus every `skip`'s `n`, summed) -- the
    /// Rust-side "position" DESIGN.md §12d r2 R5 compares against the C's real `ftell` delta.
    pub fn consumed(&self) -> usize {
        self.pos
    }

    fn next_chunk(&mut self) -> usize {
        if self.chunk_count == 0 {
            return usize::MAX; // no schedule at all: unlimited, same as a chunk value of 0
        }
        let at = self.chunk_idx.min(self.chunk_count - 1);
        let off = 2 + at * 2;
        let c = u16::from_le_bytes([self.chunk_sizes_le[off], self.chunk_sizes_le[off + 1]]) as usize;
        if self.chunk_idx < self.chunk_count - 1 {
            self.chunk_idx += 1;
        }
        if c == 0 {
            usize::MAX
        } else {
            c
        }
    }
}

impl<'a> Source for ScheduledSource<'a> {
    fn read(&mut self, buf: &mut [u8]) -> usize {
        let remaining = self.payload.len() - self.pos;
        let chunk = self.next_chunk();
        let n = buf.len().min(chunk).min(remaining);
        buf[..n].copy_from_slice(&self.payload[self.pos..self.pos + n]);
        self.pos += n;
        n
    }
    fn skip(&mut self, n: i32) {
        if n <= 0 {
            return;
        }
        let remaining = self.payload.len() - self.pos;
        self.pos += (n as usize).min(remaining); // clamp (driver.c:264)
    }
    fn eof(&mut self) -> bool {
        self.pos >= self.payload.len()
    }
}

/// A FILE*-equivalent `Source` (DESIGN.md §12d r2): no chunking (a real `fread` over a plain file only returns
/// short at genuine EOF, DESIGN.md §12d), and `skip` does **not** clamp at the payload end (R5: `fseek`'s own
/// `SEEK_CUR` has no concept of the file's length, so a real `ftell` after a skip past EOF sits at the
/// requested offset, not clamped to it) -- `pos` can legitimately exceed `payload.len()`; `read` after that
/// always returns 0, same as a real file would once truly past its end.
pub struct FileSource<'a> {
    payload: &'a [u8],
    pos: usize,
}

impl<'a> FileSource<'a> {
    pub fn new(payload: &'a [u8]) -> Self {
        FileSource { payload, pos: 0 }
    }

    /// Total bytes consumed so far, same meaning as `ScheduledSource::consumed` (DESIGN.md §12d r2 R5) -- can
    /// legitimately exceed `payload.len()` after a skip past the end (no clamp, this struct's own doc comment).
    pub fn consumed(&self) -> usize {
        self.pos
    }
}

impl<'a> Source for FileSource<'a> {
    fn read(&mut self, buf: &mut [u8]) -> usize {
        if self.pos >= self.payload.len() {
            return 0;
        }
        let remaining = self.payload.len() - self.pos;
        let n = buf.len().min(remaining);
        buf[..n].copy_from_slice(&self.payload[self.pos..self.pos + n]);
        self.pos += n;
        n
    }
    fn skip(&mut self, n: i32) {
        if n <= 0 {
            return;
        }
        self.pos += n as usize; // no clamp (R5)
    }
    fn eof(&mut self) -> bool {
        // Source::eof here is pos >= len, not feof||ferror (R6): no effect on this family, since no PNG/zlib
        // code calls Context::at_eof (the only caller of Source::eof) -- noted, not fixed, per DESIGN.md §12d r2.
        self.pos >= self.payload.len()
    }
}

// ------------------------------------------------------------------------------------------- loaders (DESIGN.md §7)

/// `stbi_load_from_memory`/`_from_callbacks` (through `ctx`), `stbi_load`/`_from_file` (the shim builds `ctx` over
/// the file's bytes or a `Source`). `load_main`'s PNG test is a one-way gate (`:1147`): once the signature
/// matches, `Failed` is final, never a fall-through to another format.
///
/// Fopus G7 (corrected, `REVIEW_stb_sg_family_fixes2_2026-12-17_fopus.md`): the C reads the signature TWICE --
/// `stbi__png_test` (`:5302-5308`, eight `get8`s then `rewind`) decides `NotPng`; the full parse then reads the
/// signature again (`:5091`) and IHDR ONCE. Keep both reads and the `rewind` between them: under a short
/// callback chunk the second read sees the stale first-fill window and must fail with `"bad png sig"` as the C
/// does (`load_from_callbacks_wire`'s own chunk=1/chunk=7 tests, §12d r2 R1). Do **not** add a header-scan probe
/// before the decode -- that would read PLTE/tRNS/ancillary chunks before the `rewind`, and under any chunk size
/// smaller than that header region the stale window then fails the SECOND signature check on PNGs the real C
/// decodes fine (chunk 64 with a 256-entry PLTE, for one). `info`/`is_16_bit` below are the opposite shape: one
/// read, no `png_test`, no `rewind`.
///
/// Fopus G9: `req` (`desired_channels`) outside `0..=4` is reachable by mutation and is fine as-is here -- the
/// real C handles it without the `STBI_ASSERT` at `:1761`/`:1818` ever running, because `stbi__do_png` returns
/// `"bad req_comp"` (`:5266`) first. Keep that check; do not clamp `req` before calling into the PNG decode.
pub fn load(ctx: &mut Context, x: &mut i32, y: &mut i32, comp: &mut i32, req: i32, opts: &DecodeOptions) -> Load<Buf<u8>> {
    let (mut result, is16) = match load_common(ctx, x, y, comp, req, opts) {
        Ok(v) => v,
        Err(LErr::NotPng) => return Load::NotPng,
        Err(LErr::Failed(r)) => return Load::Failed(r),
    };
    if is16 {
        let channels = if req == 0 { *comp } else { req };
        let conv = convert_16_to_8(&result, *x, *y, channels);
        match conv {
            Some(b) => result = b,
            None => return Load::Failed(rs("outofmem")),
        }
    }
    if opts.flip_vertically {
        let channels = if req != 0 { req } else { *comp };
        vertical_flip(result.as_mut_slice(), *x, *y, channels);
    }
    Load::Ok(result)
}

/// The 16-bit loader family. A separate function, not a generic over the sample width: the C has two largely
/// parallel conversion paths (`stbi__convert_format` vs `_16`), not one (DESIGN.md §6).
///
/// Fopus G7/G9: same two notes as `load` above -- signature twice (`png_test`+`rewind`, then the full parse's own
/// re-read), IHDR once, no header-scan probe added; `req` outside `0..=4` stays `stbi__do_png`'s own
/// `"bad req_comp"` check's job, not a clamp here.
pub fn load_16(ctx: &mut Context, x: &mut i32, y: &mut i32, comp: &mut i32, req: i32, opts: &DecodeOptions) -> Load<Buf<u16>> {
    let (result, is16) = match load_common(ctx, x, y, comp, req, opts) {
        Ok(v) => v,
        Err(LErr::NotPng) => return Load::NotPng,
        Err(LErr::Failed(r)) => return Load::Failed(r),
    };
    let channels = if req == 0 { *comp } else { req };
    let mut out16: Buf<u16> = if is16 {
        match try_zeroed::<u16>(result.len() / 2) {
            Some(mut b) => {
                #[allow(clippy::chunks_exact_to_as_chunks)]
                for (d, c) in b.as_mut_slice().iter_mut().zip(result.as_slice().chunks_exact(2)) {
                    *d = u16::from_le_bytes([c[0], c[1]]);
                }
                b
            }
            None => return Load::Failed(rs("outofmem")),
        }
    } else {
        let img_len = (*x).wrapping_mul(*y).wrapping_mul(channels);
        if img_len < 0 || img_len.wrapping_mul(2) < 0 {
            return Load::Failed(rs("outofmem"));
        }
        match try_zeroed::<u16>(img_len as usize) {
            Some(mut b) => {
                let src = result.as_slice();
                for (i, d) in b.as_mut_slice().iter_mut().enumerate() {
                    let v = src.get(i).copied().unwrap_or(0) as u16;
                    *d = (v << 8) + v;
                }
                b
            }
            None => return Load::Failed(rs("outofmem")),
        }
    };
    drop(result);
    if opts.flip_vertically {
        let ch = if req != 0 { req } else { *comp };
        vertical_flip(out16.as_mut_slice(), *x, *y, ch);
    }
    Load::Ok(out16)
}

// -------------------------------------------------------------------------------------------- probes (DESIGN.md §7a)

/// `stbi_info_from_memory`/`_from_callbacks` (through `ctx`). Unlike the loaders, this is NOT the shim's final
/// word on its own: the hybrid sequence (the C's JPEG probe always runs first and sets "no SOI" on PNG-signature
/// bytes; `NotPng` must hand off to the C's full probe chain, never a shortcut) lives in the shim, documented in
/// full in DESIGN.md §7a — this function only ever reports the Rust PNG probe's own result.
///
/// Fopus G7 (corrected): ONE read. `stbi__png_info_raw` (`:5310-5320`) runs the header scan directly; the
/// signature check at `:5091` is both the `NotPng` decision and the start of the scan. No `png_test`, no
/// `rewind` before it -- `load` above is the opposite shape (two reads of the signature, a `rewind` between
/// them): under chunk 1 a valid PNG passes here and fails `load` (the §12d r2 R1 stale-rewind quirk is `load`'s
/// own, not this function's).
pub fn info(ctx: &mut Context, x: &mut i32, y: &mut i32, comp: &mut i32) -> Load<()> {
    let mut p = Png::new();
    match parse_png_file(ctx, &mut p, Scan::Header, 0, &DecodeOptions::default()) {
        Err(r) => {
            ctx.rewind();
            if r == rs("bad png sig") {
                Load::NotPng
            } else {
                Load::Failed(r)
            }
        }
        Ok(()) => {
            *x = p.img_x as i32;
            *y = p.img_y as i32;
            *comp = p.img_n;
            Load::Ok(())
        }
    }
}

/// `stbi_is_16_bit_from_memory`/`_from_callbacks`. Unlike `info`, the C's `stbi__is_16_main` has no JPEG probe and
/// no final "unknown image type" override (:7674-7688) — on `Failed` here, the shim reports this function's own
/// `Reason` as-is (DESIGN.md §7a); on `NotPng`, the shim still hands off to the C's remaining probes (PSD, PNM).
///
/// Fopus G7 (corrected): same one-read shape as `info` above -- `stbi__png_info_raw` directly, no `png_test`,
/// no `rewind`.
pub fn is_16_bit(ctx: &mut Context) -> Load<bool> {
    let mut p = Png::new();
    match parse_png_file(ctx, &mut p, Scan::Header, 0, &DecodeOptions::default()) {
        Err(r) => {
            ctx.rewind();
            if r == rs("bad png sig") {
                Load::NotPng
            } else {
                Load::Failed(r)
            }
        }
        Ok(()) => Load::Ok(p.depth == 16),
    }
}
