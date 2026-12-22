"""stb_image zlib + PNG: the run of record, step by step, from a fresh clone at F (the run-of-record script text r2 and
the amendment r3, accepted).
Usage: tools/stb/stb_run_of_record.sh <new run dir> <core.tar> <core_SHA256SUMS> <blind patch> [--dry] [--rehearsal <test commitment file>]
--dry: every step's argv, nothing run. --rehearsal (the reviewer's dress rehearsal, never of record): the blind
commitment is read from the given file instead of the committed one; every line of run.log, criteria.txt and the
evidence is labelled REHEARSAL; the reviewer's STB.9/STB.10 file may be absent. Without --rehearsal there is no way to
give another commitment.
Refuses (exit 2, nothing run): a path under /tmp, /var/tmp or /dev/shm (the clone, the run dir, the core's tarball and
sums); a run dir that exists; a dirty clone; a frozen file whose sha256 differs from the amendment's section 6; no blind
commitment committed in tools/stb/stb_blind_commitment.txt; clang missing or not the named version; outside a
rehearsal, the reviewer's STB.9/STB.10 file missing or not matching its committed sha256. Every step runs even if one
fails; each step's argv, output and exit code are kept; criteria.txt is read from them (verimun_check.stb_ror_criteria).
The blind patch's contents are never printed: its sha256 is checked against the commitment, and the file is copied into
the evidence only after its result."""
import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
VC = ROOT / "verimun-check"
sys.path.insert(0, str(VC))
from verimun_check import box, pins, stb_ror_criteria  # noqa: E402

FROZEN = {
    "verimun-check/verimun_check/gen_stb.py": "5d76bcfd7d62985a3426240e429df2828b7e850e5104b835db10bafaf3b471d3",
    "verimun-check/driver/stb/driver.c": "f58aca89e7e4b18193eeab5a1c933c244d5d413190a28c6fdedc3da642f8eaf8",
    "verimun-check/driver/stb/stb_impl.c": "b97a9c7d4c5807396cef012c35155f6466f6e8435472779986a6021b4ce9b6c3",
    "verimun-check/corpora/stb/SHA256SUMS": "7ae83bb2ba8ec72664685348cc83c288c47e6a7ef93c3a3b78c23bf4d7925b10",
    "tools/bundle/bv1_lists/stb_zlib_png_core_unreachable.tsv": "1064874a2ea7c01e102e43adb8394ac147300be7413d318d12bfb5fd28bc12ce",
    "verimun-check/spec/stb_compare_rule_r5.md": "75354cec1b5671795d20411321a96ecaa4a23a04fb67b27054717aa0e29fa07f",
    "verimun-check/ports/stb/shim/c_fallback.c": "f7a863258f44486a8e2bc9fd9574f368199320156f94f63cbe24f0000d6070c2",
    "verimun-check/ports/stb/shim/src/lib.rs": "669cbd895ceb82de4c9b241b4136c50859ae7653a71142fa3fdf93e45e8a525a",
    "verimun-check/ports/stb/shim/Cargo.toml": "4031e28218b45a7bccd5af0f5543c848672ad01a94b07385c176402858159a7e",
    "verimun-check/ports/stb/shim/Cargo.lock": "42e1553e5bee0fbc70647edd8529c14506394304917d2d6dcaeea3c6cb288856",
    "verimun-check/fuzz/stb/stb_fuzz.c": "f653bb3d9d6995ca0d5a54e87f5b0185abeb0a71c855e2e61f9a9efef9aee93b",
    "verimun-check/fuzz/stb/oracle.c": "1ee0f525ce440dc0eeed82fffe5383c2bcb68e004657a93738b62419e5343e4d",
    "verimun-check/plants/stb/SHA256SUMS": "32f09f0343278e4443d3113201e49261b516857e086eeed2e90d5433cfdaf00b",
    "verimun-check/verimun_check/check_stb.py": "44a7c5d5994c8ec9040d9051105792c0d2c0a99d120b3658b5bac4a1ef93af22",
    "verimun-check/verimun_check/ports/stb_shim.py": "20eeee9ae9ed35ffc41b7f83edf4d92bd51a8e87f30a6bd32ae0a54d75ecb47a",
    "verimun-check/spec/stb_zlib_png_divergences.md": "aee7b1299efe2cf1214eb7fabfe927d491a71ac005e34ed28e08b7574cbd95a1",
    "verimun-check/interop/stb/interop.c": "13646af0e2cfc769bb76b5f54b4fc6c1336ff793f709e48f342458b889a4fa81",
    "verimun-check/verimun_check/stb_interop.py": "67bcd52cd0a6edd329c898adb4b7f5b55689e15f291421a0b46ab718405ae947",
    "tools/stb/stb_inputs.sh": "df59716901b18f73c9dd75f345063d1686b017799d78fc9fadef882935b80f22",
    "evidence/stb/stb_inputs/stb-2c980bb.tar.gz": "bae5a1b525316d5f410771b48f691b59f346c4a0402d79002f85217956a329df",
    "evidence/stb/stb_inputs/c_SHA256SUMS": "abd55f4f7b27fcdef868ccaef520f13ab339ecb92212f163e5bae24a77773879",
}
LOCK_SHA = "42e1553e5bee0fbc70647edd8529c14506394304917d2d6dcaeea3c6cb288856"
CLANG = "clang version 23.1.5"
C = "stb-2c980bb"
LIST = ROOT / "tools" / "bundle" / "bv1_lists" / "stb_zlib_png_core_unreachable.tsv"
C_SUMS = ROOT / "evidence" / "stb" / "stb_inputs" / "c_SHA256SUMS"
COMMITMENT = ROOT / "tools" / "stb" / "stb_blind_commitment.txt"
STB910 = ROOT / "tools" / "stb" / "STB9_STB10.md"
STB910_SHA = ROOT / "tools" / "stb" / "STB9_STB10.sha256"      # one line: the file's sha256 (the reviewer's commit)
PLANTS = VC / "plants" / "stb"
TEMP = ("/tmp/", "/var/tmp/", "/dev/shm/")
DRAWN = re.compile(r"seeds drawn after the build \(secrets\.randbits\(63\)\): (\d+(?:, \d+)*)$")
TESTS = ("test_stb_shim", "test_stb_shim_unit", "test_stb_floors", "test_stb_stub_control")


