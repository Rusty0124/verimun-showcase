"""The dev checks' shared parts: the floors (HF-H4) and the mutation sample's library-neutral steps, used by
check_stb's floors and its S-D.

- floors_off(floors, values), graded_against(values, ood_max, corpus_sums).
- The mutation sample: the cargo-mutants pin and listing, fresh checked copies, the plan, the classes, applying a diff,
  and the sample's loop. What is a library's own stays with the library: its package name, its corpus sample, its
  compare-only child (stb-mutant) and that child's verdict line.
- RERUN (set only by `stb-ld --rerun`, from tools/stb/stb_rerun.py): a rerun from the client bundle, not of record.
  cargo-mutants is then checked by its version, CARGO_MUTANTS_VERSION, and its sha256 is stated next to the run of
  record's, not enforced. Without it (the default, and the run of record) the sha256 pin is enforced as before.
"""
import hashlib
import json
import pathlib
import random
import secrets
import shutil
import subprocess
import time

from . import box, pins, records, report, runner, toolchain

# ---- the floors (HF-H4)


def floors_off(floors, values):
    """The floors that are off, as ["--n-min (not given)", "--budget-min (given as 0)", ...]. floors: (name, flag,
    numeric) each; a numeric floor at or below 0 counts as off (HF-H4 Q2)."""
    off = []
    for name, flag, numeric in floors:
        v = values.get(name)
        if v is None or v == "":
            off.append(f"{flag} (not given)")
        elif numeric and v <= 0:
            off.append(f"{flag} (given as {v:g})")
    return off


def _num(v):
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def graded_against(values, ood_max, corpus_sums):
    """What a RESULT line was graded against, each floor by its value or sha256, or "<name> off". corpus_sums: the
    library's pinned corpus SHA256SUMS."""
    def sha(path):
        try:
            return pins.sha256(path)
        except OSError:
            return f"unreadable ({path})"
    v = values
    parts = [f"unreachable list sha256 {sha(v['unreachable'])}" if v.get("unreachable") else "unreachable list off",
             f"N {_num(v['n_min'])}" if v.get("n_min") and v["n_min"] > 0 else "N off",
             f"budget {_num(v['budget_min'])} min" if v.get("budget_min") and v["budget_min"] > 0 else "budget off",
             f"OOD limit {ood_max:g}%",
             f"C sums sha256 {sha(v['c_sums'])}" if v.get("c_sums") else "C sums off",
             f"port sums sha256 {sha(v['port_sums'])}" if v.get("port_sums") else "port sums off",
             f"lockfile sha256 {v['lock_sha256']}" if v.get("lock_sha256") else "lockfile sha256 off",
             f"corpus SHA256SUMS sha256 {sha(corpus_sums)}" if v.get("corpus_root") else "corpus off"]
    return "; ".join(parts)


# ---- the mutation sample

CARGO_MUTANTS_SHA = "85a35b16c461ef412572d09c4719cc245784ca04422c3dd6c339a74f8a9e5742"      # cargo-mutants 27.1.0
CARGO_MUTANTS_VERSION = "cargo-mutants 27.1.0"      # `cargo-mutants mutants --version`; checked in a rerun only
RERUN = False
RERUN_LABEL = "RERUN (not of record)"
CLASSES = {"survived": 10, "caught-mismatch": 11, "caught-other": 12, "unviable": 13, "error": 14}
BY_CODE = {v: k for k, v in CLASSES.items()}
TIMEOUT_FACTOR, TIMEOUT_MIN = 10, 300      # a mutant's timeout: max(10 x the baseline's wall, 300 s)
FIXED = "/vmc-ld"


class LdError(RuntimeError):
    """A step of the mutation sample that could not run (not a mutant's class)."""


