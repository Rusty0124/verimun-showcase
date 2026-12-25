"""Where the check finds its compilers and profile tools (A1: a first run on stock Ubuntu 24.04).

- The Rust toolchain: rustc from the caller's PATH, else ~/.cargo/bin/rustc (rustup's default place). Its sysroot's
  bin holds the real cargo and rustc (not rustup's proxies, which need the hidden home). That bin goes first on the
  box PATH, and the sysroot is bound into every box read-only (box.base_args). Nothing else about the box changes.
- Profile tools that match each compiler. A raw profile can only be read by an llvm-profdata of the LLVM that wrote it.
  "c": the tools of clang's own LLVM major (the buyer's C coverage build). "rust": the tools of rustc's LLVM major
  (the core's coverage build, whose profile runtime is rustc's): rustup's llvm-tools component first, else a system
  tool of the same major.

Nothing here reads bundle content. The caller's environment is read only to find the toolchain, outside any box.
"""
import functools
import glob
import os
import re
import shutil
import subprocess

SYS_PATH = "/usr/bin:/bin"


def _out(argv):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, cwd="/")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _major(text, pat=r"LLVM version (\d+)"):
    m = re.search(pat, text or "")
    return int(m.group(1)) if m else None


def rustc_caller():
    """The rustc the caller would run: on PATH, else in CARGO_HOME/bin or ~/.cargo/bin. None if there is none."""
    p = shutil.which("rustc")
    if p:
        return p
    home = os.environ.get("CARGO_HOME") or os.path.join(os.path.expanduser("~"), ".cargo")
    q = os.path.join(home, "bin", "rustc")
    return q if os.path.isfile(q) and os.access(q, os.X_OK) else None


@functools.lru_cache(maxsize=None)
def rust():
    """{"rustc", "sysroot", "bin", "release", "llvm_major", "host", "tools"} for the caller's Rust toolchain, or None.
    bin: the sysroot's bin (the real cargo and rustc); tools: rustup's llvm-tools dir for the host."""
    rc = rustc_caller()
    if not rc:
        return None
    sysroot = (_out([rc, "--print", "sysroot"]) or "").strip()
    vv = _out([rc, "-vV"]) or ""
    if not sysroot or not os.path.isdir(sysroot):
        return None
    sysroot = os.path.realpath(sysroot)
    f = dict(line.split(": ", 1) for line in vv.splitlines() if ": " in line)
    host = f.get("host", "")
    return {"rustc": rc, "sysroot": sysroot, "bin": os.path.join(sysroot, "bin"), "release": f.get("release"),
            "llvm_major": _major("LLVM version " + f.get("LLVM version", "")), "host": host,
            "tools": os.path.join(sysroot, "lib", "rustlib", host, "bin")}


def box_path():
    """The PATH every box gets: the Rust sysroot's bin first (when it is not /usr/bin), then /usr/bin:/bin."""
    r = rust()
    if r and r["bin"] not in ("/usr/bin", "/bin") and os.path.isfile(os.path.join(r["bin"], "cargo")):
        return f"{r['bin']}:{SYS_PATH}"
    return SYS_PATH


def ro_dirs():
    """The toolchain dirs each box binds read-only: the Rust sysroot, unless /usr already holds it."""
    r = rust()
    if not r or r["sysroot"] == "/usr" or r["sysroot"].startswith("/usr/"):
        return []
    return [r["sysroot"]]


@functools.lru_cache(maxsize=None)
def clang():
    """(path, LLVM major) of the clang the check builds coverage workers with (clang on /usr/bin:/bin), or (None, None)."""
    p = shutil.which("clang", path=SYS_PATH)
    if not p:
        return None, None
    return os.path.realpath(p), _major(_out([p, "--version"]), r"clang version (\d+)")


def rust_runtime_for_port():
    """True when the core's coverage worker must use rustc's profile runtime, not clang's: clang's LLVM major is not
    rustc's. One binary can hold only one profile runtime, and a raw profile is only readable when the runtime and every
    instrumented object come from one LLVM; clang's runtime with rustc's newer counters writes a profile no
    llvm-profdata reads (A1). The driver is then built without clang's instrumentation (only the core's regions are
    measured from that worker), and the runtime comes from the coverage staticlib. When the majors are the same,
    nothing changes."""
    r, (_, c) = rust(), clang()
    return bool(r and r["llvm_major"] and c and c != r["llvm_major"])


def rust_profiler_rlib():
    """rustc's profile runtime (the profiler_builtins rlib in its sysroot), linked into the core's coverage worker when
    rust_runtime_for_port(); None if the toolchain has none."""
    r = rust()
    if not r:
        return None
    libs = sorted(glob.glob(os.path.join(r["sysroot"], "lib", "rustlib", r["host"], "lib", "libprofiler_builtins-*.rlib")))
    return libs[0] if len(libs) == 1 else None


@functools.lru_cache(maxsize=None)
def versions():
    """One line naming the toolchain a check used (outside review L4: the tested build's sha256 depends on it, so it
    is recorded, not pinned): rustc, cargo, clang, and the llvm-profdata of each side, each by its own --version."""
    def first(argv):
        o = _out(argv) if argv[0] else None
        return o.strip().splitlines()[0].strip() if o and o.strip() else "not found"
    r = rust()
    cargo = os.path.join(r["bin"], "cargo") if r else None
    parts = [first([r["rustc"], "-V"]) if r else "rustc not found", first([cargo, "-V"]) if cargo else "cargo not found",
             f"clang: {first([clang()[0], '--version']) if clang()[0] else 'not found'}"]
    for side in ("c", "rust"):
        try:
            p = llvm("llvm-profdata", side)
            v = re.search(r"LLVM version [\w.\-]+", _out([p, "--version"]) or "")
            parts.append(f"llvm-profdata for {side} {v.group(0) if v else 'version unknown'} ({p})")
        except RuntimeError:
            parts.append(f"llvm-profdata for {side} not found")
    return ", ".join(parts)


def tool_major(path):
    return _major(_out([path, "--version"]))


def candidates(name, major, first=()):
    """Where a tool of LLVM `major` may be: `first`, then name-<major>, /usr/lib/llvm-<major>/bin/name, then name."""
    out = [os.path.join(d, name) for d in first] + [f"/usr/lib/llvm-{major}/bin/{name}"]
    return out + [p for p in (shutil.which(n, path=SYS_PATH) for n in (f"{name}-{major}", name)) if p]


@functools.lru_cache(maxsize=None)
def llvm(name, side):
    """The path of llvm tool `name` (llvm-profdata, llvm-cov) whose LLVM major matches the compiler of `side`: "c"
    (clang) or "rust" (rustc). RuntimeError, naming the fix, when there is none."""
    if side == "rust":
        r = rust()
        if not r or not r["llvm_major"]:
            raise RuntimeError(f"{name}: no Rust toolchain found (run tools/preflight.sh)")
        major, first, fix = r["llvm_major"], [r["tools"]], "rustup component add llvm-tools"
    elif side == "c":
        _, major = clang()
        if not major:
            raise RuntimeError(f"{name}: no clang found on {SYS_PATH} (run tools/preflight.sh)")
        first, fix = (), f"sudo apt install llvm-{major}"
    else:
        raise ValueError(side)
    for p in candidates(name, major, first):
        if os.path.isfile(p) and os.access(p, os.X_OK) and tool_major(p) == major:
            return p
    raise RuntimeError(f"no {name} of LLVM {major} (the {'rustc' if side == 'rust' else 'clang'} LLVM); install it: {fix}")
