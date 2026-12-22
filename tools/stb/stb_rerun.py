"""stb_image zlib + PNG: a rerun of the check from the client bundle. Never of record.
Usage: tools/stb/stb_rerun.sh <new run dir> <bundle dir> [--dry]

The same steps as the run of record (tools/stb/stb_run_of_record.py's plan), on the bundle's own copies of the inputs:
the C (c/stb-2c980bb.tar.gz, c/c_SHA256SUMS), the port's core (rust/port/core/core.tar, core_SHA256SUMS) and the
unreachable list (record/stb_zlib_png_core_unreachable.tsv). Each is checked against the sha256 the run of record pinned
for the same bytes before anything is made, and so is each of this clone's frozen checker files; one byte off and
nothing runs. The seeds are drawn fresh after the build, as in the run of record, so the cases differ from its cases.

Every line of run.log, criteria.txt, make_inputs/out.txt and evidence/RERUN, every text file copied into evidence/,
and every line printed starts with "RERUN (not of record)". The steps' own files under <run dir>/<step>/ (out.txt, and
the blind and STB.9/STB.10 status.txt that stb_ror_criteria reads) are as the check wrote them; their evidence/ copies
are labelled. STB.9 and STB.10 are the reviewer's text, which the bundle withholds; a rerun says so and does not
grade them. The mutation sample (STB.8, recorded and not graded) runs with `stb-ld --rerun`: cargo-mutants is checked
by its version (27.1.0) and its sha256 is stated next to the run of record's, not enforced.

Refuses (exit 2, nothing made): a path under /tmp, /var/tmp or /dev/shm (this clone, the run dir, the bundle); a run
dir that exists; a bundle file missing or not matching its sha256; a frozen checker file in this clone not matching
its sha256; a clone that is not a clean git checkout; clang missing or not 23.1.5; no blind commitment in the bundle.
--dry prints every step's argv and runs nothing (no check but the arguments' count)."""
import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stb_run_of_record as R  # noqa: E402  (it puts verimun-check on sys.path)
from verimun_check import box, pins, stb_ror_criteria  # noqa: E402

LABEL = "RERUN (not of record) — "


def _inputs_pins():
    """The core's two pins, read from tools/stb/stb_inputs.sh (frozen), so there is one copy of each."""
    t = (R.ROOT / "tools" / "stb" / "stb_inputs.sh").read_text()
    return tuple(re.search(rf"^{k}=([0-9a-f]{{64}})$", t, re.M).group(1) for k in ("CORE_TAR_SHA", "CORE_SUMS_SHA"))


CORE_TAR_SHA, CORE_SUMS_SHA = _inputs_pins()
# the bundle's path -> the sha256 the run of record pinned for the same bytes
BUNDLE = {
    "c/stb-2c980bb.tar.gz": R.FROZEN["evidence/stb/stb_inputs/stb-2c980bb.tar.gz"],
    "c/c_SHA256SUMS": R.FROZEN["evidence/stb/stb_inputs/c_SHA256SUMS"],
    "record/stb_zlib_png_core_unreachable.tsv": R.FROZEN["tools/bundle/bv1_lists/stb_zlib_png_core_unreachable.tsv"],
    "rust/port/core/core.tar": CORE_TAR_SHA,
    "rust/port/core/core_SHA256SUMS": CORE_SUMS_SHA,
}
# this clone's frozen checker files (the run of record's FROZEN rows that live in the checker, not its inputs)
CHECKER = {k: v for k, v in R.FROZEN.items() if not k.startswith(("evidence/", "tools/bundle/"))}
COMMITMENT = "record/stb_blind_commitment.txt"
BLIND = "record/blind_reveal.patch"
STB910_SHA = "record/STB9_STB10.sha256"


class Refused(Exception):
    pass


def check_bundle(bundle):
    """Each bundle input against the run of record's sha256. Returns the 'pinned' lines; raises Refused."""
    bundle = pathlib.Path(bundle)
    if not bundle.is_dir():
        raise Refused(f"{bundle} is not a directory")
    out = []
    for rel, want in BUNDLE.items():
        p = bundle / rel
        if not p.is_file():
            raise Refused(f"the bundle has no {rel}")
        got = pins.sha256(p)
        if got != want:
            raise Refused(f"the bundle's {rel} has sha256 {got}; the run of record pinned {want} for the same file")
        out.append(f"pinned: the bundle's {rel} sha256 {got} (the run of record's)")
    return out


