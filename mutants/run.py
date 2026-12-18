"""Run verimun-check on mutants of the sample core: copies of sample/cjson-core with one small change each, made by
cargo-mutants (the list is mutants/cjson-core.json; mutants/make_list.py made it). Called by ../mutants.sh.

For each mutant: copy the sample core to a temporary directory, apply the mutant's diff (each line must match
exactly), check the result's sha256 against the list, run verimun-check (unchanged) on the copy with the short demo
settings below, and sort its output into one class:

  caught-mismatch  RESULT: FAIL with a first divergence: the port and your C did different things on some input
  caught-other     RESULT: FAIL without a divergence (for example a crash under ASan, or a coverage FAIL); the FAIL
                   tags are listed
  survived         RESULT: PASS: the check did not notice the change
  not-graded       RESULT: NOT GRADED (the check's exit 3 since 2026-12-18): it would have passed, but the short demo
                   settings leave some floors off (one seed, no --n-min, no --c-file-min). Kept apart from survived,
                   but like survived it is a change the check did not notice, so it counts against the score
  unviable         the changed core does not compile (verimun-check stops at "the glue did not build" and cargo's
                   error output shows a compile error, which is copied into the mutant's output); left out of the
                   score, as cargo-mutants does
  error            anything else (no RESULT line); the last line of output is shown. An "error" mutant is run once
                   more at once, with the same settings; the second result stands, and both outputs are kept

Before any mutant, the unchanged core runs with the same settings and must give RESULT: PASS (or NOT GRADED, as
above), or nothing is scored.
It never changes this repository's files. Temporary files go in one directory under $TMPDIR (or /tmp), removed at
the end, also on Ctrl-C.
"""
import argparse
import collections
import hashlib
import json
import os
import pathlib
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
LIST = ROOT / "mutants" / "cjson-core.json"
CORE = ROOT / "sample" / "cjson-core"
SAMPLE_SEED, SAMPLE_N = 20261214, 20
SEED = 2904216259599848219      # break-it.sh's seed: the unchanged core PASSes with it at 1000 cases
EXPECT = """cJSON_GetArrayItem cJSON_GetArraySize cJSON_GetErrorPtr cJSON_GetNumberValue cJSON_GetObjectItem
cJSON_GetObjectItemCaseSensitive cJSON_GetStringValue cJSON_HasObjectItem cJSON_IsArray cJSON_IsBool cJSON_IsFalse
cJSON_IsInvalid cJSON_IsNull cJSON_IsNumber cJSON_IsObject cJSON_IsRaw cJSON_IsString cJSON_IsTrue cJSON_Parse
cJSON_ParseWithLength cJSON_ParseWithLengthOpts cJSON_ParseWithOpts cJSON_Version""".split()
TIMEOUT_S = 150 * 60      # over verimun-check's own 120-minute budget


def apply_diff(text, diff):
    """Applies a unified diff (cargo-mutants' --diff: one file, hunks with context) to text. Every context and removed
    line must match the file exactly at the hunk's stated line; otherwise ValueError."""
    src = text.split("\n")
    out, pos = [], 0
    lines = diff.split("\n")
    i = 0
    while i < len(lines) and not lines[i].startswith("@@"):
        i += 1
    if i == len(lines):
        raise ValueError("no hunk in the diff")
    while i < len(lines) and lines[i].startswith("@@"):
        m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", lines[i])
        if not m:
            raise ValueError(f"bad hunk header: {lines[i]!r}")
        start, count = int(m.group(1)) - 1, int(m.group(2) or 1)
        i += 1
        old, new = [], []
        while i < len(lines) and not lines[i].startswith("@@"):
            l = lines[i]
            if l.startswith(" "):
                old.append(l[1:]); new.append(l[1:])
            elif l.startswith("-"):
                old.append(l[1:])
            elif l.startswith("+"):
                new.append(l[1:])
            elif l == "":
                pass      # the diff's own trailing newline
            else:
                raise ValueError(f"bad diff line: {l!r}")
            i += 1
        if len(old) != count or start < pos or src[start:start + count] != old:
            raise ValueError(f"the hunk at line {start + 1} does not match the core")
        out += src[pos:start] + new
        pos = start + count
    return "\n".join(out + src[pos:])


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def check_cmd(bundle, work):
    return [sys.executable, "-I", str(ROOT / "verimun-check" / "bin" / "verimun-check"), "check",
            "--bundle", str(bundle), "--c", str(ROOT / "sample" / "your-c"), "--keep", str(work),
            "--seeds", str(SEED), "--cases", "1000",
            "--corpus", str(ROOT / "verimun-check" / "corpora" / "jsontestsuite" / "test_parsing"),
            "--unreachable", str(ROOT / "lists" / "cjson_core_unreachable.tsv"),
            "--c-unreachable", str(ROOT / "lists" / "cjson_c_unreachable.tsv"),
            "--observation", str(ROOT / "lists" / "cjson_observation.tsv"),
            "--unobserved", str(ROOT / "lists" / "cjson_core_unobserved.tsv"),
            "--budget-min", "120", "--expect", *EXPECT]


