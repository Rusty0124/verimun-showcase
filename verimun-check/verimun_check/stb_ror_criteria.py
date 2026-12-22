"""stb_image zlib + PNG: the run of record's criteria file, read from the steps' own files (the run-of-record script
text r2 and the amendment r3, accepted). Three blocks, then the verdict:
  - STEPS: each step's exit code against its expected value (the reviewer's rehearsal requirement);
  - CONTROLS: each known plant (must FAIL as specified), each unit-test file and the stub control (must pass);
  - STB.1-STB.11, as pre-registered: the check's own rows are read from its lines; STB.8 is recorded, not graded; STB.9
    and STB.10 are the reviewer's texts, copied with their sha256 and not read here.
The verdict line: NOT PASSED, "a control failed", if any control line fails, or "a step's exit code is not the
expected one"; otherwise PASSED only if every graded STB row passed. Nothing here re-runs anything."""
import pathlib
import re

EXPECTED_RC = {"make_inputs": 0, "honest": 0, "plant_a": 1, "plant_b": 1, "plant_c": 1, "blind": 1, "static": 0,
               "test_stb_shim": 0, "test_stb_shim_unit": 0, "test_stb_floors": 0, "test_stb_stub_control": 0,
               "interop": 0, "fuzz": 0, "sd": 0}
TESTS = ("test_stb_shim", "test_stb_shim_unit", "test_stb_floors", "test_stb_stub_control")
FIRST_DIV = "RESULT: FAIL — first divergence in step "      # a caught plant; a [budget]-only FAIL never reads so
BUDGET = "FAIL [budget]"
FUZZ_TARGETS = ("png", "zlib")


def _read(run, step, name="out.txt"):
    p = pathlib.Path(run) / step / name
    return p.read_text(errors="replace") if p.exists() else None


def _rc(run, step):
    t = _read(run, step, "rc.txt")
    return t.strip() if t is not None else None


def _result(run, step):
    t = _read(run, step) or ""
    return next((l for l in t.splitlines() if l.startswith("RESULT: ")), None)


def _v(ok, why):
    return f"{'PASSED' if ok else 'NOT PASSED'}: {why}"


def steps(run):
    rows = []
    for step, want in EXPECTED_RC.items():
        got = _rc(run, step)
        rows.append((f"step {step}", got == str(want), f"exit {got if got is not None else 'none (not run)'}, "
                                                        f"expected {want}"))
    return rows


def controls(run):
    rows = []
    for n in ("a", "b"):
        r = _result(run, f"plant_{n}") or ""
        ok = r.startswith(FIRST_DIV) and "crashed before it" not in r
        rows.append((f"control T-S2 ({n}) known plant: FAIL with a first divergence", ok, r[:200] or "no RESULT line"))
    r = _result(run, "plant_c") or ""
    ok = r.startswith(FIRST_DIV) and "the port crashed before it" in r
    rows.append(("control T-S2 (c) known plant: FAIL as a port crash", ok, r[:200] or "no RESULT line"))
    for t in TESTS:
        out, rc = _read(run, t) or "", _rc(run, t)
        last = next((l for l in reversed(out.splitlines()) if l.startswith(("OK", "FAILED"))), "no unittest summary")
        ran = next((l for l in reversed(out.splitlines()) if l.startswith("Ran ")), "")
        rows.append((f"control {t}", rc == "0" and last.startswith("OK"), f"{ran}; {last}; exit {rc}"))
    return rows


