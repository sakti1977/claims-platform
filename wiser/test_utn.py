import unittest
from datetime import date

from utn import (
    ClaimFormat,
    ClaimUtnCheck,
    ref_loop,
    render_837_ref,
    render_claim_field,
    validate_claim_utn,
    validate_utn,
)

GOOD = "ABCDEFGH123456"  # 14 characters


class ValidateUtnTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate_utn(GOOD), [])

    def test_empty(self):
        self.assertTrue(validate_utn(""))
        self.assertTrue(validate_utn(None))

    def test_wrong_length(self):
        self.assertTrue(validate_utn("ABC"))
        self.assertTrue(validate_utn(GOOD + "X"))

    def test_whitespace_and_spaces(self):
        self.assertTrue(validate_utn(" " + GOOD[:13]))
        self.assertTrue(validate_utn("ABCDEFGH 23456"))

    def test_non_ascii(self):
        self.assertTrue(validate_utn("ABCDEFGH12345é"))


class PlacementTests(unittest.TestCase):
    def test_837_ref_segment_is_clean(self):
        self.assertEqual(render_837_ref(GOOD), f"REF*G1*{GOOD}~")

    def test_ref_loop_claim_and_line_level(self):
        self.assertEqual(ref_loop(), "2300")
        self.assertEqual(ref_loop(line_level=True), "2400")

    def test_cms1500_positions(self):
        f = render_claim_field(ClaimFormat.CMS_1500, GOOD)
        self.assertEqual((f["start"], f["end"]), (1, 14))
        self.assertEqual(f["value"], GOOD)

    def test_ub04_positions(self):
        f = render_claim_field(ClaimFormat.UB_04, GOOD)
        self.assertEqual((f["start"], f["end"]), (19, 32))

    def test_fiss_input_positions(self):
        f = render_claim_field(ClaimFormat.FISS, GOOD)
        self.assertEqual((f["start"], f["end"]), (1, 18))

    def test_837_uses_segment_value(self):
        f = render_claim_field(ClaimFormat.X12_837P, GOOD)
        self.assertTrue(f["value"].startswith("REF*G1*"))

    def test_invalid_utn_rejected_on_render(self):
        with self.assertRaises(ValueError):
            render_claim_field(ClaimFormat.CMS_1500, "SHORT")


class ClaimValidationTests(unittest.TestCase):
    DECISION = date(2026, 3, 1)

    def check(self, **kw):
        base = dict(
            claim_format=ClaimFormat.X12_837P,
            utns_on_claim=(GOOD,),
            utn_required=True,
            decision_date=self.DECISION,
            date_of_service=date(2026, 3, 10),
        )
        base.update(kw)
        return ClaimUtnCheck(**base)

    def test_clean_claim_passes(self):
        self.assertEqual(validate_claim_utn(self.check()), [])

    def test_missing_utn_when_required(self):
        issues = validate_claim_utn(self.check(utns_on_claim=()))
        self.assertTrue(any("no UTN" in i for i in issues))

    def test_no_utn_and_not_required_passes(self):
        self.assertEqual(
            validate_claim_utn(self.check(utns_on_claim=(), utn_required=False)), []
        )

    def test_utn_on_out_of_scope_claim_flagged(self):
        issues = validate_claim_utn(self.check(utn_required=False))
        self.assertTrue(any("not flagged" in i for i in issues))

    def test_two_utns_flagged(self):
        issues = validate_claim_utn(self.check(utns_on_claim=(GOOD, GOOD)))
        self.assertTrue(any("one per claim" in i for i in issues))

    def test_validity_boundary_day_120_ok(self):
        dos = date(2026, 3, 1).fromordinal(self.DECISION.toordinal() + 120)
        self.assertEqual(validate_claim_utn(self.check(date_of_service=dos)), [])

    def test_validity_boundary_day_121_flagged(self):
        dos = date.fromordinal(self.DECISION.toordinal() + 121)
        issues = validate_claim_utn(self.check(date_of_service=dos))
        self.assertTrue(any("validity window" in i for i in issues))

    def test_service_before_decision_flagged(self):
        issues = validate_claim_utn(self.check(date_of_service=date(2026, 2, 1)))
        self.assertTrue(any("precedes" in i for i in issues))

    def test_missing_dates_flagged_when_utn_present(self):
        issues = validate_claim_utn(self.check(decision_date=None))
        self.assertTrue(any("Cannot check" in i for i in issues))


if __name__ == "__main__":
    unittest.main()