def classify(out, cargo_err=""):
    """verimun-check's output (and, if the port did not build, cargo's error output) -> (class, detail)."""
    m = re.search(r"^RESULT: (PASS|FAIL|NOT GRADED)(.*)$", out, re.M)
    if m and m.group(1) == "PASS":
        return "survived", ""
    if m and m.group(1) == "NOT GRADED":
        return "not-graded", "demo settings leave floors off"
    if m and m.group(2).startswith(" — first divergence"):
        return "caught-mismatch", m.group(2)[3:120]
    if m:
        tags = sorted({t.group(1) for t in re.finditer(r"^FAIL (\[[^\]]+\]|INCONCLUSIVE)", out, re.M)})
        return "caught-other", " ".join(tags) or m.group(2)[3:120]
    if "the glue did not build" in out and re.search(r"^error(\[E\d+\])?: ", cargo_err, re.M):
        first = re.search(r"^(error(\[E\d+\])?: .*)$", cargo_err, re.M).group(1)
        return "unviable", first[:120]
    last = [l for l in out.splitlines() if l.strip()]
    return "error", (last[-1][:160] if last else "no output")


def run_one(bundle, tmp, log_path):
    """One verimun-check run on `bundle`; its whole output goes to log_path. Returns (class, detail, seconds)."""
    env = dict(os.environ, TMPDIR=str(tmp))
    work = tmp / "check"      # verimun-check's work dir, kept only long enough to read cargo's errors
    shutil.rmtree(work, ignore_errors=True)
    t0 = time.monotonic()
    try:
        p = subprocess.run(check_cmd(bundle, work), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                           timeout=TIMEOUT_S, cwd=ROOT)
        out = p.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", "replace") + f"\n(mutants.sh: stopped after {TIMEOUT_S} s)\n"
    err = ""
    if "the glue did not build" in out:
        f = work / "port" / "cargo.err"
        err = f.read_text(errors="replace")[-20000:] if f.exists() else ""
        out += "\n--- mutants.sh: the end of cargo's error output (port/cargo.err) ---\n" + (err or "(none found)\n")
    shutil.rmtree(work, ignore_errors=True)
    log_path.write_text(out)
    c, d = classify(out, err)
    return c, d, time.monotonic() - t0