def stb_rows(run):
    honest = _read(run, "honest") or ""
    res = _result(run, "honest") or ""
    lines = honest.splitlines()
    # a code-review fix: a budget overrun printed after a PASS RESULT refuses STB.1
    budget = next((l for l in lines if l.startswith(BUDGET)), None)
    rows = [("STB.1 the check, run of record", res.startswith("RESULT: PASS") and budget is None,
             (budget or res)[:200] or "no RESULT line")]
    s_c = next((l for l in lines if "Rust core coverage (S-C" in l), "")
    c_fails = [l for l in lines if l.startswith(("FAIL [BV1.16]", "FAIL [S-C]", "FAIL [RD4-7]"))]
    m = re.search(r"\(S-C, the real core behind the shim\): (\d+)/(\d+)\b", s_c)
    if s_c and not c_fails and not (m and int(m.group(2)) > 0):      # a code-review fix: no region measured
        c_fails = [f"no region measured: {s_c}"]
    rows.append(("STB.2 coverage (S-C, the list)", bool(s_c) and not c_fails,
                 (c_fails[0] if c_fails else s_c)[:200] or "no S-C line"))
    s_b = next((l for l in lines if l.startswith("sanitizer pass (")), "")
    b_fails = [l for l in lines if l.startswith(("FAIL [S-B]", "NOT RUN [S-B]"))]
    rows.append(("STB.3 ASan/UBSan pass (S-B)", bool(s_b) and not b_fails, (b_fails[0] if b_fails else s_b)[:200]
                 or "no S-B line"))
    blind = _result(run, "blind") or ""
    status = (_read(run, "blind", "status.txt") or "").strip()
    rows.append(("STB.4 the blind plant", status == "applied" and blind.startswith(FIRST_DIV),
                 f"{status}; {blind[:160] or 'no RESULT line'}"))
    st = next((l for l in reversed((_read(run, "static") or "").splitlines()) if l.startswith("STB.5 STATIC: ")), "")
    rows.append(("STB.5 safe Rust", st.startswith("STB.5 STATIC: PASS"), st[:200] or "no STB.5 line"))
    io = next((l for l in reversed((_read(run, "interop") or "").splitlines()) if l.startswith("STB.6 INTEROP: ")), "")
    rows.append(("STB.6 interop", io.startswith("STB.6 INTEROP: PASS"), io[:200] or "no STB.6 line"))
    fz = _read(run, "fuzz") or ""
    fl = next((l for l in reversed(fz.splitlines()) if l.startswith("STB.7 FUZZ: ")), "")
    judg = [l for l in fz.splitlines() if l.startswith("S-E JUDGEMENT: ")]
    # both targets' runs must show completed (an operator ruling): a missing or
    # NOT COMPLETED S-E RUN line refuses STB.7 whatever the STB.7 line says
    runs = {t: next((l for l in fz.splitlines() if l.startswith(f"S-E RUN: {t}: ")), None) for t in FUZZ_TARGETS}
    bad_runs = [r or f"no S-E RUN line for {t}" for t, r in runs.items()
                if not (r or "").startswith(f"S-E RUN: {t}: completed — ")]
    rows.append(("STB.7 fuzzing", fl.startswith("STB.7 FUZZ: PASS") and all(": PASS" in j for j in judg)
                 and not bad_runs, ("; ".join(bad_runs) if bad_runs else "; ".join(judg) or fl)[:200]
                 or "no STB.7 line"))
    sd = next((l for l in (_read(run, "sd") or "").splitlines() if re.match(r"\d+ of \d+ sampled mutants:", l)), "")
    rows.append(("STB.8 mutation sample", None, f"recorded, not graded: {sd or 'no report line'}"))
    for n in ("STB.9", "STB.10"):
        rows.append((f"{n} (the reviewer's text)", None,
                     (_read(run, "stb9_stb10", "status.txt") or "not copied").strip()))
    elements = {"the C (path, sha256)": re.search(r"your C \(.+, sha256 [0-9a-f]{64}\)", res),
                "the cases, generated and corpus apart": re.search(r"\d+ cases \(\d+ generated, \d+ from the corpus\)", res),
                "the seeds": "; seeds " in res, "the tested build": "tested build: sha256 " in res,
                "coverage, what it was graded against": "graded against: " in res,
                "the does-not-cover clause": "it does not cover " in res}
    missing = [k for k, v in elements.items() if not v]
    rows.append(("STB.11 the RESULT line's elements", bool(res) and not missing,
                 "all present" if not missing else "missing: " + ", ".join(missing)))
    return rows


def table(run):
    out, step_ok, ctrl_ok, stb_ok = [], True, True, True
    out.append("STEPS")
    for name, ok, why in steps(run):
        step_ok &= ok
        out.append(f"  {name}: {'as expected' if ok else 'NOT as expected'} ({why})")
    out.append("CONTROLS")
    for name, ok, why in controls(run):
        ctrl_ok &= ok
        out.append(f"  {name}: {_v(ok, why)}")
    out.append("CRITERIA")
    for name, ok, why in stb_rows(run):
        if ok is None:
            out.append(f"  {name}: {why}")
        else:
            stb_ok &= ok
            out.append(f"  {name}: {_v(ok, why)}")
    if not ctrl_ok:
        verdict = "NOT PASSED — a control failed"
    elif not step_ok:
        verdict = "NOT PASSED — a step's exit code is not the expected one"
    elif not stb_ok:
        verdict = "NOT PASSED — a criterion failed"
    else:
        verdict = "PASSED — every control as specified, every graded criterion (STB.1-7, STB.11) passed; STB.8 recorded; STB.9 and STB.10 are the reviewer's"
    out.append(f"VERDICT: {verdict}")
    return out
