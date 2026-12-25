"""Bundle mode, for cJSON (section P; amendment 1; spec/cjson_core_api_meaning.md).

prepare: copy rust/core/src/**.rs out of the bundle without following anything (B9, RD4-10), apply the core rules and
the core-API pin (amendment 1 (2)). build: the layout probe (RD4-6), then BV1's glue crate over the copied core, in the
box, with BV1's fixed environment and profile (RD4-4, RD4-11). probe: which pinned functions the core translates, on
hidden-seed inputs (amendment 1 (3)). link: the hybrid worker, the buyer's C with the claimed symbols weakened, BV1's
staticlib (unclaimed symbols localised), and the engine's driver; the link map must show every claimed symbol from the
staticlib (RD4-2).
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess

from .. import box, runner, rust_items, safe_read, toolchain

ROOT = pathlib.Path(__file__).resolve().parents[2]
DATA = ROOT / "ports" / "bundle" / "cjson"
PATH = toolchain.box_path()      # A1: as engine.PATH (the Rust sysroot's bin first)
CAP_FILE, CAP_TOTAL, CAP_FILES = 1 << 20, 4 << 20, 64      # RD4-10's caps for the copied core (BV1 amendment 2)

# the claimed set's candidates: C function -> the glue's probe bit (ports/bundle/cjson/glue/src/lib.rs)
BITS = {"cJSON_ParseWithLengthOpts": 0, "cJSON_ParseWithLength": 1, "cJSON_ParseWithOpts": 2, "cJSON_Parse": 3,
        "cJSON_GetArraySize": 4, "cJSON_GetArrayItem": 5, "cJSON_GetObjectItem": 6,
        "cJSON_GetObjectItemCaseSensitive": 7, "cJSON_HasObjectItem": 8, "cJSON_GetStringValue": 9,
        "cJSON_GetNumberValue": 10, **{f"cJSON_Is{t}": 11 for t in ("Invalid", "False", "True", "Bool", "Null",
                                                                      "Number", "String", "Array", "Object", "Raw")},
        "cJSON_Version": 12}
PARSE_GROUP = ("cJSON_ParseWithLengthOpts", "cJSON_ParseWithLength", "cJSON_ParseWithOpts", "cJSON_Parse")
ALL = sorted(BITS) + ["cJSON_GetErrorPtr"]


def env(work, extra=None):
    e = {"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "HOME": str(work / "home"),
         "CARGO_HOME": str(work / "cargo_home"), "CARGO_TARGET_DIR": str(work / "target"), "CARGO_NET_OFFLINE": "true",
         "CARGO_INCREMENTAL": "0"}
    e.update(extra or {})
    return e


def boxed(private, work, argv, timeout, tag, extra_env=None, readonly=()):
    (work / "home").mkdir(parents=True, exist_ok=True)
    (work / "cargo_home").mkdir(parents=True, exist_ok=True)
    return runner.run(box.command(private, work, argv, env(work, extra_env), writable=[work], readonly=readonly),
                      timeout, work / f"{tag}.out", work / f"{tag}.err")


def prepare(bundle, work, data=None, label="cjson"):
    """Copy the core's src/**.rs (regular files only) and check it. Returns named FAIL lines (empty: usable)."""
    pin_dir = data or DATA
    work = pathlib.Path(work)
    fails, files, total = [], {}, 0
    try:
        with safe_read.Root(bundle) as r:
            entries = r.walk("rust/core/src")
            if len(entries) > CAP_FILES:
                return [f"FAIL [B9] rust/core/src: over {CAP_FILES} entries"]
            for rel, kind in entries:
                if kind == "a directory":
                    continue
                if kind != "a regular file":
                    fails.append(f"FAIL [B9] {rel}: {kind}; not read")
                    continue
                if not rel.endswith(".rs"):
                    fails.append(f"NOTE [RD4-1] {rel}: not a .rs file; not copied")
                    continue
                data = r.read(rel, CAP_FILE)
                total += len(data)
                if total > CAP_TOTAL:
                    return fails + [f"FAIL [RD4-10] rust/core/src: over {CAP_TOTAL} bytes in all"]
                files[rel[len("rust/core/"):]] = data
    except safe_read.Refused as e:
        return fails + [f"FAIL [B9] {e.path}: {e.kind}"]
    fails = [f for f in fails if f.startswith("FAIL")] + [f for f in fails if not f.startswith("FAIL")]
    try:
        text = {k: v.decode("utf-8") for k, v in files.items()}
    except UnicodeDecodeError as e:
        return fails + [f"FAIL [core rules] a source file is not UTF-8 ({e})"]
    fails += rust_items.rule_breaches(text)
    pin = rust_items.read_pin(pin_dir / "core_api.pin")
    diff = rust_items.pin_check(text.get("src/lib.rs", ""), pin)
    if diff:
        fails.append(f"FAIL core API is not the one BV1 knows ({label}, pin sha256 "
                     f"{hashlib.sha256((pin_dir / 'core_api.pin').read_bytes()).hexdigest()[:16]}): {diff}")
    if any(f.startswith("FAIL") for f in fails):
        return fails
    core = work / "rust" / "core"
    for rel, data in files.items():
        p = core / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    shutil.copyfile(pin_dir / "core_Cargo.toml", core / "Cargo.toml")      # the scaffold's own crate name
    return fails