def _cargo_mutants():
    p = shutil.which("cargo-mutants") or str(pathlib.Path.home() / ".cargo" / "bin" / "cargo-mutants")
    if not pathlib.Path(p).is_file():
        raise LdError("cargo-mutants was not found")
    got = pins.sha256(p)
    if not RERUN:
        if got != CARGO_MUTANTS_SHA:
            raise LdError(f"cargo-mutants at {p} has sha256 {got}, pinned {CARGO_MUTANTS_SHA}")
        return pathlib.Path(p).resolve()
    try:
        v = subprocess.run([p, "mutants", "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        v = f"not readable ({e})"
    if v != CARGO_MUTANTS_VERSION:
        raise LdError(f"{RERUN_LABEL}: cargo-mutants at {p} reports {v!r}; the run of record used "
                      f"{CARGO_MUTANTS_VERSION} (install it with `cargo install cargo-mutants@27.1.0 --locked`)")
    print(f"{RERUN_LABEL}: cargo-mutants at {p} reports {v}; sha256 {got}; the run of record's build had sha256 "
          f"{CARGO_MUTANTS_SHA} ({'the same' if got == CARGO_MUTANTS_SHA else 'not the same; stated, not enforced in a rerun'})")
    return pathlib.Path(p).resolve()


def fresh_port(pinned, port_sums, dst):
    """A new copy of the pinned port tree at dst (links kept as links), checked against the pinned sums."""
    dst = pathlib.Path(dst)
    if dst.exists():
        raise LdError(f"{dst} already exists; each copy is fresh")
    shutil.copytree(pinned, dst, symlinks=True)
    d = pins.differences(dst, port_sums)
    if d:
        raise LdError(f"the copy of the port differs from the pinned sums: {d[:3]}")
    return dst


def list_mutants(pinned, port_sums, work, priv, package_of, crate_rel=""):
    """cargo-mutants' list of the port crate's mutants (with diffs), in the box, offline. package_of(port copy) is the
    crate's package name; crate_rel the crate's directory in the port tree ("" for its root). Returns (list, sha256 of
    the JSON as written, its path)."""
    work = pathlib.Path(work)
    tool = _cargo_mutants()
    lw = work / "list"
    for d in ("home", "cargo_home"):
        (lw / d).mkdir(parents=True, exist_ok=True)
    port = fresh_port(pinned, port_sums, lw / "port")
    pkg = package_of(port)
    e = {"PATH": toolchain.box_path(), "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp", "HOME": f"{FIXED}/home",
         "CARGO_HOME": f"{FIXED}/cargo_home", "CARGO_NET_OFFLINE": "true"}
    argv = ["/vmc-tools/cargo-mutants", "mutants", "--list", "--json", "--diff", "--no-config", "-d",
            f"{FIXED}/port" + (f"/{crate_rel}" if crate_rel else ""), "-p", pkg]
    full = box.command(priv, "/", argv, e, binds=[(lw, FIXED)])
    i = full.index("--chdir")
    full = full[:i] + ["--ro-bind", str(tool), "/vmc-tools/cargo-mutants"] + full[i:]
    if "--unshare-net" not in full:
        raise LdError("the listing's box would not unshare the network")
    out = work / "mutants.json"
    r = runner.run(full, 600, out, work / "mutants.err")
    if r["exit"] != 0:
        raise LdError(f"cargo-mutants --list exited {r['exit']} ({work / 'mutants.err'})")
    data = json.loads(out.read_bytes())
    if not isinstance(data, list) or not data:
        raise LdError("cargo-mutants listed no mutant")
    return data, pins.sha256(out), out


def make_plan(path, n_mutants, list_sha, k, seed, cases, corpus_seed, pairs, script, what):
    """The plan, written before anything is applied. The sample of mutant indices is taken in list order."""
    picked = sorted(random.Random(seed).sample(range(n_mutants), k))
    plan = {"what": what,
            "n_mutants": n_mutants, "mutant_list_sha256": list_sha, "k": k, "sample_seed": seed, "sample": picked,
            "cases_per_mutant": cases, "corpus_sample_seed": corpus_seed, "corpus_sample_size": len(pairs),
            "corpus_sample": [[p, i] for p, i in pairs],
            "corpus_sample_script_sha256": hashlib.sha256(script.encode()).hexdigest(),
            "written": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    pathlib.Path(path).write_text(json.dumps(plan, indent=1) + "\n")
    return plan


def classify(passes, expected):
    """The class from the comparison of both passes: passes is [(name, compare result or an exception text)]."""
    total, diff, ood, other = 0, 0, 0, []
    for name, res in passes:
        if isinstance(res, str):
            other.append(f"{name}: {res}")
            continue
        if res["inconclusive"]:
            other.append(f"{name}: INCONCLUSIVE {res['inconclusive']}")
            continue
        for v, _ in res["verdicts"].values():
            if v == records.DIFFERENT:
                diff += 1
            elif v == records.SAME:
                total += 1
            elif v == records.OUT_OF_DOMAIN:      # the C did not return: not graded, as in the check
                ood += 1
            else:
                other.append(f"{name}: {v}")
    if diff:
        return "caught-mismatch", f"{diff} DIFFERENT"
    if other:
        return "caught-other", "; ".join(other[:3])
    if total == 0 or total + ood != expected:
        return "caught-other", f"{total} SAME and {ood} OUT_OF_DOMAIN of {expected} cases"
    return "survived", f"all {total} graded cases SAME ({ood} OUT_OF_DOMAIN, not graded)"


def apply_diff(port, m):
    """cargo-mutants' diff applied to its file in port (patch, forward only). LdError when it doesn't apply or changes
    nothing. m["file"] is relative to the crate cargo-mutants listed, so crate_rel is the same as the listing's."""
    f = pathlib.Path(port) / m["file"]
    before = pins.sha256(f)
    p = subprocess.run(["patch", "--forward", "--no-backup-if-mismatch", "--reject-file=-", "-s", str(f)],
                       input=m["diff"].encode(), capture_output=True, timeout=60)
    if p.returncode != 0:
        raise LdError(f"the diff did not apply: {p.stdout.decode(errors='replace')[-200:]}")
    if pins.sha256(f) == before:
        raise LdError("the diff changed nothing")


def run_sample(pinned_port, port_sums, k, cases, budget_min, work, *, list_fn, corpus_fn, child_argv, plan_what,
               label, child_name, seed=None, corpus_seed=None, log=print, timeout_factor=TIMEOUT_FACTOR,
               timeout_min=TIMEOUT_MIN, crate_rel="", classes=None):
    """The whole sample. Returns the report's lines.
    list_fn(pinned, port_sums, work, priv) -> (mutants, list sha256, path); corpus_fn(corpus_seed) -> (pairs, script);
    child_argv(port, keep, work, seed) -> the compare-only child's argv, which prints `<label> VERDICT: <class> — <why>`
    and exits with the class's code; label ("S-D") and child_name ("stb-mutant") name them in the lines printed.
    classes: the class -> exit code table (default CLASSES; stb's S-D adds its not-graded)."""
    classes = CLASSES if classes is None else classes
    by_code = {v: k for k, v in classes.items()}
    work = pathlib.Path(work).resolve()
    work.mkdir(parents=True, exist_ok=False)
    priv = work / "private"
    priv.mkdir()
    t0 = time.monotonic()
    seed = secrets.randbits(63) if seed is None else seed
    corpus_seed = secrets.randbits(63) if corpus_seed is None else corpus_seed
    mutants, list_sha, list_path = list_fn(pinned_port, port_sums, work, priv)
    pairs, script = corpus_fn(corpus_seed)
    (work / "corpus_sample_script.txt").write_text(script)
    plan = make_plan(work / "ld_plan.json", len(mutants), list_sha, k, seed, cases, corpus_seed, pairs, script,
                     plan_what)
    log(f"{label} plan written before any mutant: {work / 'ld_plan.json'} (sha256 {pins.sha256(work / 'ld_plan.json')}); "
        f"N {len(mutants)} (list sha256 {list_sha}); K {k}; sample seed {seed}; corpus sample {len(pairs)} cases, seed "
        f"{corpus_seed}")
    verdict = f"{label} VERDICT: "

    def one(tag, port, timeout):
        d = work / tag
        t = time.monotonic()
        r = runner.run(child_argv(port, d / "work", work, seed), timeout, d.with_suffix(".out"), d.with_suffix(".err"))
        wall = round(time.monotonic() - t, 1)
        if r["outcome"] == "timed out":
            return "caught-other", f"over the per-mutant timeout ({timeout:.0f} s)", wall
        cls = by_code.get(r["exit"])
        why = next((l.split(" — ", 1)[-1] for l in d.with_suffix(".out").read_text(errors="replace").splitlines()
                    if l.startswith(verdict)), "")
        if any(l.startswith("RESULT:") for l in d.with_suffix(".out").read_text(errors="replace").splitlines()):
            return "error", f"{child_name} printed a RESULT line", wall
        return (cls, why, wall) if cls else ("error", f"{child_name} exited {r['exit']}", wall)

    lines = []
    base_port = fresh_port(pinned_port, port_sums, work / "baseline_port")
    cls, why, bwall = one("baseline", base_port, 3600)
    log(f"baseline (the unmutated port): {cls} — {why}; {bwall} s")
    if cls != "survived":
        lines.append(f"BASELINE NOT SURVIVED: {cls} — {why}; no mutant was run")
        for x in lines:
            log(x)
        return lines
    timeout = max(timeout_factor * bwall, timeout_min)
    results = []
    with open(work / "ld_results.jsonl", "w") as rf:
        for j, idx in enumerate(plan["sample"]):
            m = mutants[idx]
            if budget_min and time.monotonic() - t0 > 60 * budget_min:
                rec = {"index": idx, "name": m["name"], "class": "not run (budget)", "wall": 0}
            else:
                tries = []
                for attempt in (1, 2):
                    tag = f"m{j:03d}_{idx}" + ("" if attempt == 1 else "_retry")
                    try:
                        port = fresh_port(pinned_port, port_sums, work / tag / "port")
                        apply_diff(pathlib.Path(port) / crate_rel if crate_rel else port, m)
                        cls, why, wall = one(tag, port, timeout)
                    except (LdError, OSError) as e:
                        cls, why, wall = "error", report.esc(str(e), 200), 0
                    tries.append(cls)
                    if cls != "error":
                        break
                to = why.rsplit("port per-case timeouts ", 1)
                rec = {"index": idx, "name": m["name"], "class": cls, "why": why, "wall": wall, "tries": tries,
                       "port_timeouts": int(to[1]) if len(to) == 2 and to[1].isdigit() else None}
            rf.write(json.dumps(rec) + "\n")
            results.append(rec)
            log(f"mutant {j + 1}/{k} (list index {idx}): {rec['class']}; {rec['wall']} s; port per-case timeouts "
                f"{rec.get('port_timeouts')}; {m['name']}")
    counts = {c: sum(r["class"] == c for r in results) for c in list(classes) + ["not run (budget)"]}
    ran = [r["wall"] for r in results if r["class"] != "not run (budget)"]
    lines.append(f"{k} of {len(mutants)} sampled mutants: " + ", ".join(
        f"{c} {n} ({100 * n / k:.0f}%)" for c, n in counts.items()))
    lines.append(f"time per mutant: baseline {bwall} s; mean {sum(ran) / max(len(ran), 1):.1f} s; largest "
                 f"{max(ran, default=0):.1f} s; per-mutant timeout {timeout:.0f} s; wall {time.monotonic() - t0:.0f} s")
    hung = [r for r in results if r["class"] == "caught-mismatch" and r.get("port_timeouts")]
    lines.append(f"caught-mismatch with port per-case timeouts (caught at least partly because it hung, not only because "
                 f"the output differed): {len(hung)}")
    for r in results:
        if r["class"] == "survived":
            lines.append(f"survivor (for triage): list index {r['index']}: {r['name']}")
    (work / "ld_report.txt").write_text("".join(x + "\n" for x in lines))
    for x in lines:
        log(x)
    return lines