class Refused(Exception):
    pass


def refuse_temp(*paths):
    for p in paths:
        if (os.path.realpath(p) + "/").startswith(TEMP):
            raise Refused(f"{p} is under a temporary directory")


def check_clean(root):
    out = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True, timeout=120)
    if out.returncode != 0 or out.stdout.strip():
        raise Refused(f"the clone is not clean: {out.stdout.strip()[:200] or out.stderr.strip()[:200]}")


def check_frozen(root):
    for rel, want in FROZEN.items():
        got = pins.sha256(pathlib.Path(root) / rel)
        if got != want:
            raise Refused(f"frozen file {rel} has sha256 {got}, the amendment froze {want}")


def check_clang():
    p = shutil.which("clang")
    first = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=60).stdout.splitlines()[:1] if p else []
    if not first or not first[0].startswith(CLANG):
        raise Refused(f"clang is {first[0] if first else 'missing'}, the amendment names {CLANG}")


def commitment(path=COMMITMENT):
    t = pathlib.Path(path).read_text().strip() if pathlib.Path(path).exists() else ""
    h = t.split()[0] if t else ""
    if not re.fullmatch(r"[0-9a-f]{64}", h):
        raise Refused(f"no blind commitment committed in {path}")
    return h


def stb910(rehearsal):
    """The reviewer's STB.9/STB.10 file against its committed sha256. Returns a status line; refuses outside a rehearsal."""
    if not STB910.is_file() or not STB910_SHA.is_file():
        if rehearsal:
            return "absent (a rehearsal: the reviewer commits it at the freeze)"
        raise Refused(f"the reviewer's STB.9/STB.10 file or its sha256 is missing ({STB910}, {STB910_SHA})")
    want, got = STB910_SHA.read_text().split()[0], pins.sha256(STB910)
    if got != want:
        raise Refused(f"{STB910} has sha256 {got}, committed {want}")
    return f"copied: {STB910.name}, sha256 {got} (matches the committed sha256); the reviewer's text, not read here"


