"""Per-library reductions the comparison process applies to both sides' loaded records before comparing (DRAFT).

Standard library only, and nothing from verimun_check but this file: compare_proc imports it (T-B13), and
test_separation's static check covers it as it covers records.py. Each reduction changes records in place and
returns them. The comparison rule that names it says why it holds.
  - stb: the stb_image rule's recorded-only fields (r5 §1 OPEN-I; r5 §3 and its erratum E1): the callback traffic "cb"
    leaves each step's observation, and <end>'s "alloc_null" moves to the case as e["alloc_null"] (the C's count marks
    the case in check_stb; the port's is recorded only). check_stb.graded is this function.
"""


def stb(cases):
    for e in cases.values():
        for k, (call, obs) in list(e["steps"].items()):
            if isinstance(obs, dict) and "cb" in obs:
                obs = {x: v for x, v in obs.items() if x != "cb"}
                e["steps"][k] = (call, obs)
            if call == "<end>" and isinstance(obs, dict) and "alloc_null" in obs:
                e["alloc_null"] = obs["alloc_null"]
                e["steps"][k] = (call, {x: v for x, v in obs.items() if x != "alloc_null"})
    return cases


REDUCTIONS = {"stb": stb}
