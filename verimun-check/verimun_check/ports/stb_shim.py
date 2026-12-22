"""stb_image zlib + PNG, the hybrid shim (DRAFT; texts b r1 and b3 r2): build the port's Rust core behind the shim, in
the box, offline, and give check_stb the port side's objects.

prepare: the pinned core (core/Cargo.toml and core/src/lib.rs only, each checked against core_SHA256SUMS; any other
file, or a link, refused), the shim crate (ports/stb/shim: Cargo.toml, src/lib.rs, Cargo.lock) and nothing else, into
work/port/core and work/shim.
build: cargo build --release --offline --locked of the shim in the box (bwrap, network unshared), the work dir bound
at /vmc-build, and the C half (c_fallback.c, which #includes driver/stb/stb_impl.c: the zero build) compiled with the
C side's own flags. Returns (objects, libs): the C half's object and the shim's staticlib, and the system libraries
the staticlib needs, for engine.build_worker.

Reading boundary (condition 8): only the two pinned core files; nothing else of the pipeline's.
"""
import hashlib
import pathlib
import shutil

from .. import box, engine, runner

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHIM = ROOT / "ports" / "stb" / "shim"
IMPL_DIR = ROOT / "driver" / "stb"
FIXED = "/vmc-build"
CORE_FILES = ("core/Cargo.toml", "core/src/lib.rs")
LIB = "libvmc_stb_shim.a"
C_FLAGS = ("-std=gnu11", "-O2", "-fwrapv", "-ftrivial-auto-var-init=zero")      # check_stb.FLAGS plus the zero build's stack


class ShimError(RuntimeError):
    """The port side could not be prepared or built as pinned."""


GIVEN_BEGIN = "// BEGIN GIVEN: stbi_fresh alloc + harness wire module"
GIVEN_END = "// END GIVEN: stbi_fresh alloc + harness wire module"
GIVEN_SHA256 = "3d593c1ed78944c4d5bfe9cf2ec0ec92534a757042ba19421d1becaac4d1add3"      # the reviewer's pin, 58,017 bytes


def given_region(text):
    """The given region of the core's lib.rs (condition 4), defined as the reviewer gave it: the text split into lines
    with their own newlines; the one line starting GIVEN_BEGIN through the one line starting GIVEN_END, inclusive.
    Returns (first line index, last line index, the region's text). Written here, not imported from the pipeline."""
    lines = text.splitlines(keepends=True)
    b = [i for i, l in enumerate(lines) if l.startswith(GIVEN_BEGIN)]
    e = [i for i, l in enumerate(lines) if l.startswith(GIVEN_END)]
    if len(b) != 1 or len(e) != 1 or e[0] <= b[0]:
        raise ShimError(f"FAIL [stb-port] the given region's markers: {len(b)} BEGIN and {len(e)} END line(s), "
                        "each must occur once, END after BEGIN")
    return b[0], e[0], "".join(lines[b[0]:e[0] + 1])


def given_sha256(text):
    return hashlib.sha256(given_region(text)[2].encode("utf-8")).hexdigest()


def _sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()


def read_sums(path):
    want = {}
    for line in pathlib.Path(path).read_text().splitlines():
        if line.strip():
            h, rel = line.split("  ", 1)
            want[rel] = h
    return want