def plan(run, core_sums, seeds=None, c_sums=C_SUMS, unreachable=LIST, rerun=False):
    """Every step's argv. seeds: the honest run's drawn seeds (for the plants and the blind plant). c_sums, unreachable
    and rerun are for tools/stb/stb_rerun.py only (the client bundle's copies of the same files, and `stb-ld --rerun`);
    the run of record keeps the defaults, so its argv is unchanged."""
    run = pathlib.Path(run)
    i = run / "inputs"
    cdir = str(i / "c" / C)
    cli = [sys.executable, "-I", str(VC / "bin" / "verimun-check")]
    floors = ["--c", cdir, "--corpus-root", cdir, "--c-sums", str(c_sums), "--lock-sha256", LOCK_SHA, "--unreachable",
              str(unreachable), "--n-min", "2500", "--budget-min", "20", "--cases", "10000"]
    s = [str(x) for x in (seeds or ["<the honest run's drawn seeds>"])]
    steps = {"make_inputs": None,
             "honest": cli + ["stb-dev", "--core", str(i / "core"), "--core-sums", str(core_sums)] + floors
             + ["--require-floors", "--draw-seeds", "5", "--keep", str(run / "honest" / "work")]}
    for n in ("a", "b", "c", "blind"):
        step = f"plant_{n}" if n != "blind" else "blind"
        steps[step] = cli + ["stb-dev", "--core", str(run / step / "core"), "--core-sums", str(run / step / "core_sums")] \
            + floors + ["--require-floors", "--seeds", *s, "--keep", str(run / step / "work")]
    steps["static"] = cli + ["stb-static", "--core", str(i / "core"), "--core-sums", str(core_sums), "--keep",
                             str(run / "static" / "work")]
    for t in TESTS:
        steps[t] = [sys.executable, "-B", str(VC / "tests" / f"{t}.py"), "-v"]
    steps["interop"] = cli + ["stb-interop", "--c", cdir, "--corpus-root", cdir, "--core", str(i / "core"),
                              "--core-sums", str(core_sums), "--keep", str(run / "interop" / "work")]
    steps["fuzz"] = cli + ["stb-fuzz", "--c", cdir, "--corpus-root", cdir, "--core", str(i / "core"), "--core-sums",
                           str(core_sums), "--seconds", "1800", "--max-len", "65536", "--keep", str(run / "fuzz" / "work")]
    steps["sd"] = cli + ["stb-ld", "--core", str(i / "core"), "--core-sums", str(core_sums), "--c", cdir, "--corpus-root",
                         cdir, "--k", "100", "--cases", "10000", "--budget-min", "120", "--keep", str(run / "sd" / "work")] + (["--rerun"] if rerun else [])
    return steps


def env(run, core_sums):
    i = pathlib.Path(run) / "inputs"
    e = dict(os.environ)
    e.update({"VMC_CC": "clang", "VMC_TEST_STB_CORE": str(i / "core"), "VMC_TEST_STB_CORE_SUMS": str(core_sums),
              "VMC_TEST_STB_DIR": str(i / "c" / C)})
    return e


