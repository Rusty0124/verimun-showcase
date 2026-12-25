"""The engine (section P): build the oracle and a port worker from the same driver source, run the same script on
both in BV1's box, and compare the two record files. The comparison step is records.py: it reads two record files
and nothing else.

Slice 2 provides the oracle side and a C-level port for the engine's own tests (a second build of C sources, e.g. the
buyer's C with one planted change). Bundle mode's port comes with slice 3, behind the plug-in interface.
"""
import json
import os
import pathlib
import shutil
import time

from . import box, canary, records, runner, toolchain

HERE = pathlib.Path(__file__).resolve().parent
DRIVER = HERE.parent / "driver" / "cjson" / "driver.c"
TOY_DRIVER = HERE.parent / "driver" / "toy" / "driver.c"
PATH = toolchain.box_path()      # A1: the Rust sysroot's bin (bound read-only) first, then /usr/bin:/bin


def _cc():
    """The buyer's C compiler: VMC_CC from the caller's environment if given (recorded in the report), else cc. One
    compiler builds the oracle's C, the hybrid's C and the driver."""
    want = os.environ.get("VMC_CC") or "cc"
    p = want if os.path.isabs(want) else shutil.which(want, path=PATH)
    if not p or not os.path.exists(p):
        raise RuntimeError(f"no C compiler {want!r} on {PATH}")
    return os.path.realpath(p)


C_FLAGS = ("-std=gnu11", "-O1", "-g")      # the buyer's C, both sides (the buyer's own flags are appended after)
# the hybrid's C object only: no inlining or interprocedural propagation across functions, and every global function
# interposable (-fPIC), so a call to a claimed function inside the buyer's C stays a call through its symbol
NOINLINE = {"gcc": ("-fPIC", "-fsemantic-interposition", "-fno-inline", "-fno-inline-small-functions",
                    "-fno-partial-inlining", "-fno-ipa-cp", "-fno-ipa-icf", "-fno-ipa-sra", "-fno-ipa-pure-const",
                    "-fno-ipa-reference", "-fno-ipa-modref", "-fno-ipa-vrp", "-fno-ipa-bit-cp"),
            "clang": ("-fPIC", "-fsemantic-interposition", "-fno-inline", "-fno-inline-functions")}


def cc_kind(cc):
    import subprocess
    v = subprocess.run([cc, "--version"], capture_output=True, text=True).stdout
    return "clang" if "clang" in v else "gcc"


def c_object_argv(c_dir, cflags, out, noinline, src="cJSON.c"):
    """The one command line that compiles the buyer's C file (oracle and hybrid differ only by the NOINLINE set)."""
    cc = _cc()
    return [cc, *C_FLAGS, *cflags, *(NOINLINE[cc_kind(cc)] if noinline else ()), f"-I{c_dir}", "-c",
            str(pathlib.Path(c_dir) / src), "-o", str(out)]


def c_object(work, c_dir, cflags, private, noinline=False, src="cJSON.c", asan=False):
    work = pathlib.Path(work)
    work.mkdir(parents=True, exist_ok=True)
    stem = pathlib.Path(src).stem
    out = work / (f"{stem}{'_noinline' if noinline else ''}{'_asan' if asan else ''}.o")
    argv = c_object_argv(c_dir, cflags, out, noinline, src)
    if asan:      # the ASan pass's build of the same C (ASan only, as the driver's)
        argv[1:1] = ["-fsanitize=address", "-fno-omit-frame-pointer"]
    r = runner.run(box.command(private, work, argv,
                               {"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"}, writable=[work],
                               readonly=[c_dir]), 600, work / "c_build.out", work / "c_build.err")
    if r["exit"] != 0 or not out.exists():
        raise RuntimeError(f"the buyer's C did not compile ({work / 'c_build.err'})")
    return out