def prepare(core_root, core_sums, work, log=lambda s: None, mutant_copy=False):
    """core_root holds core/Cargo.toml and core/src/lib.rs (the pinned tarball, unpacked). Returns the sha256 map.
    core_sums None: S-D's mutant copy only, and only with mutant_copy=True (the copy was checked against the sums before
    its diff was applied); the file set and the given region's pin are still checked. Otherwise None is refused."""
    if core_sums is None and not mutant_copy:      # the reviewer's condition on 64b403d: fail closed
        raise ShimError("FAIL [stb-port] no core_SHA256SUMS given: the pinned core's sums are required (only S-D's "
                        "mutant copy is prepared without them)")
    core_root, work = pathlib.Path(core_root), pathlib.Path(work)
    want = read_sums(core_sums) if core_sums is not None else None      # None: S-D's mutant copy (its sums can't match)
    if want is not None and set(want) != set(CORE_FILES):
        raise ShimError(f"FAIL [stb-port] core_SHA256SUMS names {sorted(want)}, not {list(CORE_FILES)}")
    found = sorted(str(p.relative_to(core_root)) for p in core_root.rglob("*") if p.is_file() or p.is_symlink())
    if found != sorted(CORE_FILES):
        raise ShimError(f"FAIL [stb-port] the core's tree holds {found}, not exactly {list(CORE_FILES)}")
    got = {}
    for rel in CORE_FILES:
        p = core_root / rel
        if p.is_symlink() or not p.is_file():
            raise ShimError(f"FAIL [stb-port] {rel}: not a regular file")
        got[rel] = _sha(p)
        if want is not None and got[rel] != want[rel]:
            raise ShimError(f"FAIL [stb-port] {rel}: sha256 {got[rel]}, pinned {want[rel]}")
        q = work / "port" / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, q)
    g = given_sha256((core_root / "core/src/lib.rs").read_text(encoding="utf-8"))
    if g != GIVEN_SHA256:
        raise ShimError(f"FAIL [stb-port] the given region's sha256 is {g}, pinned {GIVEN_SHA256}")
    for rel in ("Cargo.toml", "Cargo.lock", "src/lib.rs"):
        q = work / "shim" / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SHIM / rel, q)
    log(f"the port's core: {', '.join(f'{r} {got[r]}' for r in CORE_FILES)} "
        f"({'matching the pinned sums' if want is not None else 'sums not checked: a mutant copy (S-D)'}); the given region "
        f"{GIVEN_SHA256} (as pinned); the shim crate's Cargo.lock sha256 {_sha(SHIM / 'Cargo.lock')}")
    return got


def clippy(work, private):
    """`cargo clippy --offline --locked -- -D warnings` on the shim crate (the reviewer, 2026-12-18), in the box, over a
    work dir that prepare() filled. Returns None when clean; raises ShimError naming the log otherwise."""
    work = pathlib.Path(work)
    for d in ("home", "cargo_home"):
        (work / d).mkdir(parents=True, exist_ok=True)
    e = {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "HOME": f"{FIXED}/home",
         "CARGO_HOME": f"{FIXED}/cargo_home", "CARGO_TARGET_DIR": f"{FIXED}/target_clippy", "CARGO_NET_OFFLINE": "true",
         "CARGO_INCREMENTAL": "0"}
    argv = ["cargo", "clippy", "--offline", "--locked", "--manifest-path", f"{FIXED}/shim/Cargo.toml", "--", "-D",
            "warnings"]
    r = runner.run(box.command(private, "/", argv, e, binds=[(work, FIXED)]), 1800, work / "clippy.out",
                   work / "clippy.err")
    if r["outcome"] != "returned" or r["exit"] != 0:
        raise ShimError(f"FAIL [stb-port] clippy -D warnings on the shim crate exited {r.get('exit')} ({work / 'clippy.err'})")


SAN_FLAGS = ("-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-DVMC_ASAN")      # check_stb's S-B flags


