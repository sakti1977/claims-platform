import copy
import os
import tempfile
import unittest
from datetime import datetime

from claims import Ledger, SimulatedClearinghouse
from x12_837i import build_837i, ledger_institutional_formatter

WHEN = datetime(2026, 11, 2, 9, 30)

CLAIM = {
    "hospital": "demo-hospital", "source": "ACCT2001", "revision": 1, "payer": "demo-payer",
    "service_date": "2026-10-28",
    "patient_control": "ACCT2001",
    "type": "I",
    "submitted_at": "2026-11-02T09:30",
    "submitter": {"name": "DEMO HOSPITAL", "id": "SUBMITTER01"},
    "receiver": {"name": "DEMO CLEARINGHOUSE", "id": "RECEIVER01"},
    "payer_identity": {"name": "DEMO PAYER", "id": "DEMOPAYER1"},
    "billing": {
        "name": "DEMO HOSPITAL", "npi": "1234567893", "taxonomy": "282N00000X",
        "tax_id": "123456789",
        "address": {"line1": "1 MAIN ST", "city": "SPRINGFIELD", "state": "IL", "zip": "62701"},
        "contact": {"name": "BILLING OFFICE", "phone": "5555551212"},
    },
    "subscriber": {"member_id": "MEM654321", "first": "JOHN", "last": "ROE",
                   "dob": "1948-03-02", "sex": "M"},
    "bill_type": "11",
    "statement_from": "2026-10-28",
    "statement_to": "2026-11-01",
    "admission_type": "1",
    "admission_source": "7",
    "patient_status": "01",
    "drg": "470",
    "diagnoses": ["I50.9", "E11.9", "N18.3"],
    "lines": [
        {"revenue_code": "0120", "units": 4, "cents": 90000, "service_date": "2026-10-28"},
        {"revenue_code": "0450", "code": "99285", "units": 1, "cents": 150000,
         "service_date": "2026-10-28"},
    ],
}


def segments(text):
    """Split one ST..SE transaction into its segments. Element separators are plain '*'."""
    return [seg.split("*") for seg in text.rstrip("~").split("~")]


def find(segs, tag):
    return [s for s in segs if s[0] == tag]