def build_worker(work, side, c_dir, objects, canary_hex, build_sha, private, asan=False, extra_flags=(), driver=None,
                 libs=()):
    """Compile driver.c against the header in c_dir and link it with `objects` (C sources or objects), in the box.
    Returns the worker's path. The canary and the build's sha256 are compiled in (RD4-2). libs: link arguments placed
    after the objects and -lm (the stb shim's staticlib needs its toolchain's native libs there); empty by default,
    so every other caller's argv is unchanged."""
    work = pathlib.Path(work)
    work.mkdir(parents=True, exist_ok=True)
    out = work / f"worker_{side}{'_asan' if asan else ''}"
    flags = [*C_FLAGS, f"-I{c_dir}", f'-DVMC_CANARY="{canary_hex}"', f'-DVMC_BUILD="{build_sha}"',
             f'-DVMC_SIDE="{side}"']
    if asan:
        flags += ["-DVMC_ASAN", "-fsanitize=address", "-fno-omit-frame-pointer"]      # ASan only: UBSan would flag the C's own UB (rule N1)
    driver = pathlib.Path(driver or DRIVER)
    argv = [_cc(), *flags, *extra_flags, str(driver), *[str(o) for o in objects], "-lm", *libs, "-o", str(out)]
    res = runner.run(box.command(private, work, argv, {"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"},
                                 writable=[work], readonly=[driver.parent, c_dir, *{pathlib.Path(o).parent for o in objects}]),
                     600, work / f"build_{side}.out", work / f"build_{side}.err")
    if res["outcome"] != "returned" or res["exit"] != 0 or not out.exists():
        raise RuntimeError(f"the {side} worker did not build ({res}; {work / f'build_{side}.err'})")
    return out


# ---- HF erratum E2: the budget is a deadline (E2.1); a port-side run stops after K consecutive timeouts (E2.2)
STOP_AFTER = 20
DEADLINE = None      # time.monotonic() value, set by the check for its own run; None: no deadline


class BudgetOut(Exception):
    """HF erratum E2.1: the check's budget ran out (a worker run was cut at the deadline, or a step was not started)."""


def set_deadline(t):
    global DEADLINE
    DEADLINE = t


def over():
    return DEADLINE is not None and time.monotonic() >= DEADLINE


def _capped(timeout):
    """E2.1: a worker run's runner timeout is min(its own, the time left to the deadline), at least 1 s."""
    if DEADLINE is None:
        return timeout
    return max(1.0, min(timeout, DEADLINE - time.monotonic()))


def _after(res):
    if res.get("outcome") == "timed out" and over():
        raise BudgetOut("a worker run was cut at the deadline")
    return res


def _stop_env(env, stop_after):
    if stop_after:
        env["VMC_STOP_AFTER"] = str(int(stop_after))
    return env


def run_worker(worker, script, records_out, private, timeouts=None, timeout=3600, asan=False, stop_after=None):
    """Runs one worker over the script in the box; the records go to records_out. stop_after: HF erratum E2.2, set
    only on port-side runs."""
    rd = pathlib.Path(records_out).parent
    argv = [str(worker), str(script), str(records_out)] + ([str(timeouts)] if timeouts else [])
    env = _stop_env({"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"}, stop_after)
    if asan:
        env["ASAN_OPTIONS"] = "detect_leaks=0:abort_on_error=0:halt_on_error=1"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    ro = {pathlib.Path(worker).parent, pathlib.Path(script).parent}
    return _after(runner.run(box.command(private, rd, argv, env, writable=[rd], readonly=sorted(ro - {rd}), asan=asan,
                                         worker=True), _capped(timeout),
                             str(records_out) + ".out", str(records_out) + ".err", stdout_cap=runner.TAIL))


def sha256(path):
    return canary.sha256_file(path)


def timeouts_from(oracle_cases, path):
    """The rule's O1/A3: the port's limit per case is max(10 x the C's time, 1 s)."""
    with open(path, "w") as f:
        for i, e in sorted(oracle_cases.items()):
            us = e.get("us") or 0
            f.write(f"{i} {max(10 * us / 1e6, 1.0):.3f}\n")


def compare(o, p, expected_cases):
    """Per-case verdicts for two loaded record sets. Returns a summary dict."""
    why = records.case_sets(o, p, expected_cases)
    if why:
        return {"inconclusive": why, "verdicts": {}}
    verdicts, cubs = {}, []
    for i in sorted(o):
        verdicts[i] = records.compare_case(o[i], p[i], cub=cubs)
    return {"inconclusive": None, "verdicts": verdicts, "cub": cubs}