def build_san(work, c_dir, private):
    """S-B for the shim (the reviewer's order, 2026-12-18): c_fallback.c compiled again with the sanitizer pass's flags,
    beside build()'s staticlib, which is linked uninstrumented (a stable toolchain has no Rust ASan; stated in
    does-not-cover, as libinjection's L-B). Returns the object's path."""
    work = pathlib.Path(work)
    obj = work / "c_fallback_san.o"
    cargv = [engine._cc(), *C_FLAGS, *SAN_FLAGS, f"-I{IMPL_DIR}", f"-I{c_dir}", "-c", str(SHIM / "c_fallback.c"), "-o",
             str(obj)]
    r = runner.run(box.command(private, work, cargv, {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"},
                               writable=[work], readonly=[SHIM, IMPL_DIR, pathlib.Path(c_dir)]),
                   600, work / "c_fallback_san.out", work / "c_fallback_san.err")
    if r["outcome"] != "returned" or r["exit"] != 0 or not obj.exists():
        raise ShimError(f"FAIL [stb-port] the shim's C half did not build for the sanitizer pass ({work / 'c_fallback_san.err'})")
    return obj


def build_cov(work, private):
    """S-C on the real core (plan condition 4): the shim crate and the core it depends on, built with
    -C instrument-coverage in the box, offline and --locked, over the work dir prepare() filled (its own target dir).
    Returns (the staticlib, the core's src dir here, its path in the build, the shim's src dir here, its path)."""
    work = pathlib.Path(work)
    for d in ("home", "cargo_home"):
        (work / d).mkdir(parents=True, exist_ok=True)
    e = {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "HOME": f"{FIXED}/home",
         "CARGO_HOME": f"{FIXED}/cargo_home", "CARGO_TARGET_DIR": f"{FIXED}/target_cov", "CARGO_NET_OFFLINE": "true",
         "CARGO_INCREMENTAL": "0", "RUSTFLAGS": "-C instrument-coverage"}
    argv = ["cargo", "build", "--release", "--offline", "--locked", "--manifest-path", f"{FIXED}/shim/Cargo.toml"]
    r = runner.run(box.command(private, "/", argv, e, binds=[(work, FIXED)]), 1800, work / "cargo_cov.out",
                   work / "cargo_cov.err")
    lib = work / "target_cov" / "release" / LIB
    if r["outcome"] != "returned" or r["exit"] != 0 or not lib.exists():
        raise ShimError(f"FAIL [stb-port] the shim and core did not build with coverage ({work / 'cargo_cov.err'})")
    return lib, work / "port" / "core" / "src", f"{FIXED}/port/core/src", work / "shim" / "src", f"{FIXED}/shim/src"


def build(work, c_dir, private):
    """Returns ([c_fallback.o, libvmc_stb_shim.a], libs): libs is the toolchain's own list for the staticlib, from
    `cargo rustc … -- --print native-static-libs` at this build (the reviewer: never hand-listed)."""
    work = pathlib.Path(work)
    for d in ("home", "cargo_home"):
        (work / d).mkdir(parents=True, exist_ok=True)
    e = {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "HOME": f"{FIXED}/home",
         "CARGO_HOME": f"{FIXED}/cargo_home", "CARGO_TARGET_DIR": f"{FIXED}/target", "CARGO_NET_OFFLINE": "true",
         "CARGO_INCREMENTAL": "0"}
    argv = ["cargo", "rustc", "--release", "--offline", "--locked", "--manifest-path", f"{FIXED}/shim/Cargo.toml",
            "--", "--print", "native-static-libs"]
    r = runner.run(box.command(private, "/", argv, e, binds=[(work, FIXED)]), 1800, work / "cargo.out",
                   work / "cargo.err")
    lib = work / "target" / "release" / LIB
    if r["outcome"] != "returned" or r["exit"] != 0 or not lib.exists():
        raise ShimError(f"FAIL [stb-port] the shim and core did not build ({work / 'cargo.err'})")
    libs = None
    for line in (work / "cargo.err").read_text(errors="replace").splitlines():
        if "native-static-libs:" in line:
            libs = tuple(line.split("native-static-libs:", 1)[1].split())
    if not libs:
        raise ShimError(f"FAIL [stb-port] the build printed no native-static-libs line ({work / 'cargo.err'})")
    obj = work / "c_fallback.o"
    cargv = [engine._cc(), *C_FLAGS, f"-I{IMPL_DIR}", f"-I{c_dir}", "-c", str(SHIM / "c_fallback.c"), "-o", str(obj)]
    r = runner.run(box.command(private, work, cargv, {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"},
                               writable=[work], readonly=[SHIM, IMPL_DIR, pathlib.Path(c_dir)]),
                   600, work / "c_fallback.out", work / "c_fallback.err")
    if r["outcome"] != "returned" or r["exit"] != 0 or not obj.exists():
        raise ShimError(f"FAIL [stb-port] the shim's C half did not build ({work / 'c_fallback.err'})")
    return [obj, lib], libs
