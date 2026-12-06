import unittest
from datetime import date

from timely_filing import NoRule, RULES, filing_deadline, find_rule


class TimelyFilingDemoTests(unittest.TestCase):
    def test_medicare_counts_365_days_from_service(self):
        rule = find_rule("Medicare", "medicare")
        self.assertEqual(filing_deadline(rule, service_date=date(2026, 1, 5)), date(2027, 1, 5))

    def test_cigna_consecutive_days_count_from_last_service(self):
        rule = find_rule("Cigna", "commercial", "participating")
        deadline = filing_deadline(rule, service_date=date(2026, 3, 1),
                                   last_service_date=date(2026, 3, 10))
        self.assertEqual(deadline, date(2026, 6, 8))

    def test_state_specific_row_wins_over_national(self):
        rule = find_rule("Anthem", "commercial", "participating", "CA")
        self.assertEqual(rule.days, 180)
        rule = find_rule("Anthem", "commercial", "participating", "IN")
        self.assertEqual(rule.days, 90)

    def test_out_of_network_uses_its_own_limit(self):
        self.assertEqual(find_rule("Cigna", "commercial", "non_participating").days, 180)

    def test_missing_figure_raises_instead_of_guessing(self):
        with self.assertRaises(NoRule):
            find_rule("Aetna", "commercial", "participating", "TX")
        with self.assertRaises(NoRule):
            find_rule("Humana", "commercial")

    def test_unknown_payer_raises(self):
        with self.assertRaises(NoRule):
            find_rule("Nobody Health", "commercial")

    def test_every_row_declares_status_and_source(self):
        for rule in RULES:
            self.assertIn(rule.status, {"sourced", "aggregator", "missing"}, rule.payer)
            self.assertTrue(rule.source, rule.payer)
            if rule.days is None:
                self.assertEqual(rule.status, "missing", rule.payer)


if __name__ == "__main__":
    unittest.main()