# ---- coverage (RD4-7): clang source-based coverage, the same tool for the C and (with rustc) the core ----
def _which(n):
    p = shutil.which(n, path=PATH)
    if not p:
        raise RuntimeError(f"{n} not found on {PATH}")
    return p


def build_coverage_worker(work, side, c_dir, objects, canary_hex, build_sha, private, extra_flags=(), driver=None,
                          rust_runtime=False):
    """A worker built with clang's -fprofile-instr-generate -fcoverage-mapping (its children write their profiles
    before _exit); it is a separate build, used only for coverage, never for the comparison. rust_runtime (A1, the
    core's worker only, toolchain.rust_runtime_for_port): the driver is compiled without clang's instrumentation, so
    the one profile runtime in the binary is rustc's (its profiler_builtins rlib, linked after `objects`)."""
    work = pathlib.Path(work)
    work.mkdir(parents=True, exist_ok=True)
    out = work / f"worker_{side}_cov"
    drv = pathlib.Path(driver) if driver else DRIVER
    rt = []
    if rust_runtime:
        lib = toolchain.rust_profiler_rlib()
        if not lib:
            raise RuntimeError("rustc's profile runtime (profiler_builtins) was not found in its sysroot")
        rt = ["-Wl,-u,__llvm_profile_runtime", lib]      # what clang's driver does for its own runtime: pull in the
                                                          # object that registers the runtime (it reads LLVM_PROFILE_FILE)
    argv = [_which("clang"), "-std=gnu11", "-O1", "-g", f"-I{c_dir}", f'-DVMC_CANARY="{canary_hex}"',
            f'-DVMC_BUILD="{build_sha}"', f'-DVMC_SIDE="{side}"', "-DVMC_COVERAGE",
            *(() if rust_runtime else ("-fprofile-instr-generate", "-fcoverage-mapping")), str(drv), *[str(o) for o in objects], *rt, *extra_flags, "-lm", "-o", str(out)]
    res = runner.run(box.command(private, work, argv, {"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"},
                                 writable=[work], readonly=[drv.parent, c_dir, *{pathlib.Path(o).parent for o in objects}]),
                     600, work / f"build_{side}_cov.out", work / f"build_{side}_cov.err")
    if res["outcome"] != "returned" or res["exit"] != 0 or not out.exists():
        raise RuntimeError(f"the {side} coverage worker did not build ({res})")
    return out


def timeouts_path(script):
    """HF-M3: the per-case timeouts file that goes with a script run by run_coverage (written next to it by the check)."""
    script = pathlib.Path(script)
    return script.with_name(script.stem + "_timeouts.txt")


def run_coverage(worker, script, work, private, extra_env=None, stop_after=None, llvm="c"):
    """Runs the coverage worker; its forked children merge into one profile pool (%m). Returns the merged profdata.
    extra_env: BV1's own names only (VMC_OBSERVE=1: the observed run, BV1-I1). HF-M3: when timeouts_path(script)
    exists, its per-case timeouts are passed to the worker, so a port that loops costs its timeout, not the run's.
    llvm: whose llvm-profdata merges the profiles (A1): "c" for a worker whose profile runtime is clang's, "rust" for
    the core's coverage worker, whose runtime is rustc's."""
    work = pathlib.Path(work)
    prof = work / "prof"
    prof.mkdir(parents=True, exist_ok=True)
    env = {"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "LLVM_PROFILE_FILE": str(prof / "m%4m.profraw"),
           **(extra_env or {})}
    _stop_env(env, stop_after)
    rec = work / "cov_records.jsonl"
    tf = timeouts_path(script)
    res = runner.run(box.command(private, work, [str(worker), str(script), str(rec)] + ([str(tf)] if tf.exists() else []),
                                 env, writable=[work],
                                 readonly=sorted({pathlib.Path(worker).parent, pathlib.Path(script).parent} - {work}),
                                 worker=True),      # HF erratum E1: the record cap
                     _capped(7200), work / "cov.out", work / "cov.err", stdout_cap=runner.TAIL)
    _after(res)
    stop = _stop_line(rec) if stop_after else None
    rec.unlink(missing_ok=True)      # never read on the coverage path; GBs per run (BV1-I1 E3.3's diagnostic)
    if stop:      # HF erratum E2.2: named by the check, as for the graded steps
        raise records.PortStopped(stop)
    raws = sorted(prof.glob("*.profraw"))
    if not raws:
        raise RuntimeError(f"no profile written ({res})")
    return merge_profiles(raws, work, llvm)