def check_checker(root=R.ROOT):
    """This clone's frozen checker files against the run of record's sha256s. Returns the lines; raises Refused."""
    out = []
    for rel, want in CHECKER.items():
        p = pathlib.Path(root) / rel
        got = pins.sha256(p) if p.is_file() else "missing"
        if got != want:
            raise Refused(f"this clone's {rel} has sha256 {got}; the run of record froze {want}")
        out.append(f"frozen: {rel} sha256 {got} (the run of record's)")
    return out


def stb910_status(bundle):
    p = pathlib.Path(bundle) / STB910_SHA
    h = p.read_text().split()[0] if p.is_file() and p.read_text().split() else "not listed"
    return (f"withheld: the reviewer's STB.9/STB.10 text is not in the bundle (its sha256 {h}, from {STB910_SHA}); "
            "not part of a rerun, not graded")


def make_inputs(run, bundle):
    """The run of record's make_inputs step (tools/stb/stb_inputs.sh) on the bundle's copies: checked, then
    extracted to <run>/inputs/c and <run>/inputs/core. Writes the step's argv.json, out.txt and rc.txt."""
    d = pathlib.Path(run) / "make_inputs"
    d.mkdir(parents=True)
    (d / "argv.json").write_text(json.dumps(["stb_rerun.py make_inputs (in-process)", str(bundle)]) + "\n")
    i, lines, rc = pathlib.Path(run) / "inputs", [], 0
    try:
        lines += check_bundle(bundle)
        (i / "c").mkdir(parents=True)
        (i / "core").mkdir()
        for tgz, flag, dst in (("c/stb-2c980bb.tar.gz", "-xzf", "c"), ("rust/port/core/core.tar", "-xf", "core")):
            subprocess.run(["tar", flag, str(pathlib.Path(bundle) / tgz), "-C", str(i / dst)], check=True, timeout=600,
                           capture_output=True)
        if not ((i / "c" / R.C / "stb_image.h").is_file() and (i / "core" / "core" / "src" / "lib.rs").is_file()):
            raise Refused("a tarball did not hold the pinned layout")
        lines.append(f"made {datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ} in {i}")
    except (Refused, OSError, subprocess.SubprocessError) as e:
        rc = 4
        lines.append(f"REFUSED: {e}")
    (d / "out.txt").write_text("".join(LABEL + l + "\n" for l in lines))
    (d / "rc.txt").write_text(f"{rc}\n")
    return rc


def labelled_copy(src, dst):
    """A copy for evidence/: a text file with every line labelled, anything else as it is."""
    if src.suffix == ".txt" or src.name in ("run.log",):
        dst.write_text("".join(LABEL + l + "\n" for l in src.read_text(errors="replace").splitlines()))
    else:
        shutil.copy2(src, dst)


def plan(run, bundle, seeds=None):
    bundle = pathlib.Path(bundle)
    core_sums = bundle / "rust" / "port" / "core" / "core_SHA256SUMS"
    steps = R.plan(run, core_sums, seeds, c_sums=bundle / "c" / "c_SHA256SUMS",
                   unreachable=bundle / "record" / "stb_zlib_png_core_unreachable.tsv", rerun=True)
    steps["make_inputs"] = ["stb_rerun.py make_inputs (in-process)", str(bundle)]
    return steps, core_sums