def check_build_dir(work):
    """RD4-11: no .cargo/config* or rust-toolchain* in the work dir or above it."""
    out = []
    for d in [pathlib.Path(work).resolve(), *pathlib.Path(work).resolve().parents]:
        for n in (".cargo/config", ".cargo/config.toml", "rust-toolchain", "rust-toolchain.toml"):
            if (d / n).exists():
                out.append(f"FAIL [RD4-11] {d / n} would steer the build")
    return out


def layout(work, c_dir, cflags, private):
    """RD4-6: compile and run layout_probe.c against the buyer's header; returns the parsed layout."""
    work = pathlib.Path(work)
    exe = work / "layout_probe"
    from .. import engine
    r = boxed(private, work, [engine._cc(), *engine.C_FLAGS, *cflags, f"-I{c_dir}", str(DATA / "layout_probe.c"), "-o", str(exe)],
              300, "layout_build", readonly=[DATA, c_dir])
    if r["exit"] != 0:
        raise RuntimeError(f"the layout probe did not build ({work / 'layout_build.err'})")
    r = boxed(private, work, [str(exe)], 60, "layout_run")
    lines = (work / "layout_run.out").read_text().split("\n")
    lay = {}
    for line in lines:
        f = line.split()
        if len(f) == 3 and f[0] in ("next", "prev", "child", "type", "valuestring", "valueint", "valuedouble", "string"):
            lay[f[0]] = (int(f[1]), int(f[2]))
        elif f and f[0] == "SIZE" and len(f) == 2:
            lay["SIZE"] = int(f[1])
        elif f and f[0] == "PTR":
            lay["PTR"] = int(f[1])
        elif f and f[0] == "CONST":
            lay["CONST"] = [int(x) for x in f[1:]]
    want = {"next": 8, "prev": 8, "child": 8, "type": 4, "valuestring": 8, "valueint": 4, "valuedouble": 8, "string": 8}
    bad = [k for k, s in want.items() if lay.get(k, (0, -1))[1] != s]
    if bad or lay.get("PTR") != 8:
        raise RuntimeError(f"FAIL [RD4-6] struct cJSON's fields are not the sizes the glue reads: {bad}")
    if lay.get("CONST") != [0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1000]:
        raise RuntimeError(f"FAIL [meaning] the header's type constants differ from the pinned ones: {lay.get('CONST')}")
    return lay