def stopped_text(end):
    """HF erratum E2.2's wording, from a stop end line (records.STOP_KEYS)."""
    return (f"the port stopped after {end['stopped']} consecutive timeouts ({end['cases']} cases run, "
            f"{end['timeouts']} timeouts)")


def _stop_line(rec):
    """The coverage run's record is not loaded (it is GBs); only its last line is read for the driver's stop line."""
    try:
        with open(rec, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4096))
            last = f.read().splitlines()[-1:]
        r = json.loads(last[0]) if last else None
    except (OSError, ValueError):
        return None
    if isinstance(r, dict) and set(r) == records.STOP_KEYS and r.get("end") is True:
        return stopped_text(r)
    return None


def merge_profiles(raws, work, llvm="c"):
    """llvm-profdata merge of the raw profiles into work/merged.profdata; on a failure, E3.2's detail. llvm: "c" or
    "rust", the compiler whose LLVM wrote them (A1: toolchain.llvm)."""
    work = pathlib.Path(work)
    merged = work / "merged.profdata"
    r2 = runner.run([toolchain.llvm("llvm-profdata", llvm), "merge", "-sparse", *map(str, raws), "-o", str(merged)], 600,
                    work / "merge.out", work / "merge.err")
    if r2["exit"] != 0:      # BV1-I1 E3.2: the merge's stderr tail and every raw profile, in the error (the work dir goes)
        err = (work / "merge.err").read_text(errors="replace").splitlines() if (work / "merge.err").exists() else []
        raw = "; ".join(f"{p.name} {p.stat().st_size} bytes" for p in raws)
        tail = " | ".join(err[-20:]) or "(no stderr)"
        raise RuntimeError(f"llvm-profdata merge failed ({r2.get('outcome')}, exit {r2.get('exit')}); "
                           f"raw profiles: {raw}; stderr tail: {tail}")
    return merged


def coverage_by_function(worker, profdata, source, work):
    """{function: {"branches": n, "covered": k, "regions": n, "regions_covered": k}} for the functions defined in
    `source`. A branch counts twice (its true and its false side), as llvm-cov reports it."""
    work = pathlib.Path(work)
    out = work / "cov_export.json"
    r = runner.run([toolchain.llvm("llvm-cov", "c"), "export", str(worker), f"-instr-profile={profdata}", str(source)], 600,
                   out, work / "cov_export.err")
    if r["exit"] != 0:
        raise RuntimeError("llvm-cov export failed")
    data = json.loads(out.read_text())
    src = str(pathlib.Path(source).resolve())
    res = {}
    for f in data["data"][0]["functions"]:
        if not any(str(pathlib.Path(x).resolve()) == src for x in f.get("filenames", [])):
            continue
        br = f.get("branches", [])
        cov = sum((b[4] > 0) + (b[5] > 0) for b in br)
        regs = [x for x in f.get("regions", []) if x[-1] == 0]      # kind 0: code regions
        sides = [(f"{b[0]}:{b[1]}", side, n > 0) for b in br for side, n in (("True", b[4]), ("False", b[5]))]
        res[f["name"]] = {"branches": 2 * len(br), "covered": cov, "regions": len(regs),
                          "regions_covered": sum(1 for x in regs if x[4] > 0), "sides": sides}
    return res


