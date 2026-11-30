"""Regression tests pinned to the CMS WISeR Provider & Supplier Guide, Version 7.0 (July 24, 2026).

Each test cites the guide item it checks. See docs/cms_verification.md for the full record.
"""
import unittest
from datetime import date

from scope import ScopeStatus, evaluate_line

TX = "TX"
JAN_15 = date(2026, 1, 15)
MAR = date(2026, 3, 10)


class CmsVerificationTest(unittest.TestCase):
    def test_services_before_model_start_are_out_of_scope(self):
        # Guide section 1.4: services on or after January 15, 2026
        r = evaluate_line("64568", state=TX, date_of_service=date(2026, 1, 14),
                          diagnoses=frozenset({"G40.219"}))
        self.assertEqual(ScopeStatus.OUT_OF_SCOPE, r.status)

    def test_services_on_model_start_are_in_scope(self):
        r = evaluate_line("64568", state=TX, date_of_service=JAN_15,
                          diagnoses=frozenset({"G40.219"}))
        self.assertEqual(ScopeStatus.IN_SCOPE, r.status)

    def test_epidural_codes_need_lcd_review(self):
        # Table A10: indications are in LCDs L39015, L39240, L36920, not in Appendix B
        for code in ("62321", "62323", "64479", "64480", "64483", "64484"):
            r = evaluate_line(code, state=TX, date_of_service=MAR, diagnoses=frozenset({"M54.5"}))
            self.assertEqual(ScopeStatus.NEEDS_REVIEW, r.status, code)

    def test_skin_substitute_hcpcs_15271_to_15278_are_listed(self):
        # Table A13 lists 15271 to 15278. C5271 to C5278 were removed.
        r = evaluate_line("15271", state=TX, date_of_service=MAR,
                          diagnoses=frozenset({"E11.621"}))
        self.assertEqual(ScopeStatus.IN_SCOPE, r.status)
        r = evaluate_line("C5271", state=TX, date_of_service=MAR,
                          diagnoses=frozenset({"E11.621"}))
        self.assertEqual(ScopeStatus.OUT_OF_SCOPE, r.status)

    def test_sacral_64561_needs_paired_64590(self):
        # Table A7 footnote (a): 64561 is in scope only when billed with 64590
        r = evaluate_line("64561", state=TX, date_of_service=MAR,
                          diagnoses=frozenset({"N39.41"}))
        self.assertEqual(ScopeStatus.OUT_OF_SCOPE, r.status)
        r = evaluate_line("64561", state=TX, date_of_service=MAR,
                          diagnoses=frozenset({"N39.41"}), billed_codes=frozenset({"64590"}))
        self.assertEqual(ScopeStatus.IN_SCOPE, r.status)

    def test_sacral_64581_is_listed_with_appendix_b_indication(self):
        # Table A7 lists 64581 with no paired code; indication must be in Table B2
        r = evaluate_line("64581", state=TX, date_of_service=MAR,
                          diagnoses=frozenset({"R33.8"}))
        self.assertEqual(ScopeStatus.IN_SCOPE, r.status)

    def test_vagus_exclusion_for_obstructive_sleep_apnea_holds(self):
        # Guide section 6.2.12 footnote 20 and Table B1 note: G47.33 removed
        r = evaluate_line("64568", state=TX, date_of_service=MAR,
                          diagnoses=frozenset({"G40.219", "G47.33"}))
        self.assertEqual(ScopeStatus.OUT_OF_SCOPE, r.status)

    def test_cervical_fusion_and_hypoglossal_have_no_lcd_footnote(self):
        # Tables A11 and A12 have no LCD footnote; LCD numbers appear only in the table titles.
        # So these codes stay in scope by code, not routed to review.
        for code in ("22554", "64582"):
            r = evaluate_line(code, state=TX, date_of_service=date(2026, 5, 1))
            self.assertEqual(ScopeStatus.IN_SCOPE, r.status, code)

    def test_22585_is_not_in_scope(self):
        # Version 3.0 history and Appendix A: CPT 22585 removed
        r = evaluate_line("22585", state=TX, date_of_service=MAR)
        self.assertEqual(ScopeStatus.OUT_OF_SCOPE, r.status)

    def test_hypoglossal_c_codes_before_april_6_are_out(self):
        # Appendix A Table A12: C8007 and C8011 apply from April 6, 2026
        r = evaluate_line("C8007", state=TX, date_of_service=date(2026, 4, 5))
        self.assertEqual(ScopeStatus.OUT_OF_SCOPE, r.status)


if __name__ == "__main__":
    unittest.main()
