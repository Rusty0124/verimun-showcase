"""Observation records (RD4-2) and their comparison.

A worker writes one JSON object per line, only through the engine's record writer (the C driver's parent):
  {"vmc": 1, "side": "oracle"|"port", "c": <canary>, "b": <build sha256>}                      first line
  {"c": .., "b": .., "case": i, "rec": <hex>}                                                     one per step
  {"c": .., "b": .., "case": i, "done": true, "outcome": <class>, "us": <int>}                    the case ended
  {"c": .., "b": .., "end": true, "cases": n}                                                     last line
A step's own text comes from the child that runs the side's code, so the parent never splices it in: it is the hex of
one line, which must decode to a JSON object with exactly the keys step, call and obs. Every line must have exactly its
own key set, and no JSON object anywhere may repeat a key (the last duplicate would otherwise win).
Every line carries the canary of the build that produced it and that build's sha256. No JSON float may appear
anywhere in a record: doubles go as their 64-bit pattern, as the string "d:0x" plus 16 hex digits (the compare rule's
2.2: -0.0 and +0.0 differ; a NaN equals only the same bits). The end line must be there, and its count must equal the
number of cases on that side. The canary is drawn per build,
after the port's material is copied, and is never visible to the port's code.

The comparison reads two record files and nothing else. It is given no plug-in, build path or port material
(section P): it is the same for every mode.
"""
import json

SAME, DIFFERENT, OUT_OF_DOMAIN, INCONCLUSIVE = "SAME", "DIFFERENT", "OUT_OF_DOMAIN", "INCONCLUSIVE"
OUTCOMES = ("returned", "crashed", "timed out", "sanitizer")
MAX_LINE = 64 << 20


class RecordError(Exception):
    pass


def _pairs(kv):
    d = {}
    for k, v in kv:
        if k in d:
            raise RecordError(f"a repeated key {k!r}")
        d[k] = v
    return d


def _json(raw, where):
    try:
        return json.loads(raw, object_pairs_hook=_pairs)
    except RecordError as e:
        raise RecordError(f"{where}: {e}")
    except ValueError:
        raise RecordError(f"{where}: not JSON")


HEADER_KEYS, REC_KEYS = {"vmc", "side", "c", "b"}, {"c", "b", "case", "rec"}
DONE_KEYS, END_KEYS, INNER_KEYS = {"c", "b", "case", "done", "outcome", "us"}, {"c", "b", "end", "cases"}, {"step", "call", "obs"}
STOP_KEYS = END_KEYS | {"stopped", "timeouts"}      # HF erratum E2.2: the driver's parent stopped after K timeouts


class PortStopped(RecordError):
    """HF erratum E2.2: a port-side worker run stopped after K consecutive timeouts (a named FAIL, never INCONCLUSIVE)."""


def _no_float(v, where):
    if isinstance(v, float):
        raise RecordError(f"{where}: float in record: doubles go as bits")
    if isinstance(v, dict):
        for x in v.values():
            _no_float(x, where)
    elif isinstance(v, list):
        for x in v:
            _no_float(x, where)


def load(path, side, canary, build, forbidden_canaries=()):
    """The steps of one record file, checked line by line: {case: {"steps": {k: (call, obs)}, "done": bool}}.
    Any line with another canary or build, the other side's canary, or a malformed line is a RecordError."""
    cases, header, end = {}, False, None
    with open(path, "rb") as f:
        for n, raw in enumerate(f, 1):
            if len(raw) > MAX_LINE:
                raise RecordError(f"{side} record line {n}: over {MAX_LINE} bytes")
            r = _json(raw, f"{side} record line {n}")
            if not isinstance(r, dict):
                raise RecordError(f"{side} record line {n}: not an object")
            ks = set(r)
            if ks not in (HEADER_KEYS, REC_KEYS, DONE_KEYS, END_KEYS, STOP_KEYS):
                raise RecordError(f"{side} record line {n}: an unknown key set {sorted(ks)}")
            if ks == REC_KEYS:
                h = r["rec"]
                if type(h) is not str or len(h) % 2 or len(h) > MAX_LINE:
                    raise RecordError(f"{side} record line {n}: a bad rec")
                try:
                    inner = _json(bytes.fromhex(h), f"{side} record line {n} rec")
                except ValueError:
                    raise RecordError(f"{side} record line {n}: rec is not hex")
                if not isinstance(inner, dict) or set(inner) != INNER_KEYS:
                    raise RecordError(f"{side} record line {n}: rec must hold exactly step, call and obs")
                r = {"c": r["c"], "b": r["b"], "case": r["case"], **inner}
            c, b = r.get("c"), r.get("b")
            if c in forbidden_canaries:
                raise RecordError(f"{side} record line {n}: carries the other side's canary")
            if c != canary or b != build:
                raise RecordError(f"{side} record line {n}: wrong or missing canary or build")
            if end is not None:
                raise RecordError(f"{side} record line {n}: after the end line")
            if not header:
                if set(r) != HEADER_KEYS or r.get("vmc") != 1 or r.get("side") != side:
                    raise RecordError(f"{side} record line {n}: the first line is not this side's header")
                header = True
                continue
            if set(r) == HEADER_KEYS:
                raise RecordError(f"{side} record line {n}: a second header")
            if r.get("end") is True and set(r) == END_KEYS:
                end = r
                continue
            if (r.get("end") is True and set(r) == STOP_KEYS and type(r["stopped"]) is int and r["stopped"] > 0
                    and type(r["timeouts"]) is int and r["timeouts"] >= r["stopped"]):
                end = r
                continue
            if set(r) in (END_KEYS, STOP_KEYS):
                raise RecordError(f"{side} record line {n}: a bad end line")
            i = r.get("case")
            if type(i) is not int or i < 0:
                raise RecordError(f"{side} record line {n}: no case number (a non-negative int)")
            e = cases.setdefault(i, {"steps": {}, "done": False})
            if set(r) == DONE_KEYS:
                if r.get("done") is not True:
                    raise RecordError(f"{side} record line {n}: a bad done line")
                if e["done"]:
                    raise RecordError(f"{side} record line {n}: a case ended twice")
                e["done"] = True
                oc = r.get("outcome", "returned")
                if oc not in OUTCOMES:
                    raise RecordError(f"{side} record line {n}: an unknown outcome")
                e["outcome"] = oc
                us = r.get("us", 0)
                if type(us) is not int or us < 0:
                    raise RecordError(f"{side} record line {n}: a bad case time")
                e["us"] = us
                continue
            k = r.get("step")
            if type(k) is not int or k < 0 or k in e["steps"] or e["done"]:
                raise RecordError(f"{side} record line {n}: a bad, repeated or late step")
            if type(r.get("call")) is not str:
                raise RecordError(f"{side} record line {n}: the call is not a string")
            _no_float(r.get("obs"), f"{side} record line {n}")
            e["steps"][k] = (r.get("call"), r.get("obs"))
    if not header:
        raise RecordError(f"{side} record: no header")
    if end is None:
        raise RecordError(f"{side} record: no end line (truncated)")
    if end.get("cases") != len(cases):
        raise RecordError(f"{side} record: the end line counts {end.get('cases')!r} cases, the record has {len(cases)}")
    return cases, end