# ---- slice 2b: the repeat (RD4-9), the ASan pass on both sides, the allocator contract (O8), the locale run (A1) ----
def repeat_differences(p1, p2):
    """RD4-9: the port runs every case twice; any case whose two runs differ (in any step or outcome) is listed."""
    out = []
    for i in sorted(set(p1) | set(p2)):
        if i not in p1 or i not in p2:
            out.append((i, "missing in one run"))
            continue
        a, b = p1[i], p2[i]
        if a.get("outcome") != b.get("outcome"):
            out.append((i, f"outcome {a.get('outcome')} / {b.get('outcome')}"))
            continue
        v, d = records.compare_case(a, b, "returned", "returned")
        if v != records.SAME:
            out.append((i, d))
    return out


def asan_outcomes(o_asan, p_asan):
    """The ASan pass, both sides under ASan (so the C's own memory errors are not blamed on the port): per case,
    OUT_OF_DOMAIN when the C's ASan run reports, DIFFERENT when only the port's does. Returns {case: (verdict, why)}."""
    out = {}
    for i in sorted(o_asan):
        oc, pc = o_asan[i].get("outcome"), p_asan.get(i, {}).get("outcome", "missing")
        if oc != "returned":
            out[i] = (records.OUT_OF_DOMAIN, f"the C under ASan: {oc}")
        elif pc != "returned":
            out[i] = (records.DIFFERENT, f"the port under ASan: {pc}")
    return out


def o8_script(n=40, seed=0):
    """The allocator contract (rule O8): Print and PrintUnformatted results freed with libc free, under ASan."""
    from . import gen_cjson
    g = gen_cjson.Gen(seed)
    lines = []
    for i in range(n):
        lines += [f"C {i}", "S cJSON_Parse " + g.S(g.value_text(container=True).replace(b"\0", b"")),
                  "S vmc_PrintFreeLibc H0 I0", "S vmc_PrintFreeLibc H0 I1", "S cJSON_CreateString " + g.S(g.bytes_str()),
                  "S vmc_PrintFreeLibc H3 I1", "D"]
    return "\n".join(lines) + "\n"


COMMA_LOCALES = ("de_DE.UTF-8", "de_DE.utf8", "fr_FR.UTF-8", "fr_FR.utf8", "nl_NL.UTF-8", "ru_RU.UTF-8", "it_IT.UTF-8")


def comma_locale():
    """A1: an installed comma-decimal locale for the recorded-only run, or None (then the run is not made, and the
    report says so)."""
    import subprocess
    try:
        have = set(subprocess.run(["locale", "-a"], capture_output=True, text=True, timeout=30).stdout.split())
    except (OSError, subprocess.TimeoutExpired):
        return None
    for c in COMMA_LOCALES:
        if c in have or c.lower() in {h.lower() for h in have}:
            return c
    return None


def run_worker_env(worker, script, records_out, private, extra_env, timeouts=None, timeout=3600, stop_after=None):
    """run_worker with extra names from BV1's fixed list (VMC_LOCALE, ASAN_OPTIONS). stop_after: HF erratum E2.2."""
    rd = pathlib.Path(records_out).parent
    argv = [str(worker), str(script), str(records_out)] + ([str(timeouts)] if timeouts else [])
    env = _stop_env({"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", **extra_env}, stop_after)
    ro = {pathlib.Path(worker).parent, pathlib.Path(script).parent}
    asan = "ASAN_OPTIONS" in extra_env      # HF-M1: an ASan worker runs without RLIMIT_AS (RT7-M1 erratum 1)
    return _after(runner.run(box.command(private, rd, argv, env, writable=[rd], readonly=sorted(ro - {rd}), asan=asan,
                                         worker=True), _capped(timeout),
                             str(records_out) + ".out", str(records_out) + ".err", stdout_cap=runner.TAIL))


