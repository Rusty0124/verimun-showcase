"""BV1.16 (check.bv1_16): no region measured is a FAIL; an uncovered region on BV1's list is exempt and the exemption is
reported with its reason; one not on the list is a FAIL; without a list nothing is graded."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from verimun_check import check  # noqa: E402


class BV116(unittest.TestCase):
    def test_no_region_measured_fails(self):
        _, fails = check.bv1_16({"regions": 0, "covered": 0, "uncovered": [], "keys": []}, {})
        self.assertTrue(any("measured no region" in f for f in fails))

    def test_listed_exempt_unlisted_fails(self):
        res = {"regions": 10, "covered": 8, "uncovered": [("lib.rs", 1, 1, 1, 5, "a"), ("lib.rs", 2, 1, 2, 5, "b")],
               "keys": [("f", "return None", 0), ("g", "x", 0)]}
        lines, fails = check.bv1_16(res, {("f", "return None", 0): "allocation failure"})
        self.assertTrue(any("exempt by BV1's list" in l and "allocation failure" in l for l in lines))
        self.assertEqual(len(fails), 1)
        self.assertIn("in g", fails[0])

    def test_no_list_records_only(self):
        res = {"regions": 3, "covered": 2, "uncovered": [("lib.rs", 1, 1, 1, 5, "a")], "keys": [("f", "t", 0)]}
        self.assertEqual(check.bv1_16(res, None)[1], [])


if __name__ == "__main__":
    unittest.main()


class ProbeMasks(unittest.TestCase):
    """Amendment 1 (3) and the practice dry run 2's finding: unclaimed on NotTranslated (bits 0-15), and the probe goes on
    until every core function is reached (a NotTranslated or an answer, bits 16+)."""

    def test_claim_and_reach(self):
        from verimun_check.ports import bundle
        b = bundle.BITS
        nt_item = 1 << b["cJSON_GetArrayItem"]
        ok_size = 1 << (16 + b["cJSON_GetArraySize"])
        claimed, _ = bundle.claimed_from_masks([nt_item, ok_size])
        self.assertNotIn("cJSON_GetArrayItem", claimed)
        self.assertIn("cJSON_GetArraySize", claimed)
        un = bundle.unreached_from_masks([nt_item, ok_size])
        self.assertNotIn("cJSON_GetArrayItem", un)
        self.assertNotIn("cJSON_GetArraySize", un)
        self.assertIn("cJSON_Version", un)
        every = 0
        for v in set(b.values()):      # the ten Is* functions share one bit (type_tests)
            every |= 1 << (16 + v)
        self.assertEqual(bundle.unreached_from_masks([every]), [])