def run_step(run, step, argv, env_=None, cwd=None, timeout=4 * 3600):
    d = pathlib.Path(run) / step
    d.mkdir(parents=True, exist_ok=True)
    (d / "argv.json").write_text(json.dumps(argv) + "\n")
    with open(d / "out.txt", "w") as out:
        try:
            rc = subprocess.run(argv, stdout=out, stderr=subprocess.STDOUT, env=env_, cwd=cwd, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            rc = "timed out"
    (d / "rc.txt").write_text(f"{rc}\n")
    return rc


def drawn_seeds(run):
    out = pathlib.Path(run) / "honest" / "out.txt"
    for line in (out.read_text(errors="replace").splitlines() if out.exists() else []):
        m = DRAWN.search(line)
        if m:
            return [int(x) for x in m.group(1).split(", ")]
    return None


def core_copy(src, dst, patch):
    """A fresh copy of the extracted core with `patch` applied (-p1 at the copy's root), and its own core_SHA256SUMS
    (the copy's two files), which prepare checks with the given region's pin as always. Returns the sums path, or
    raises RuntimeError if the patch doesn't apply or changes nothing."""
    dst = pathlib.Path(dst)
    shutil.copytree(src, dst / "core_root")
    before = pins.sha256(dst / "core_root" / "core" / "src" / "lib.rs")
    p = subprocess.run(["patch", "-p1", "--forward", "--no-backup-if-mismatch", "--reject-file=-", "-s", "-d",
                        str(dst / "core_root"), "-i", str(patch)], capture_output=True, timeout=60)
    if p.returncode != 0 or pins.sha256(dst / "core_root" / "core" / "src" / "lib.rs") == before:
        raise RuntimeError("the patch did not apply or changed nothing")
    (dst / "core_root").rename(dst / "core")
    sums = dst / "core_sums"
    sums.write_text("".join(f"{pins.sha256(dst / 'core' / r)}  {r}\n" for r in ("core/Cargo.toml", "core/src/lib.rs")))
    return sums


def main(argv):
    dry = "--dry" in argv
    args = [a for a in argv if a != "--dry"]
    rehearsal = None
    if "--rehearsal" in args:
        k = args.index("--rehearsal")
        if k + 1 >= len(args):
            print("--rehearsal needs a test commitment file")
            return 2
        rehearsal = pathlib.Path(os.path.abspath(args[k + 1]))
        del args[k:k + 2]
    if len(args) != 4:
        print(__doc__.splitlines()[2])
        return 2
    label = "REHEARSAL (not of record) — " if rehearsal else ""
    run, core_tar, core_sums, blind_patch = (pathlib.Path(os.path.abspath(a)) for a in args)
    steps = plan(run, core_sums)
    steps["make_inputs"] = [str(ROOT / "tools" / "stb" / "stb_inputs.sh"), str(run / "inputs"), str(core_tar),
                            str(core_sums)]
    if dry:
        for step, a in steps.items():
            print(f"{step}: {' '.join(a)}")
        print("stb9_stb10: copy the reviewer's STB.9/STB.10 file into the evidence, checked against its committed sha256")
        return 0
    try:
        refuse_temp(ROOT, run, core_tar, core_sums)
        if run.exists():
            raise Refused(f"{run} already exists; the run dir is made fresh")
        check_clean(ROOT)
        check_frozen(ROOT)
        check_clang()
        commit = commitment(rehearsal) if rehearsal else commitment()
        s910 = stb910(rehearsal)
    except Refused as e:
        print(f"REFUSED: {e}")
        return 2
    run.mkdir(parents=True)
    e = env(run, core_sums)
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    with open(run / "run.log", "w") as log:
        log.write(f"{label}run of record, stb_image zlib + PNG; F {head}; started "
                  f"{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}; user tasks {box.user_tasks()}; "
                  f"{CLANG}; blind commitment {commit}" + (f" (a test commitment, from {rehearsal})" if rehearsal
                                                           else " (committed)") + "\n")
        for rel, sha in FROZEN.items():
            log.write(f"{label}frozen {rel} sha256 {sha} (checked)\n")
    run_step(run, "make_inputs", steps["make_inputs"], env_=e, cwd=ROOT)
    run_step(run, "honest", steps["honest"], env_=e, cwd=ROOT)
    seeds = drawn_seeds(run)
    steps.update(plan(run, core_sums, seeds))
    for n in ("a", "b", "c"):
        step = f"plant_{n}"
        if seeds is None:
            (run / step).mkdir()
            (run / step / "out.txt").write_text("not run (no drawn seeds)\n")
            continue
        try:
            core_copy(run / "inputs" / "core", run / step, PLANTS / f"ts2_{n}.patch")
        except (RuntimeError, OSError) as x:
            (run / step).mkdir(exist_ok=True)
            (run / step / "out.txt").write_text(f"not run: the plant did not apply: {x}\n")
            continue
        run_step(run, step, steps[step], env_=e, cwd=ROOT)
    # the blind plant: its sha256 against the commitment; its contents are never printed
    (run / "blind").mkdir()
    got = hashlib.sha256(blind_patch.read_bytes()).hexdigest() if blind_patch.is_file() else None
    if got != commit:
        (run / "blind" / "status.txt").write_text(f"the reveal doesn't match the commitment (sha256 {got}, committed {commit})\n")
    elif seeds is None:
        (run / "blind" / "status.txt").write_text("not run (no drawn seeds)\n")
    else:
        try:
            core_copy(run / "inputs" / "core", run / "blind", blind_patch)
            (run / "blind" / "status.txt").write_text("applied\n")
            run_step(run, "blind", steps["blind"], env_=e, cwd=ROOT)
        except (RuntimeError, OSError):
            (run / "blind" / "status.txt").write_text("the blind patch did not apply or changed nothing\n")
    run_step(run, "static", steps["static"], env_=e, cwd=ROOT)
    for t in TESTS:
        run_step(run, t, steps[t], env_=e, cwd=VC)
    run_step(run, "interop", steps["interop"], env_=e, cwd=ROOT)
    run_step(run, "fuzz", steps["fuzz"], env_=e, cwd=ROOT)
    run_step(run, "sd", steps["sd"], env_=e, cwd=ROOT)
    (run / "stb9_stb10").mkdir()
    (run / "stb9_stb10" / "status.txt").write_text(s910 + "\n")
    if STB910.is_file():
        shutil.copy2(STB910, run / "stb9_stb10" / STB910.name)
    rows = [label + r for r in stb_ror_criteria.table(run)]
    (run / "criteria.txt").write_text("".join(r + "\n" for r in rows))
    # the evidence: logs, argv, exit codes, criteria, S-D's plan/results/report, S-E's flagged and artifact files,
    # STB.9/STB.10; then the reveal
    ev = run / "evidence"
    ev.mkdir()
    if rehearsal:
        (ev / "REHEARSAL").write_text("a dress rehearsal of the run of record, not of record; the blind commitment was a "
                                      f"test one ({commit})\n")
    for f in ("run.log", "criteria.txt"):
        shutil.copy2(run / f, ev / f)
    for d in sorted(x for x in run.iterdir() if x.is_dir() and x.name not in ("evidence", "inputs")):
        for name in ("argv.json", "out.txt", "rc.txt", "status.txt", STB910.name):
            if (d / name).exists():
                (ev / d.name).mkdir(exist_ok=True)
                shutil.copy2(d / name, ev / d.name / name)
    for name in ("ld_plan.json", "ld_results.jsonl", "ld_report.txt", "mutants_kept.json", "mutants_dropped_given.txt"):
        if (run / "sd" / "work" / name).exists():
            (ev / "sd").mkdir(exist_ok=True)
            shutil.copy2(run / "sd" / "work" / name, ev / "sd" / name)
    for t in ("png", "zlib"):
        fd = run / "fuzz" / "work" / f"flagged_{t}"
        if fd.is_dir():
            for f in sorted(fd.iterdir()):
                if f.is_file():
                    (ev / "fuzz" / f"flagged_{t}").mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, ev / "fuzz" / f"flagged_{t}" / f.name)
    if blind_patch.is_file():
        shutil.copy2(blind_patch, ev / "blind_reveal.patch")      # after its result, never before
    sums_lines = [f"{pins.sha256(p)}  {p.relative_to(ev)}" for p in sorted(ev.rglob("*")) if p.is_file()]
    (ev / "SHA256SUMS").write_text("".join(s + "\n" for s in sums_lines))
    for r in rows:
        print(r)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