def coverage_regions(worker, profdata, src_dir, work, alias=None, llvm="rust"):
    """Region coverage of every source file under src_dir (the copied core, RD4-7): {"regions": n, "covered": k,
    "uncovered": [(file, line, col, end_line, end_col, function)]}, from llvm-cov export. Code regions only. llvm: whose
    llvm-cov reads the profile (A1): "rust", rustc's LLVM, for the core's coverage worker."""
    work = pathlib.Path(work)
    out = work / "cov_core_export.json"
    r = runner.run([toolchain.llvm("llvm-cov", llvm), "export", str(worker), f"-instr-profile={profdata}"], 600, out,
                   work / "cov_core_export.err")
    if r["exit"] != 0:
        raise RuntimeError("llvm-cov export failed")
    data = json.loads(out.read_text())
    base = str(pathlib.Path(src_dir).resolve())
    bases = [base] + ([alias] if alias else [])      # alias: the path the build saw the sources at (a fixed path)
    # a region of generic code appears once per instantiation (and some instantiations are dead copies): a region is
    # covered when any function that maps it counted it
    best, names = {}, {}
    for f in data["data"][0]["functions"]:
        files = f.get("filenames", [])
        for reg in f.get("regions", []):
            if reg[-1] != 0 or reg[5] >= len(files):
                continue
            raw = files[reg[5]]
            hit = next((x for x in bases if raw.startswith(x + "/")), None)
            if hit is None:
                fn = str(pathlib.Path(raw).resolve())
                hit = base if fn.startswith(base + "/") else None
                raw = fn
            if hit is None:
                continue
            key = (raw[len(hit) + 1:], reg[0], reg[1], reg[2], reg[3])
            best[key] = max(best.get(key, 0), reg[4])
            names.setdefault(key, f["name"])
    unc = [(*k, names[k]) for k, v in sorted(best.items()) if v == 0]
    return {"regions": len(best), "covered": len(best) - len(unc), "uncovered": unc,
            "keys": region_keys(unc, src_dir, best, names), "counts": best, "names": names, "src_dir": src_dir}


# BV1-I1 (R3): the profile sections a coverage worker may hold. Counters, saved and restored around a partial call by
# the glue: __llvm_prf_cnts, __llvm_prf_bits. The rest are not changed by a region count: per-function records, names,
# value-profile nodes (indirect-call targets, PGO only: llvm-cov reads none of them), the coverage maps.
PRF_COUNTERS = ("__llvm_prf_cnts", "__llvm_prf_bits")
PRF_NOT_COUNTERS = ("__llvm_prf_data", "__llvm_prf_names", "__llvm_prf_vnds", "__llvm_prf_vns", "__llvm_prf_vtab",
                    "__llvm_prf_vname", "__llvm_covmap", "__llvm_covfun", "__llvm_covdata", "__llvm_covnames",
                    "__llvm_orderfile")


def prf_sections(worker):
    """The worker's ELF sections whose names start __llvm_ (from its section table, llvm-readelf -S): {name: size}."""
    import subprocess
    out = subprocess.run([_which("llvm-readelf"), "-S", "-W", str(worker)], capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"llvm-readelf failed on {worker}")
    secs = {}
    for line in out.stdout.splitlines():
        f = line.replace("[ ", "[").split()
        if len(f) >= 6 and f[0].startswith("[") and f[1].startswith("__llvm_"):
            secs[f[1]] = int(f[5], 16)
    return secs


def core_fn(mangled):
    """The core's own path of a Rust symbol (`Buf::skip_bom`, `parse_string`), demangled by llvm-cxxfilt, with generic
    arguments and the crate name taken off, for the unreachable list."""
    import re
    import subprocess
    d = subprocess.run([_which("llvm-cxxfilt")], input=mangled, capture_output=True, text=True).stdout.strip() or mangled
    d = re.sub(r"::<[^>]*>", "", d)
    d = d.replace("<", "").replace(">", "")
    d = re.sub(r"^[A-Za-z_][A-Za-z0-9_]*_core::", "", d)
    return d.replace("cjson_core::", "").replace("toy_core::", "")


_FN = {}


def _core_fn_cached(m):
    if m not in _FN:
        _FN[m] = core_fn(m)
    return _FN[m]


