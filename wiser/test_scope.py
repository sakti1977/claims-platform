import unittest
from datetime import date

from appendix_b import TABLE_B1_VNS, TABLE_B2_SACRAL, TABLE_B3_SKIN_SUBSTITUTE
from scope import ScopeStatus, evaluate_line

JAN = date(2026, 2, 1)
MAY = date(2026, 5, 1)


class BasicScopeTests(unittest.TestCase):
    def test_simple_in_scope(self):
        r = evaluate_line("63655", state="OH", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.IN_SCOPE)
        self.assertTrue(r.utn_required)

    def test_non_participant_state_out(self):
        r = evaluate_line("63655", state="FL", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertFalse(r.utn_required)

    def test_state_case_insensitive(self):
        self.assertEqual(evaluate_line("63655", state="oh", date_of_service=JAN).status,
                         ScopeStatus.IN_SCOPE)

    def test_unlisted_code_out(self):
        r = evaluate_line("99213", state="TX", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertIsNone(r.category)

    def test_knee_arthroscopy_decided_without_appendix_b(self):
        # No Appendix B table covers 29877, so state and code are enough.
        r = evaluate_line("29877", state="AZ", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.IN_SCOPE)

    def test_deferred_categories_have_no_rule(self):
        # DBS was deferred in April 2026; its codes must not match an active rule.
        r = evaluate_line("61863", state="TX", date_of_service=MAY)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)

    def test_utn_required_only_for_in_scope(self):
        self.assertTrue(evaluate_line("63655", state="OH", date_of_service=JAN).utn_required)
        self.assertFalse(evaluate_line("64568", state="OH", date_of_service=JAN).utn_required)


class SkinSubstituteTests(unittest.TestCase):
    def test_only_four_states(self):
        dx = frozenset({"E11.621"})
        self.assertEqual(evaluate_line("15275", state="NJ", date_of_service=JAN,
                                       diagnoses=dx).status, ScopeStatus.IN_SCOPE)
        r = evaluate_line("15275", state="WA", date_of_service=JAN, diagnoses=dx)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertIn("only in scope", r.reason)

    def test_requires_appendix_b_diagnosis(self):
        r = evaluate_line("15275", state="TX", date_of_service=JAN,
                          diagnoses=frozenset({"Z00.00"}))
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertIn("Appendix B", r.reason)

    def test_appendix_b_diagnosis_in_scope(self):
        r = evaluate_line("15275", state="TX", date_of_service=JAN,
                          diagnoses=frozenset({"I87.011", "Z99.9"}))
        self.assertEqual(r.status, ScopeStatus.IN_SCOPE)

    def test_no_diagnoses_needs_review(self):
        r = evaluate_line("15275", state="TX", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.NEEDS_REVIEW)
        self.assertFalse(r.utn_required)


class SacralTests(unittest.TestCase):
    def test_64561_requires_64590(self):
        dx = frozenset({"N39.41"})
        self.assertEqual(evaluate_line("64561", state="TX", date_of_service=JAN,
                                       diagnoses=dx).status, ScopeStatus.OUT_OF_SCOPE)
        self.assertEqual(evaluate_line("64561", state="TX", date_of_service=JAN,
                                       diagnoses=dx, billed_codes=frozenset({"64561", "64590"})
                                       ).status, ScopeStatus.IN_SCOPE)

    def test_64581_requires_table_b2_dx(self):
        self.assertEqual(evaluate_line("64581", state="TX", date_of_service=JAN,
                                       diagnoses=frozenset({"R35.0"})).status,
                         ScopeStatus.IN_SCOPE)
        self.assertEqual(evaluate_line("64581", state="TX", date_of_service=JAN,
                                       diagnoses=frozenset({"Z00.00"})).status,
                         ScopeStatus.OUT_OF_SCOPE)


class HypoglossalTests(unittest.TestCase):
    def test_c_codes_effective_date(self):
        before = evaluate_line("C8007", state="TX", date_of_service=date(2026, 4, 5))
        after = evaluate_line("C8007", state="TX", date_of_service=date(2026, 4, 6))
        self.assertEqual(before.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertEqual(after.status, ScopeStatus.IN_SCOPE)


class VagusTests(unittest.TestCase):
    def test_no_diagnoses_needs_review(self):
        r = evaluate_line("64568", state="TX", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.NEEDS_REVIEW)

    def test_table_b1_dx_in_scope(self):
        r = evaluate_line("64568", state="TX", date_of_service=JAN,
                          diagnoses=frozenset({"G40.219"}))
        self.assertEqual(r.status, ScopeStatus.IN_SCOPE)

    def test_non_indication_dx_out(self):
        r = evaluate_line("64568", state="TX", date_of_service=JAN,
                          diagnoses=frozenset({"Z00.00"}))
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)

    def test_g47_33_excluded_even_with_indication(self):
        r = evaluate_line("64568", state="TX", date_of_service=JAN,
                          diagnoses=frozenset({"G47.33", "G40.219"}))
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertIn("excluded", r.reason)


class AppendixBTableTests(unittest.TestCase):
    def test_tables_present_and_nonempty(self):
        self.assertEqual(len(TABLE_B1_VNS), 14)
        self.assertEqual(len(TABLE_B2_SACRAL), 9)
        self.assertGreater(len(TABLE_B3_SKIN_SUBSTITUTE), 30)

    def test_removed_codes_not_present(self):
        self.assertNotIn("G47.33", TABLE_B1_VNS)
        self.assertFalse(any(c.startswith("L97.") for c in TABLE_B3_SKIN_SUBSTITUTE))


if __name__ == "__main__":
    unittest.main()