def write_glue(work, lay):
    g = pathlib.Path(work) / "rust" / "glue"
    (g / "src").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DATA / "glue" / "src" / "lib.rs", g / "src" / "lib.rs")
    (g / "src" / "layout.rs").write_text(
        "// written by the engine from layout_probe.c on the buyer's header (RD4-6)\n" +
        "".join(f"pub const OFF_{k.upper()}: usize = {lay[k][0]};\n" for k in
                ("next", "prev", "child", "type", "valuestring", "valueint", "valuedouble", "string")) +
        f"pub const SIZE: usize = {lay['SIZE']};\n")
    shutil.copyfile(DATA / "glue" / "Cargo.toml", g / "Cargo.toml")
    return g


FIXED = "/vmc-build"      # the path every glue build sees its work dir at (RD4-4: the tested build's sha256 must not
                          # depend on where the buyer builds it: cargo hashes path dependencies' paths into its metadata)


def build(work, private, coverage=False, glue="vmc_cjson_glue"):
    """cargo build of BV1's glue over the copied core, in the box, with the work dir bound at /vmc-build. Returns the
    staticlib's path (outside the box)."""
    work = pathlib.Path(work)
    fails = check_build_dir(work)
    if fails:
        raise RuntimeError("; ".join(fails))
    (work / "home").mkdir(parents=True, exist_ok=True)
    (work / "cargo_home").mkdir(parents=True, exist_ok=True)
    tname = "target_cov" if coverage else "target"
    e = {"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "HOME": f"{FIXED}/home",
         "CARGO_HOME": f"{FIXED}/cargo_home", "CARGO_TARGET_DIR": f"{FIXED}/{tname}", "CARGO_NET_OFFLINE": "true",
         "CARGO_INCREMENTAL": "0"}
    if coverage:
        e["RUSTFLAGS"] = "-C instrument-coverage --cfg vmc_cov"      # BV1-I1: the glue's observed-coverage code
    tag = "cargo_cov" if coverage else "cargo"
    argv = ["cargo", "build", "--release", "--offline", "--manifest-path", f"{FIXED}/rust/glue/Cargo.toml"]
    r = runner.run(box.command(private, "/", argv, e, binds=[(work, FIXED)]), 1800, work / f"{tag}.out", work / f"{tag}.err")
    lib = work / tname / "release" / f"lib{glue}.a"
    if r["exit"] != 0 or not lib.exists():
        raise RuntimeError(f"the glue did not build ({work / (tag + '.err')})")
    return lib


def nm_defined(path):
    out = subprocess.run(["nm", "--defined-only", "-g", str(path)], capture_output=True, text=True).stdout
    return {f[2] for f in (l.split() for l in out.splitlines()) if len(f) == 3 and f[1] in "TDBR"}


def c_object(work, c_dir, cflags, private, claimed, src="cJSON.c", asan=False):
    """The buyer's cJSON.c with engine.c_object's no-inline set (the oracle's command line plus only that set), then a
    copy with every claimed symbol weakened, so BV1's staticlib (strong) is what the hybrid calls, from the driver and
    from the C's own internal calls alike. call_check proves the second half."""
    from .. import engine
    o = engine.c_object(work, c_dir, cflags, private, noinline=True, src=src, asan=asan)
    bad = call_check(o, claimed)
    if bad:
        raise RuntimeError("FAIL [RD4-2] in the buyer's C object, calls to claimed functions that bypass their symbol: "
                           + "; ".join(bad[:5]))
    weak = pathlib.Path(work) / f"{pathlib.Path(src).stem}_weak{'_asan' if asan else ''}.o"
    args = [x for s in sorted(claimed) for x in ("--weaken-symbol", s)]
    subprocess.run(["objcopy", *args, str(o), str(weak)], check=True)
    return weak