def main(argv):
    ap = argparse.ArgumentParser(prog="mutants.sh", description=__doc__.split("\n\n")[0])
    ap.add_argument("names", nargs="*", help="mutants to run, by name or number (see --list); default: a fixed sample")
    ap.add_argument("--all", action="store_true", help="run every mutant (4-5 minutes each on a 12-CPU desktop; about 30 hours)")
    ap.add_argument("--sample", type=int, default=SAMPLE_N, help=f"the fixed sample's size (default {SAMPLE_N})")
    ap.add_argument("--list", action="store_true", help="print the mutants, numbered, and stop")
    ap.add_argument("--keep", help="a new directory to keep every run's full output and results.tsv in")
    a = ap.parse_args(argv)

    data = json.loads(LIST.read_text())
    muts = data["mutants"]
    core_rs = CORE / "rust" / "core" / "src" / "lib.rs"
    if sha256(core_rs.read_bytes()) != data["core_sha256"]:
        print(f"mutants.sh: {core_rs} is not the core the list was made from (sha256 {data['core_sha256']})")
        return 2
    if a.list:
        for k, m in enumerate(muts, 1):
            print(f"{k:4d}  {m['name']}")
        return 0
    if a.all:
        pick = list(range(len(muts)))
    elif a.names:
        by_name = {m["name"]: k for k, m in enumerate(muts)}
        pick = []
        for n in a.names:
            if n.isdigit() and 1 <= int(n) <= len(muts):
                pick.append(int(n) - 1)
            elif n in by_name:
                pick.append(by_name[n])
            else:
                print(f"mutants.sh: no mutant {n!r} (see --list)")
                return 2
    else:
        pick = sorted(random.Random(SAMPLE_SEED).sample(range(len(muts)), min(a.sample, len(muts))))

    keep = pathlib.Path(a.keep).resolve() if a.keep else None
    if keep:
        keep.mkdir(parents=True, exist_ok=False)
    t = pathlib.Path(tempfile.mkdtemp(prefix="verimun-mutants.", dir=os.environ.get("TMPDIR") or "/tmp"))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        logs = keep or (t / "logs")
        logs.mkdir(exist_ok=True)
        print(f"mutants.sh: {len(pick)} of {len(muts)} mutants ({data['tool']}), seed {SEED}, 1000 cases plus the corpus "
              f"each; a SHORT DEMO setting, not a full check.")
        print("baseline: the unchanged core first; it must PASS (or NOT GRADED: the demo settings leave floors off) ...",
              flush=True)
        c, d, s = run_one(CORE, t, logs / "000-baseline.txt")
        print(f"baseline: {'PASS' if c == 'survived' else 'NOT GRADED' if c == 'not-graded' else c} ({s:.0f} s)",
              flush=True)
        if c not in ("survived", "not-graded"):
            print(f"mutants.sh: the unchanged core did not PASS or come back NOT GRADED ({c}: {d}); no score. Output: {logs / '000-baseline.txt'}")
            return 2
        rows, counts = [], collections.Counter()
        for n, k in enumerate(pick, 1):
            m = muts[k]
            work = t / "m"
            shutil.rmtree(work, ignore_errors=True)
            shutil.copytree(CORE, work)
            lib = work / "rust" / "core" / "src" / "lib.rs"
            new = apply_diff(lib.read_text(), m["diff"])
            if sha256(new.encode()) != m["mutated_sha256"]:
                raise SystemExit(f"mutants.sh: mutant {k + 1} did not apply to the expected text")
            lib.write_text(new)
            c, d, s = run_one(work, t, logs / f"{k + 1:03d}.txt")
            if c == "error":      # one automatic retry; the second result stands (the pre-registration's rule)
                (logs / f"{k + 1:03d}.txt").rename(logs / f"{k + 1:03d}-try1.txt")
                first = d
                c, d, s2 = run_one(work, t, logs / f"{k + 1:03d}.txt")
                d = f"retried after error ({first[:60]}); {d}"
                s += s2
            counts[c] += 1
            rows.append((k + 1, m["name"], c, d, round(s)))
            print(f"[{n}/{len(pick)}] #{k + 1} {c:15s} {m['name']}  ({s:.0f} s){'  ' + d if d and (c != 'caught-mismatch' or d.startswith('retried')) else ''}",
                  flush=True)
            shutil.rmtree(work, ignore_errors=True)
        built = len(pick) - counts["unviable"]
        print(f"\nRan {len(pick)} mutants: {counts['unviable']} unviable (did not build), {built} built.")
        if built:
            print(f"Of the {built} that built: caught by a mismatch {counts['caught-mismatch']} "
                  f"({100 * counts['caught-mismatch'] / built:.1f}%), caught by another FAIL {counts['caught-other']}, "
                  f"survived {counts['survived']}, not graded {counts['not-graded']} (counted against the score, like survived), "
                  f"error {counts['error']}.")
        if keep:
            with open(keep / "results.tsv", "w") as f:
                f.write("number\tmutant\tclass\tdetail\tseconds\n")
                for r in rows:
                    f.write("\t".join(str(x).replace("\t", " ") for x in r) + "\n")
            print(f"Full output of every run and results.tsv: {keep}")
        return 0
    except KeyboardInterrupt:
        return 130
    finally:
        shutil.rmtree(t, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