def case_sets(o, p, expected=None):
    """None when both sides cover the same cases (and, given the engine's expected count, exactly that many);
    else the reason, which makes the run INCONCLUSIVE and never PASS."""
    if set(o) != set(p):
        only_o, only_p = sorted(set(o) - set(p)), sorted(set(p) - set(o))
        return f"the two sides cover different cases (only the C: {only_o[:5]}; only the port: {only_p[:5]})"
    if expected is not None and len(o) != expected:
        return f"{len(o)} cases recorded, {expected} expected"
    return None


UNMAPPED = ["U"]      # the rule's 2.4: UNMAPPED on either side is DIFFERENT, even on both


def first_difference(a, b, path="obs", cub=None):
    """The path of the first field where a and b differ, or None. Lists compare position by position; dicts by key.
    A key "cub:<field>" is the rule's N1 class (C UB, e.g. valueint from a NaN): a difference there is not DIFFERENT;
    its path is appended to `cub` when a list is given."""
    if a == UNMAPPED or b == UNMAPPED:
        return path
    if type(a) is not type(b):
        return path
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}.{k}"
            if k.startswith(("cub:", "ng:")):      # the C-UB class (N1) and the toy's recorded, ungraded fields
                if a[k] != b[k] and cub is not None:
                    cub.append(f"{path}.{k}")
                continue
            d = first_difference(a[k], b[k], f"{path}.{k}", cub)
            if d:
                return d
        return None
    if isinstance(a, list):
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_difference(x, y, f"{path}[{i}]", cub)
            if d:
                return d
        return f"{path}[{min(len(a), len(b))}]" if len(a) != len(b) else None
    return None if a == b else path


def compare_case(o, p, o_outcome=None, p_outcome=None, cub=None):
    """One case: the oracle's and the port's steps, and each side's outcome class (returned, crashed, timed out,
    sanitizer; by default the case's own end line). Returns (verdict, detail). The case stops at its first divergence.
    A step the C skipped as outside the domain must be skipped by the port in the same words (the same driver)."""
    o_outcome = o_outcome or o.get("outcome", "returned")
    p_outcome = p_outcome or p.get("outcome", "returned")
    if o_outcome not in ("returned",):
        return OUT_OF_DOMAIN, f"the C {o_outcome}"
    for k in sorted(o["steps"]):
        if k not in p["steps"]:
            return DIFFERENT, f"step {k}: the port {p_outcome} before it ({o['steps'][k][0]})"
        (oc, oo), (pc, po) = o["steps"][k], p["steps"][k]
        if oc != pc:
            return INCONCLUSIVE, f"step {k}: the two workers ran different calls ({oc} / {pc})"
        d = first_difference(oo, po, cub=cub)
        if d:
            return DIFFERENT, f"step {k} {oc}: {d}"
    extra = sorted(set(p["steps"]) - set(o["steps"]))
    if extra:
        return INCONCLUSIVE, f"the port has steps the C does not ({extra[:5]})"
    if p_outcome != "returned":
        return DIFFERENT, f"the port {p_outcome} where the C returned"
    return SAME, ""


def skip_counts(cases):
    """{(call, reason): count} of the steps a side skipped as outside the domain (for the report: per function, so
    that coverage of a function cannot vanish into skips unseen)."""
    out = {}
    for e in cases.values():
        for call, obs in e["steps"].values():
            if isinstance(obs, dict) and "skip" in obs:
                k = (call, str(obs["skip"]))
                out[k] = out.get(k, 0) + 1
    return out