def call_check(obj, claimed):
    """Every call or jump from one function into a claimed function goes through a relocation against a symbol. A call
    or jump with no relocation whose target lies inside a different function that is claimed (an assembled local
    call, which weakening the symbol cannot redirect) is listed. Branches inside a function's own body are not calls."""
    syms = subprocess.run(["nm", "-S", "--defined-only", str(obj)], capture_output=True, text=True).stdout
    ranges = []
    for line in syms.splitlines():
        f = line.split()
        if len(f) == 4 and f[2] in "Tt":
            ranges.append((int(f[0], 16), int(f[0], 16) + int(f[1], 16), f[3]))
    def owner(addr):
        for lo, hi, name in ranges:
            if lo <= addr < hi:
                return name
        return None
    out = subprocess.run(["objdump", "-dr", "--no-show-raw-insn", str(obj)], capture_output=True, text=True).stdout
    lines = out.splitlines()
    bad, cur = [], None
    for k, line in enumerate(lines):
        h = re.match(r"^[0-9a-f]+ <([A-Za-z_.$][\w.$]*)>:", line)
        if h:
            cur = h.group(1)
            continue
        m = re.match(r"\s*([0-9a-f]+):\s+(call|jmp)\w*\s+([0-9a-f]+)\b", line)
        if not m:
            continue
        nxt = lines[k + 1] if k + 1 < len(lines) else ""
        if re.search(r"R_X86_64_\w+\s", nxt):
            continue      # through a relocation: the linker resolves it to the symbol (the staticlib's, when strong)
        tgt = owner(int(m.group(3), 16))
        if tgt and tgt != cur and tgt in claimed:
            bad.append(f"{cur} -> {tgt}: {line.strip()[:100]}")
    return bad


def claimed_lib(lib, claimed, out, all_syms=None):
    """A copy of the staticlib with every pinned symbol that is not claimed made local, so the buyer's C keeps it."""
    drop = [s for s in (all_syms or ALL) if s not in claimed]
    subprocess.run(["objcopy", *[x for s in drop for x in ("--localize-symbol", s)], str(lib), str(out)], check=True)
    return pathlib.Path(out)


def claimed_from_masks(masks):
    """Amendment 1 (3): a function is unclaimed when its core function answered NotTranslated on any probe call; every
    other function is claimed. GetErrorPtr goes with the parse group; a split parse group is reported (P-G1, A4)."""
    bad = 0
    for m in masks:
        bad |= m & 0xFFFF
    claimed = {f for f, b in BITS.items() if not (bad >> b) & 1}
    parse = [f for f in PARSE_GROUP if f in claimed]
    split = 0 < len(parse) < len(PARSE_GROUP)
    if parse:
        claimed.add("cJSON_GetErrorPtr")
    return claimed, split


def link_map_check(map_text, claimed, lib_name):
    """RD4-2: in the linker's cross-reference table, every claimed symbol is defined by BV1's staticlib."""
    bad = []
    for s in sorted(claimed):
        m = re.search(r"^" + re.escape(s) + r"\s+(\S+)", map_text, re.M)
        if not m or lib_name not in m.group(1):
            bad.append(f"{s} from {m.group(1) if m else 'nowhere'}")
    return bad


# ---- the toy (T-B6; spec/toy_core_api_meaning.md) ----
TOY_DATA = ROOT / "ports" / "bundle" / "toy"
TOY_BITS = {"toy_checksum": 0, "toy_utf8_valid": 1, "toy_rle_encode": 2, "toy_rle_decode": 3}
TOY_ALL = sorted(TOY_BITS)


def write_glue_toy(work):
    g = pathlib.Path(work) / "rust" / "glue"
    (g / "src").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TOY_DATA / "glue" / "src" / "lib.rs", g / "src" / "lib.rs")
    shutil.copyfile(TOY_DATA / "glue" / "Cargo.toml", g / "Cargo.toml")
    return g


def unreached_from_masks(masks):
    """The pinned core functions the probe has not yet reached (neither NotTranslated, bits 0-15, nor an answer, bits
    16-31): amendment 1 (3)'s probe "calls each core function", so the probe goes on until this is empty (or its cap)."""
    seen = 0
    for m in masks:
        seen |= (m & 0xFFFF) | (m >> 16)
    return sorted(f for f, b in BITS.items() if not (seen >> b) & 1)


def toy_claimed_from_masks(masks):
    bad = 0
    for m in masks:
        bad |= m
    return {f for f, b in TOY_BITS.items() if not (bad >> b) & 1}
