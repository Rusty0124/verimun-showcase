"""The comparison step as its own process (RD4-2, section P, T-B13): it is given two record files, the two sides'
canaries and build sha256s, and the expected case count, and nothing else. It imports only the standard library and
verimun_check.records (no plug-in, no engine, no build code), loads no port code, opens nothing but the two record files
and Python's own files, and execs nothing. It prints one JSON object: the per-case verdicts, the ungraded fields, and
INCONCLUSIVE's reason if any.
Usage: python3 -I compare_proc.py <oracle records> <port records> <oracle canary> <oracle build> <port canary>
       <port build> <expected cases> [<reduction>]
The optional reduction names one of verimun_check.reduce.REDUCTIONS (standard library only), applied to both sides
after loading. An unknown name exits non-zero, so the run is INCONCLUSIVE, never a comparison without its rule."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from verimun_check import records, reduce  # noqa: E402


def main(argv):
    o_path, p_path, oc, ob, pc, pb, expected, *rest = argv
    if len(rest) > 1 or (rest and rest[0] not in reduce.REDUCTIONS):
        print(f"compare_proc: unknown reduction {rest}", file=sys.stderr)
        return 3
    try:
        o, _ = records.load(o_path, "oracle", oc, ob, forbidden_canaries=(pc,))
        p, _ = records.load(p_path, "port", pc, pb, forbidden_canaries=(oc,))
    except records.RecordError as e:
        print(json.dumps({"inconclusive": f"record error: {e}", "verdicts": {}, "cub": []}))
        return 0
    if rest:
        o, p = reduce.REDUCTIONS[rest[0]](o), reduce.REDUCTIONS[rest[0]](p)
    why = records.case_sets(o, p, int(expected) if expected != "-" else None)
    if why:
        print(json.dumps({"inconclusive": why, "verdicts": {}, "cub": []}))
        return 0
    cub, verdicts = [], {}
    for i in sorted(o):
        verdicts[i] = records.compare_case(o[i], p[i], cub=cub)
    print(json.dumps({"inconclusive": None, "verdicts": verdicts, "cub": cub}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