class Build837ITests(unittest.TestCase):
    def build(self, claim=CLAIM, **kwargs):
        return build_837i(claim, control="0042", when=WHEN, **kwargs)

    def test_transaction_uses_the_institutional_guide_and_closes_consistently(self):
        segs = segments(self.build())
        self.assertEqual(segs[0], ["ST", "837", "0042", "005010X223A2"])
        self.assertEqual(segs[-1][0], "SE")

    def test_claim_segment_carries_bill_type_qualifier_and_frequency(self):
        clm = find(segments(self.build()), "CLM")[0]
        self.assertEqual(clm[1], "ACCT2001")
        self.assertEqual(clm[2], "2400.00")
        self.assertEqual(clm[5], "11:A:1")

    def test_total_is_the_sum_of_lines_and_appears_only_in_clm02(self):
        segs = segments(self.build())
        self.assertEqual(find(segs, "CLM")[0][2], "2400.00")
        for sv2 in find(segs, "SV2"):
            self.assertNotEqual(sv2[3], "2400.00")

    def test_statement_dates_and_institutional_claim_code_are_present(self):
        segs = segments(self.build())
        self.assertIn(["DTP", "434", "RD8", "20261028-20261101"], segs)
        self.assertIn(["CL1", "1", "7", "01"], segs)

    def test_principal_and_other_diagnoses_and_drg(self):
        segs = segments(self.build())
        hi = find(segs, "HI")
        self.assertEqual(hi[0][1:], ["ABK:I509", "ABF:E119", "ABF:N183"])
        self.assertEqual(hi[1][1:], ["DR:470"])

    def test_drg_is_optional(self):
        claim = copy.deepcopy(CLAIM)
        del claim["drg"]
        segs = segments(self.build(claim))
        self.assertEqual(len(find(segs, "HI")), 1)

    def test_each_revenue_line_is_an_sv2_with_its_revenue_code_and_optional_hcpcs(self):
        segs = segments(self.build())
        self.assertEqual(find(segs, "LX"), [["LX", "1"], ["LX", "2"]])
        sv2 = find(segs, "SV2")
        self.assertEqual(sv2[0], ["SV2", "0120", "", "900.00", "UN", "4"])
        self.assertEqual(sv2[1], ["SV2", "0450", "HC:99285", "1500.00", "UN", "1"])

    def test_billing_provider_taxonomy_is_in_2000a(self):
        segs = segments(self.build())
        self.assertIn(["PRV", "BI", "PXC", "282N00000X"], segs)

    def test_replacement_names_the_payer_claim_number_and_uses_frequency_7(self):
        segs = segments(self.build(kind="replacement", payer_claim_number="PAYERCLM9"))
        self.assertEqual(find(segs, "CLM")[0][5], "11:A:7")
        self.assertIn(["REF", "F8", "PAYERCLM9"], segs)

    def test_void_uses_frequency_8(self):
        segs = segments(self.build(kind="void", payer_claim_number="PAYERCLM9"))
        self.assertEqual(find(segs, "CLM")[0][5], "11:A:8")

    def test_replacement_without_payer_claim_number_is_refused(self):
        with self.assertRaisesRegex(ValueError, "REF\\*F8"):
            self.build(kind="replacement")

    def test_bill_type_must_be_inpatient_outpatient_or_swing_bed(self):
        claim = copy.deepcopy(CLAIM)
        claim["bill_type"] = "12"
        with self.assertRaisesRegex(ValueError, "bill_type"):
            self.build(claim)

    def test_statement_dates_must_be_in_order(self):
        claim = copy.deepcopy(CLAIM)
        claim["statement_from"], claim["statement_to"] = "2026-11-05", "2026-11-01"
        with self.assertRaisesRegex(ValueError, "after statement_to"):
            self.build(claim)

    def test_cl1_fields_are_required(self):
        for field in ("admission_type", "admission_source", "patient_status"):
            claim = copy.deepcopy(CLAIM)
            del claim[field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.build(claim)

    def test_revenue_code_must_be_four_digits(self):
        claim = copy.deepcopy(CLAIM)
        claim["lines"][0]["revenue_code"] = "120"
        with self.assertRaisesRegex(ValueError, "revenue_code"):
            self.build(claim)

    def test_taxonomy_is_required_and_checked(self):
        claim = copy.deepcopy(CLAIM)
        claim["billing"]["taxonomy"] = "282N"
        with self.assertRaisesRegex(ValueError, "taxonomy"):
            self.build(claim)

    def test_drg_must_be_three_digits(self):
        claim = copy.deepcopy(CLAIM)
        claim["drg"] = "47"
        with self.assertRaisesRegex(ValueError, "drg"):
            self.build(claim)

    def test_separator_in_a_name_is_refused(self):
        claim = copy.deepcopy(CLAIM)
        claim["billing"]["name"] = "DEMO*HOSPITAL"
        with self.assertRaises(ValueError):
            self.build(claim)


class FormatterAndLedgerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        path = lambda name: os.path.join(self._tmp.name, name)
        self.ledger = Ledger(path("ledger.db"), formatter=ledger_institutional_formatter)
        self.addCleanup(self.ledger.db.close)
        self.gateway = SimulatedClearinghouse(path("gateway.db"))
        self.addCleanup(self.gateway.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate("demo-payer", "v1")

    def claim(self, **changes):
        claim = copy.deepcopy(CLAIM)
        claim.update(changes)
        return claim

    def test_dispatched_interchange_is_wrapped_for_005010X223A2(self):
        _, delivery = self.ledger.stage(self.ledger.intake(self.claim()))
        self.ledger.approve(delivery, "reviewer")  # $2,400 is over the human gate
        self.ledger.dispatch(delivery, self.gateway)
        body = self.ledger.db.execute("SELECT body FROM delivery WHERE id=?", (delivery,)).fetchone()[0]
        self.assertIn("GS*HC*SUBMITTER01*RECEIVER01", body)
        self.assertIn("005010X223A2", body)
        self.assertIn("ST*837*", body)

    def test_intake_refuses_an_incomplete_institutional_claim(self):
        with self.assertRaisesRegex(ValueError, "bill_type"):
            self.ledger.intake(self.claim(bill_type=None))

    def test_intake_refuses_a_professional_only_claim(self):
        claim = self.claim()
        del claim["bill_type"]
        with self.assertRaises(ValueError):
            self.ledger.intake(claim)


if __name__ == "__main__":
    unittest.main()