def region_keys(unc, src_dir, best, names):
    """BV1.16's key for each uncovered region: (the core function, the region's source text, its occurrence among that
    function's regions with the same text, in source order). It survives edits elsewhere in the file, unlike lines."""
    src_dir = pathlib.Path(src_dir)
    texts = {}
    def text(f, l1, c1, l2, c2):
        lines = texts.setdefault(f, (src_dir / f).read_text(errors="replace").split("\n"))
        if l1 == l2:
            return lines[l1 - 1][c1 - 1:c2 - 1]
        return "\n".join([lines[l1 - 1][c1 - 1:]] + lines[l1:l2 - 1] + [lines[l2 - 1][:c2 - 1]])
    # one pass over every region: (normalized text, function) -> its regions in source order, and each region's
    # occurrence index there. Linear; the same keys as the earlier pairwise scan (the reviewer's speed fix, 2026-12-17)
    norm = {}
    def ntext(k):
        if k not in norm:
            norm[k] = " ".join(text(*k).split())
        return norm[k]
    occ, seen = {}, {}
    for k in sorted(best):
        g = (ntext(k), _core_fn_cached(names[k]))
        occ[k] = seen.get(g, 0)
        seen[g] = occ[k] + 1
    keys = []
    for f, l1, c1, l2, c2, fn in unc:
        k = (f, l1, c1, l2, c2)
        t = ntext(k)
        name = _core_fn_cached(fn)
        # the region's own place among the regions with its text and function; 0 if it is not one of them (as before)
        keys.append((name, t, occ[k] if k in best and _core_fn_cached(names[k]) == name else 0))
    return keys


COMPARE = HERE / "compare_proc.py"


def compare_files(o_path, p_path, okeys, pkeys, expected, trace=None, reduction=None):
    """The comparison in its own process (T-B13). trace: a path for `strace -f` of that process (the test's check that
    it opens only the two records and Python's own files, and execs nothing). reduction: a name in
    verimun_check.reduce.REDUCTIONS, applied in that process. Returns compare()'s shape."""
    import subprocess
    import sys
    argv = [sys.executable, "-I", "-B", str(COMPARE), str(o_path), str(p_path), *okeys, *pkeys,
            str(expected) if expected is not None else "-"] + ([reduction] if reduction else [])
    if trace:
        argv = ["strace", "-f", "-qq", "-e", "trace=openat,open,execve", "-o", str(trace), *argv]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=7200)
    if r.returncode != 0:
        return {"inconclusive": f"the comparison process failed ({r.returncode}): {r.stderr[-300:]}", "verdicts": {}, "cub": []}
    out = json.loads(r.stdout)
    out["verdicts"] = {int(k): tuple(v) for k, v in out["verdicts"].items()}
    return out


def static_closures(c_dir, src, cflags, work, private):
    """For each function defined in the buyer's C file: itself plus every static function it can reach by direct calls
    (LLVM IR at -O0 from the same file and flags, so nothing is inlined away), for the C-coverage measure that fits a
    public function whose work is done in static helpers. Returns {function: set of coverage names} where a static
    function's coverage name is "<file>:<name>" (as llvm-cov names it) and a public one's is its name."""
    import re
    work = pathlib.Path(work)
    work.mkdir(parents=True, exist_ok=True)
    ll = work / "closure.ll"
    argv = [_which("clang"), *C_FLAGS, *cflags, "-O0", "-S", "-emit-llvm", f"-I{c_dir}", str(pathlib.Path(c_dir) / src),
            "-o", str(ll)]
    r = runner.run(box.command(private, work, argv, {"PATH": PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"},
                               writable=[work], readonly=[c_dir]), 600, work / "closure.out", work / "closure.err")
    if r["exit"] != 0:
        raise RuntimeError("the call graph could not be built")
    calls, internal, cur = {}, set(), None
    for line in ll.read_text().splitlines():
        m = re.match(r"define ([^@]*)@([\w.$]+)\(", line)
        if m:
            cur = m.group(2)
            calls[cur] = set()
            if "internal" in m.group(1):
                internal.add(cur)
            continue
        if line.startswith("}"):
            cur = None
            continue
        if cur:
            calls[cur] |= set(re.findall(r"call [^@]*@([\w.$]+)\(", line))
    name = lambda f: f"{src}:{f}" if f in internal else f
    out = {}
    for f in calls:
        seen, st = {f}, [f]
        while st:
            for g in calls.get(st.pop(), ()):
                if g in calls and g in internal and g not in seen:
                    seen.add(g)
                    st.append(g)
        out[f] = {name(g) for g in seen}
    return out
