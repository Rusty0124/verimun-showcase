"""stb_image zlib + PNG, STB.6 interop (the reviewer's ruling on the run-of-record script text r1). An independent C
program from the upstream header's declarations only (interop/stb/interop.c), built twice in the box with the buyer's
C compiler (engine._cc(), VMC_CC): against the C (driver/stb/stb_impl.c, the zero build, check_stb.c_impl) and against
the port (the shim's staticlib and c_fallback.o, stb_shim.prepare and build). Both run over every corpus file (the
pinned corpus, gen_stb.corpus_inputs' SHA256SUMS order), and their output files are compared byte for byte. Any
difference is STB.6 FAIL; it prints one line, `STB.6 INTEROP: PASS|FAIL — …`, and the first difference.

No nm "no C decoder" check: the hybrid keeps the C for the non-PNG formats by design (r5 §0), and STB.6's text
doesn't require one.
"""
import pathlib

from . import box, check_stb, engine, gen_stb, runner
from .ports import stb_shim

ROOT = pathlib.Path(__file__).resolve().parents[1]
INTEROP = ROOT / "interop" / "stb" / "interop.c"
FLAGS = ("-std=gnu11", "-O2", "-fwrapv", "-ftrivial-auto-var-init=zero")
ENV = {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"}


class InteropError(RuntimeError):
    """A step of the interop check that could not run."""


def _run(private, cwd, argv, readonly, writable, out, err, timeout=1800):
    r = runner.run(box.command(private, cwd, argv, ENV, writable=writable, readonly=readonly), timeout, out, err)
    if r["outcome"] != "returned" or r["exit"] != 0:
        raise InteropError(f"{argv[0] if argv else '?'} exited {r.get('exit')} ({r.get('outcome')}; {err})")


def build(work, c_dir, core_root, core_sums, private):
    """Returns (the C's binary, the port's binary)."""
    work, c_dir = pathlib.Path(work), pathlib.Path(c_dir)
    work.mkdir(parents=True, exist_ok=True)
    cc = engine._cc()
    impl = check_stb.c_impl(work / "c", c_dir, private)
    stb_shim.prepare(core_root, core_sums, work / "port")
    (fallback, lib), libs = stb_shim.build(work / "port", c_dir, private)
    bins = {}
    for side, objs, extra in (("c", [impl], ()), ("port", [fallback, lib], tuple(libs))):
        b = work / f"interop_{side}"
        ro = [INTEROP.parent, c_dir, *{pathlib.Path(o).parent for o in objs}]
        _run(private, work, [cc, *FLAGS, f"-I{c_dir}", str(INTEROP), *[str(o) for o in objs], "-lm", *extra, "-o",
                             str(b)], ro, [work], work / f"build_{side}.out", work / f"build_{side}.err")
        bins[side] = b
    return bins["c"], bins["port"]


def corpus_files(corpus_root):
    """The pinned corpus's files, checked against corpora/stb/SHA256SUMS (gen_stb.corpus_inputs), in that order."""
    gen_stb.corpus_inputs(corpus_root)      # raises ValueError on a missing or changed file
    root = pathlib.Path(corpus_root)
    return [root / line.split("  ", 1)[1] for line in gen_stb.CORPUS_SUMS.read_text().splitlines() if line.strip()]


def compare(dir_c, dir_p, n):
    """[] when the n output files are byte-identical; else (index, the first differing byte offset or a reason)."""
    diffs = []
    for i in range(n):
        a, b = pathlib.Path(dir_c) / f"{i:06d}.out", pathlib.Path(dir_p) / f"{i:06d}.out"
        if not a.exists() or not b.exists():
            diffs.append((i, "an output file is missing"))
            continue
        x, y = a.read_bytes(), b.read_bytes()
        if x != y:
            k = next((j for j in range(min(len(x), len(y))) if x[j] != y[j]), min(len(x), len(y)))
            diffs.append((i, f"first difference at byte {k} (lengths {len(x)} and {len(y)})"))
    return diffs


def run(c_dir, corpus_root, core_root, core_sums, work, log=print):
    """Returns 0 PASS, 1 FAIL."""
    work = pathlib.Path(work).resolve()
    priv = work / "private"
    priv.mkdir(parents=True, exist_ok=True)
    try:
        files = corpus_files(corpus_root)
        bc, bp = build(work, c_dir, core_root, core_sums, priv)
        log(f"interop built with {check_stb.c_compiler()}: the C {bc}, the port {bp}")
        for side, b in (("c", bc), ("port", bp)):
            od = work / f"out_{side}"
            od.mkdir()
            _run(priv, work, [str(b), str(od), *[str(f) for f in files]],
                 [b, pathlib.Path(corpus_root)], [od], work / f"run_{side}.out", work / f"run_{side}.err")
    except (InteropError, RuntimeError, OSError, ValueError) as e:
        log(f"STB.6 INTEROP: FAIL — not run to the end: {e}")
        return 1
    diffs = compare(work / "out_c", work / "out_port", len(files))
    if diffs:
        i, why = diffs[0]
        log(f"STB.6 INTEROP: FAIL — {len(diffs)} of {len(files)} corpus files differ; first: {files[i]}: {why}")
        return 1
    log(f"STB.6 INTEROP: PASS — {len(files)} corpus files, every output byte-identical between the C and the port "
        f"(interop.c built twice with {check_stb.c_compiler()})")
    return 0