def main(argv):
    dry = "--dry" in argv
    args = [a for a in argv if a != "--dry"]
    if len(args) != 2:
        print(__doc__.splitlines()[1])
        return 2
    run, bundle = (pathlib.Path(os.path.abspath(a)) for a in args)
    steps, core_sums = plan(run, bundle)
    if dry:
        for step, a in steps.items():
            print(f"{LABEL}{step}: {' '.join(a)}")
        print(f"{LABEL}stb9_stb10: {stb910_status(bundle)}")
        return 0
    try:
        R.refuse_temp(R.ROOT, run, bundle)
        if run.exists():
            raise Refused(f"{run} already exists; the run dir is made fresh")
        pinned = check_bundle(bundle)
        frozen = check_checker()
        R.check_clean(R.ROOT)
        R.check_clang()
        commit = R.commitment(bundle / COMMITMENT)
    except (Refused, R.Refused) as e:
        print(f"{LABEL}REFUSED: {e}")
        return 2
    run.mkdir(parents=True)
    e = R.env(run, core_sums)
    head = subprocess.run(["git", "-C", str(R.ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    with open(run / "run.log", "w") as log:
        log.write(f"{LABEL}a rerun of the stb_image zlib + PNG check from the bundle {bundle}; this clone at {head}; "
                  f"started {datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}; user tasks "
                  f"{box.user_tasks()}; {R.CLANG}; blind commitment {commit} (the bundle's)\n")
        for line in pinned + frozen:
            log.write(f"{LABEL}{line}\n")
    make_inputs(run, bundle)
    R.run_step(run, "honest", steps["honest"], env_=e, cwd=R.ROOT)
    seeds = R.drawn_seeds(run)
    steps, _ = plan(run, bundle, seeds)
    for n in ("a", "b", "c"):
        step = f"plant_{n}"
        if seeds is None:
            (run / step).mkdir()
            (run / step / "out.txt").write_text(f"{LABEL}not run (no drawn seeds)\n")
            continue
        try:
            R.core_copy(run / "inputs" / "core", run / step, R.PLANTS / f"ts2_{n}.patch")
        except (RuntimeError, OSError) as x:
            (run / step).mkdir(exist_ok=True)
            (run / step / "out.txt").write_text(f"{LABEL}not run: the plant did not apply: {x}\n")
            continue
        R.run_step(run, step, steps[step], env_=e, cwd=R.ROOT)
    # the blind plant, as revealed in the bundle: its sha256 against the bundle's commitment
    blind_patch = bundle / BLIND
    (run / "blind").mkdir()
    got = hashlib.sha256(blind_patch.read_bytes()).hexdigest() if blind_patch.is_file() else None
    if got != commit:
        status = f"the reveal doesn't match the commitment (sha256 {got}, committed {commit})"
    elif seeds is None:
        status = "not run (no drawn seeds)"
    else:
        try:
            R.core_copy(run / "inputs" / "core", run / "blind", blind_patch)
            status = "applied"
        except (RuntimeError, OSError):
            status = "the blind patch did not apply or changed nothing"
    # status.txt holds the bare status (stb_ror_criteria compares it); the labelled copy goes into evidence/
    (run / "blind" / "status.txt").write_text(status + "\n")
    if status == "applied":
        R.run_step(run, "blind", steps["blind"], env_=e, cwd=R.ROOT)
    R.run_step(run, "static", steps["static"], env_=e, cwd=R.ROOT)
    for t in R.TESTS:
        R.run_step(run, t, steps[t], env_=e, cwd=R.VC)
    R.run_step(run, "interop", steps["interop"], env_=e, cwd=R.ROOT)
    R.run_step(run, "fuzz", steps["fuzz"], env_=e, cwd=R.ROOT)
    R.run_step(run, "sd", steps["sd"], env_=e, cwd=R.ROOT)
    (run / "stb9_stb10").mkdir()
    (run / "stb9_stb10" / "status.txt").write_text(stb910_status(bundle) + "\n")
    rows = [LABEL + r for r in stb_ror_criteria.table(run)]
    (run / "criteria.txt").write_text("".join(r + "\n" for r in rows))
    ev = run / "evidence"
    ev.mkdir()
    (ev / "RERUN").write_text(f"{LABEL}a rerun from the client bundle {bundle}, not of record; this clone at {head}\n")
    shutil.copy2(run / "run.log", ev / "run.log")
    shutil.copy2(run / "criteria.txt", ev / "criteria.txt")
    for d in sorted(x for x in run.iterdir() if x.is_dir() and x.name not in ("evidence", "inputs")):
        for name in ("argv.json", "out.txt", "rc.txt", "status.txt"):
            if (d / name).exists():
                (ev / d.name).mkdir(exist_ok=True)
                labelled_copy(d / name, ev / d.name / name)
    for name in ("ld_plan.json", "ld_results.jsonl", "ld_report.txt", "mutants_kept.json", "mutants_dropped_given.txt"):
        if (run / "sd" / "work" / name).exists():
            (ev / "sd").mkdir(exist_ok=True)
            labelled_copy(run / "sd" / "work" / name, ev / "sd" / name)
    for t in ("png", "zlib"):
        fd = run / "fuzz" / "work" / f"flagged_{t}"
        if fd.is_dir():
            for f in sorted(fd.iterdir()):
                if f.is_file():
                    (ev / "fuzz" / f"flagged_{t}").mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, ev / "fuzz" / f"flagged_{t}" / f.name)
    sums_lines = [f"{pins.sha256(p)}  {p.relative_to(ev)}" for p in sorted(ev.rglob("*")) if p.is_file()]
    (ev / "SHA256SUMS").write_text("".join(s + "\n" for s in sums_lines))
    for r in rows:
        print(r)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
