"""stb_image zlib + PNG, STB.5 (the pre-registration's safe-Rust criterion; the run-of-record script text r2, accepted):
from the pinned core's two files and the shim's own source, in the box where cargo runs.
  - the core: `#![forbid(unsafe_code)]` at crate level in core/src/lib.rs; no include! and no #[path in it;
    core/Cargo.toml has no [dependencies], [build-dependencies] or [dev-dependencies] entry and no `build` key, and the
    pinned tree holds no build.rs (prepare refuses any file but the two);
  - the shim: unsafe only there (the core forbids it), and every `unsafe {` block with a `// SAFETY:` comment on its
    own line or one of the three lines above;
  - clippy -D warnings, offline, in the box: on the core alone and on the shim crate (stb_shim.clippy).
Prints one line, `STB.5 STATIC: PASS|FAIL — …`, after each finding's own line."""
import pathlib
import re

from . import box, engine, runner
from .ports import stb_shim


def core_findings(core_root):
    """FAIL lines for the core's rules (no box)."""
    root = pathlib.Path(core_root)
    lib = (root / "core" / "src" / "lib.rs").read_text(encoding="utf-8")
    toml = (root / "core" / "Cargo.toml").read_text(encoding="utf-8")
    out = []
    if not re.search(r"^#!\[forbid\(unsafe_code\)\]", lib, re.M):
        out.append("the core's lib.rs has no crate-level #![forbid(unsafe_code)]")
    for pat, what in ((r"\binclude!\s*\(", "include!"), (r"#\[\s*path\s*=", "#[path]")):
        if re.search(pat, lib):
            out.append(f"the core's lib.rs uses {what}")
    section = None
    for line in toml.splitlines():
        s = line.strip()
        if s.startswith("["):
            section = s.strip("[]").strip()
            continue
        if not s or s.startswith("#"):
            continue
        if section in ("dependencies", "build-dependencies", "dev-dependencies") or (section or "").startswith(
                ("dependencies.", "build-dependencies.", "dev-dependencies.", "target.")):
            out.append(f"the core's Cargo.toml has a dependency entry: [{section}] {s}")
        if section == "package" and re.match(r"build\s*=", s):
            out.append(f"the core's Cargo.toml sets a build script: {s}")
    files = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() or p.is_symlink())
    if any(f.endswith("build.rs") for f in files):
        out.append("the core's tree holds a build.rs")
    return out


def shim_findings(src):
    """FAIL lines for the shim's unsafe blocks without a SAFETY comment (no box)."""
    lines = pathlib.Path(src).read_text(encoding="utf-8").splitlines()
    out = []
    for i, line in enumerate(lines):
        code = line.split("//", 1)[0]
        if re.search(r"\bunsafe\s*\{", code):
            window = lines[max(0, i - 3):i + 1]
            if not any("// SAFETY:" in w for w in window):
                out.append(f"the shim's lib.rs:{i + 1}: an unsafe block with no // SAFETY: comment")
    return out


def clippy_core(work, private):
    """cargo clippy -D warnings on the core alone (its own manifest), offline, in the box, over prepare()'s tree."""
    work = pathlib.Path(work)
    e = {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "HOME": f"{stb_shim.FIXED}/home",
         "CARGO_HOME": f"{stb_shim.FIXED}/cargo_home", "CARGO_TARGET_DIR": f"{stb_shim.FIXED}/target_clippy_core",
         "CARGO_NET_OFFLINE": "true", "CARGO_INCREMENTAL": "0"}
    for d in ("home", "cargo_home"):
        (work / d).mkdir(parents=True, exist_ok=True)
    argv = ["cargo", "clippy", "--offline", "--manifest-path", f"{stb_shim.FIXED}/port/core/Cargo.toml", "--", "-D",
            "warnings"]
    r = runner.run(box.command(private, "/", argv, e, binds=[(work, stb_shim.FIXED)]), 1800, work / "clippy_core.out",
                   work / "clippy_core.err")
    if r["outcome"] != "returned" or r["exit"] != 0:
        return [f"clippy -D warnings on the core exited {r.get('exit')} ({work / 'clippy_core.err'})"]
    return []


def run(core_root, core_sums, work, log=print):
    """Returns 0 PASS, 1 FAIL."""
    work = pathlib.Path(work).resolve()
    priv = work / "private"
    priv.mkdir(parents=True, exist_ok=True)
    fails = []
    try:
        fails += core_findings(core_root)
        fails += shim_findings(stb_shim.SHIM / "src" / "lib.rs")
        stb_shim.prepare(core_root, core_sums, work / "port", log=log)
        fails += clippy_core(work / "port", priv)
        try:
            stb_shim.clippy(work / "port", priv)
        except stb_shim.ShimError as e:
            fails.append(str(e))
    except (OSError, RuntimeError) as e:
        fails.append(f"not run to the end: {e}")
    for f in fails:
        log(f"FAIL [STB.5] {f}")
    if fails:
        log(f"STB.5 STATIC: FAIL — {len(fails)} finding(s)")
        return 1
    log("STB.5 STATIC: PASS — the core forbids unsafe code, has no dependency, build script, include! or #[path]; every "
        "unsafe block in the shim has a SAFETY comment; clippy -D warnings is clean on the core and the shim")
    return 0
