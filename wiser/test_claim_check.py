import unittest
from datetime import date

from claim_check import Claim, ClaimLine, Verdict, check_claim
from utn import ClaimFormat

GOOD = "ABCDEFGH123456"
DECISION = date(2026, 3, 1)
DOS = date(2026, 3, 10)
DX_VNS = frozenset({"G40.219"})
DX_NONE = frozenset({"Z00.00"})


def claim(lines, **kw):
    base = dict(
        claim_format=ClaimFormat.X12_837P,
        state="OH",
        lines=tuple(lines),
        diagnoses=DX_NONE,
        utns=(GOOD,),
        decision_date=DECISION,
    )
    base.update(kw)
    return Claim(**base)


def line(hcpcs, dos=DOS):
    return ClaimLine(hcpcs, dos)


class EndToEndTests(unittest.TestCase):
    def test_in_scope_with_valid_utn_is_ready(self):
        v = check_claim(claim([line("63655")]))
        self.assertEqual(v.verdict, Verdict.READY)
        self.assertTrue(v.utn_required)
        self.assertEqual(v.issues, ())

    def test_in_scope_missing_utn_is_blocked(self):
        v = check_claim(claim([line("63655")], utns=()))
        self.assertEqual(v.verdict, Verdict.BLOCKED)
        self.assertTrue(any("no UTN" in i for i in v.issues))

    def test_out_of_scope_no_utn_is_ready(self):
        v = check_claim(claim([line("99213")], utns=()))
        self.assertEqual(v.verdict, Verdict.READY)
        self.assertFalse(v.utn_required)

    def test_out_of_scope_with_utn_is_blocked(self):
        v = check_claim(claim([line("99213")]))
        self.assertEqual(v.verdict, Verdict.BLOCKED)
        self.assertTrue(any("not flagged" in i for i in v.issues))
        self.assertFalse(any("validity" in i for i in v.issues))

    def test_undecided_line_without_utn_is_needs_review(self):
        # Vagus nerve stimulation with no diagnoses cannot be decided yet.
        v = check_claim(claim([line("64568")], diagnoses=frozenset(), utns=()))
        self.assertEqual(v.verdict, Verdict.NEEDS_REVIEW)
        self.assertTrue(any("could not be decided" in i for i in v.issues))

    def test_blocking_issue_outranks_needs_review(self):
        v = check_claim(claim([line("64568"), line("63655")],
                              diagnoses=frozenset(), utns=()))
        self.assertEqual(v.verdict, Verdict.BLOCKED)


class ClaimLevelTests(unittest.TestCase):
    def test_one_in_scope_line_makes_claim_require_utn(self):
        v = check_claim(claim([line("99213"), line("63655")], utns=()))
        self.assertTrue(v.utn_required)
        self.assertEqual(v.verdict, Verdict.BLOCKED)

    def test_two_utns_blocked(self):
        v = check_claim(claim([line("63655")], utns=(GOOD, GOOD)))
        self.assertEqual(v.verdict, Verdict.BLOCKED)
        self.assertTrue(any("one per claim" in i for i in v.issues))

    def test_malformed_utn_blocked(self):
        v = check_claim(claim([line("63655")], utns=("SHORT",)))
        self.assertEqual(v.verdict, Verdict.BLOCKED)


class ValidityWindowTests(unittest.TestCase):
    def test_latest_in_scope_date_outside_window_blocked(self):
        late = date.fromordinal(DECISION.toordinal() + 121)
        v = check_claim(claim([line("63655", DOS), line("63655", late)]))
        self.assertEqual(v.verdict, Verdict.BLOCKED)
        self.assertTrue(any("validity window" in i for i in v.issues))

    def test_day_120_boundary_ok(self):
        edge = date.fromordinal(DECISION.toordinal() + 120)
        v = check_claim(claim([line("63655", DOS), line("63655", edge)]))
        self.assertEqual(v.verdict, Verdict.READY)

    def test_service_before_decision_blocked(self):
        v = check_claim(claim([line("63655", date(2026, 2, 1))]))
        self.assertEqual(v.verdict, Verdict.BLOCKED)
        self.assertTrue(any("precedes" in i for i in v.issues))

    def test_out_of_window_out_of_scope_line_does_not_block(self):
        late = date.fromordinal(DECISION.toordinal() + 200)
        v = check_claim(claim([line("63655", DOS), line("99213", late)]))
        self.assertEqual(v.verdict, Verdict.READY)


class AppendixBIntegrationTests(unittest.TestCase):
    def test_vagus_with_table_b1_dx_and_utn_is_ready(self):
        v = check_claim(claim([line("64568")], diagnoses=DX_VNS))
        self.assertEqual(v.verdict, Verdict.READY)

    def test_vagus_without_indication_is_out_so_utn_blocked(self):
        v = check_claim(claim([line("64568")], diagnoses=DX_NONE))
        self.assertEqual(v.verdict, Verdict.BLOCKED)
        self.assertFalse(v.utn_required)

    def test_skin_substitute_wrong_state_blocked_with_utn(self):
        v = check_claim(claim([line("15275")], state="WA",
                              diagnoses=frozenset({"I87.011"})))
        self.assertEqual(v.verdict, Verdict.BLOCKED)

    def test_skin_substitute_in_state_with_b3_dx_ready(self):
        v = check_claim(claim([line("15275")], state="TX",
                              diagnoses=frozenset({"I87.011"})))
        self.assertEqual(v.verdict, Verdict.READY)


class ResultShapeTests(unittest.TestCase):
    def test_line_results_cover_every_line(self):
        v = check_claim(claim([line("63655"), line("99213")]))
        self.assertEqual(len(v.line_results), 2)
        self.assertEqual([l.hcpcs for l, _ in v.line_results], ["63655", "99213"])
        self.assertEqual([l.hcpcs for l in v.in_scope_lines], ["63655"])


if __name__ == "__main__":
    unittest.main()
