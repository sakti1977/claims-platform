import unittest
from datetime import date

from scope import ScopeStatus, evaluate_line

JAN = date(2026, 2, 1)
APR_AFTER = date(2026, 5, 1)


class ScopeTests(unittest.TestCase):
    def test_simple_in_scope(self):
        r = evaluate_line("63655", state="OH", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.IN_SCOPE)
        self.assertTrue(r.utn_required)

    def test_non_participant_state_out(self):
        r = evaluate_line("63655", state="FL", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertFalse(r.utn_required)

    def test_state_case_insensitive(self):
        r = evaluate_line("63655", state="oh", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.IN_SCOPE)

    def test_unlisted_code_out(self):
        r = evaluate_line("99213", state="TX", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertIsNone(r.category)

    def test_skin_substitute_only_four_states(self):
        self.assertEqual(
            evaluate_line("15275", state="NJ", date_of_service=JAN).status,
            ScopeStatus.IN_SCOPE,
        )
        r = evaluate_line("15275", state="WA", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertIn("only in scope", r.reason)

    def test_sacral_64561_requires_64590(self):
        r = evaluate_line("64561", state="TX", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        r = evaluate_line("64561", state="TX", date_of_service=JAN,
                          billed_codes=frozenset({"64561", "64590"}))
        self.assertEqual(r.status, ScopeStatus.IN_SCOPE)

    def test_hypoglossal_c_codes_effective_date(self):
        before = evaluate_line("C8007", state="TX", date_of_service=date(2026, 4, 5))
        after = evaluate_line("C8007", state="TX", date_of_service=date(2026, 4, 6))
        self.assertEqual(before.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertEqual(after.status, ScopeStatus.IN_SCOPE)

    def test_vagus_needs_indication_list(self):
        r = evaluate_line("64568", state="TX", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.NEEDS_REVIEW)
        self.assertFalse(r.utn_required)

    def test_vagus_with_indication_in_scope(self):
        r = evaluate_line("64568", state="TX", date_of_service=JAN,
                          diagnoses=frozenset({"G47.30"}),
                          indication_codes=frozenset({"G47.30"}))
        self.assertEqual(r.status, ScopeStatus.IN_SCOPE)

    def test_vagus_without_indication_out(self):
        r = evaluate_line("64568", state="TX", date_of_service=JAN,
                          diagnoses=frozenset({"Z00.00"}),
                          indication_codes=frozenset({"G47.30"}))
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)

    def test_vagus_with_g47_33_excluded_even_with_indication(self):
        r = evaluate_line("64568", state="TX", date_of_service=JAN,
                          diagnoses=frozenset({"G47.33", "G47.30"}),
                          indication_codes=frozenset({"G47.30"}))
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)
        self.assertIn("excluded", r.reason)

    def test_knee_arthroscopy_needs_review_until_indications_supplied(self):
        r = evaluate_line("29877", state="AZ", date_of_service=JAN)
        self.assertEqual(r.status, ScopeStatus.NEEDS_REVIEW)

    def test_deferred_categories_have_no_rule(self):
        # DBS and PILD were deferred in April 2026; their codes must not match an active rule.
        r = evaluate_line("61863", state="TX", date_of_service=APR_AFTER)
        self.assertEqual(r.status, ScopeStatus.OUT_OF_SCOPE)

    def test_utn_required_only_for_in_scope(self):
        self.assertTrue(evaluate_line("63655", state="OH", date_of_service=JAN).utn_required)
        self.assertFalse(evaluate_line("64568", state="OH", date_of_service=JAN).utn_required)


if __name__ == "__main__":
    unittest.main()
