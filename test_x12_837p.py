import copy
import unittest
from datetime import datetime

from x12 import envelope, parse_envelope, safe
from x12_837p import MAX_LINES, build_837p, npi_valid

WHEN = datetime(2026, 11, 1, 9, 30)

CLAIM = {
    "patient_control": "ACCT1001",
    "submitter": {"name": "DEMO HOSPITAL", "id": "SUBMITTER01"},
    "receiver": {"name": "DEMO CLEARINGHOUSE", "id": "RECEIVER01"},
    "payer_identity": {"name": "DEMO PAYER", "id": "DEMOPAYER1"},
    "billing": {
        "name": "DEMO HOSPITAL CLINIC",
        "npi": "1234567893",
        "tax_id": "123456789",
        "address": {"line1": "1 MAIN ST", "city": "SPRINGFIELD", "state": "IL", "zip": "62701"},
        "contact": {"name": "BILLING OFFICE", "phone": "(555) 555-1212"},
    },
    "subscriber": {"member_id": "MEM123456", "first": "JANE", "last": "DOE",
                   "dob": "1960-05-14", "sex": "F"},
    "place_of_service": "11",
    "diagnoses": ["E11.9", "I10"],
    "lines": [{"code": "99213", "units": 1, "cents": 7500, "service_date": "2026-11-01"}],
}


def build(claim=None, **kwargs):
    options = {"control": "0001", "when": WHEN}
    options.update(kwargs)
    return build_837p(copy.deepcopy(claim or CLAIM), **options)


def segment_ids(text):
    return [segment.split("*")[0] for segment in text[:-1].split("~")]


class BuildTests(unittest.TestCase):
    def test_segment_order_follows_the_loops(self):
        self.assertEqual(
            segment_ids(build()),
            ["ST", "BHT", "NM1", "PER", "NM1", "HL", "NM1", "N3", "N4", "REF",
             "HL", "SBR", "NM1", "DMG", "NM1", "CLM", "HI", "LX", "SV1", "DTP", "SE"],
        )

    def test_hierarchy_and_provider_codes(self):
        text = build()
        self.assertIn("HL*1**20*1~", text)
        self.assertIn("HL*2*1*22*0~", text)
        self.assertIn("NM1*85*2*DEMO HOSPITAL CLINIC*****XX*1234567893~", text)
        self.assertIn("NM1*IL*1*DOE*JANE****MI*MEM123456~", text)
        self.assertIn("NM1*PR*2*DEMO PAYER*****PI*DEMOPAYER1~", text)

    def test_claim_segment_carries_place_of_service_and_frequency(self):
        clm = [s for s in build().split("~") if s.startswith("CLM*")][0]
        self.assertEqual(clm, "CLM*ACCT1001*75.00***11:B:1*Y*A*Y*Y")

    def test_se01_counts_every_segment_including_st_and_se(self):
        text = build()
        segments = text[:-1].split("~")
        se = segments[-1].split("*")
        self.assertEqual(int(se[1]), len(segments))
        self.assertEqual(se[2], "0001")

    def test_diagnoses_are_normalised_and_principal_is_first(self):
        text = build()
        self.assertIn("HI*ABK:E119*ABF:I10~", text)

    def test_service_line_uses_units_and_pointer(self):
        self.assertIn("LX*1~", build())
        self.assertIn("SV1*HC:99213*75.00*UN*1***1~", build())
        self.assertIn("DTP*472*D8*20261101~", build())

    def test_multiple_lines_are_numbered_and_totalled(self):
        claim = copy.deepcopy(CLAIM)
        claim["lines"].append({"code": "36415", "units": 2, "cents": 1250, "service_date": "2026-11-02"})
        text = build(claim)
        self.assertIn("CLM*ACCT1001*87.50", text)
        self.assertIn("LX*2~", text)
        self.assertIn("SV1*HC:36415*12.50*UN*2***1~", text)

    def test_replacement_names_the_payer_claim_number(self):
        text = build(kind="replacement", payer_claim_number="PAYERCLM99")
        self.assertIn("CLM*ACCT1001*75.00***11:B:7*", text)
        self.assertIn("REF*F8*PAYERCLM99~", text)
        segments = text[:-1].split("~")
        self.assertLess(segments.index("CLM*ACCT1001*75.00***11:B:7*Y*A*Y*Y"), segments.index("REF*F8*PAYERCLM99"))

    def test_void_uses_frequency_eight(self):
        text = build(kind="void", payer_claim_number="PAYERCLM99")
        self.assertIn("11:B:8", text)

    def test_replacement_without_payer_claim_number_is_refused(self):
        with self.assertRaisesRegex(ValueError, "REF\\*F8"):
            build(kind="replacement")

    def test_output_wraps_in_a_valid_envelope(self):
        tx = build()
        text = envelope([tx], sender="DEMOSENDER", receiver="DEMOPAYER", when=WHEN, control=1)
        parsed = parse_envelope(text)
        self.assertEqual(parsed["transactions"][0][0], ["ST", "837", "0001", "005010X222A1"])


class ValidationTests(unittest.TestCase):
    def assertRefused(self, mutate, message):
        claim = copy.deepcopy(CLAIM)
        mutate(claim)
        with self.assertRaisesRegex(ValueError, message):
            build(claim)

    def test_npi_check_digit(self):
        self.assertTrue(npi_valid("1234567893"))
        self.assertFalse(npi_valid("1234567891"))
        self.assertFalse(npi_valid("12345"))

    def test_bad_npi_is_refused(self):
        self.assertRefused(lambda c: c["billing"].update(npi="1234567891"), "NPI")

    def test_missing_subscriber_member_id_is_refused(self):
        self.assertRefused(lambda c: c["subscriber"].pop("member_id"), "subscriber.member_id")

    def test_bad_sex_code_is_refused(self):
        self.assertRefused(lambda c: c["subscriber"].update(sex="X"), "sex")

    def test_bad_date_of_birth_is_refused(self):
        self.assertRefused(lambda c: c["subscriber"].update(dob="14/05/1960"), "YYYY-MM-DD")

    def test_invalid_icd_code_is_refused(self):
        self.assertRefused(lambda c: c.update(diagnoses=["E11.9", "not a code"]), "ICD-10")

    def test_too_many_diagnoses_is_refused(self):
        self.assertRefused(lambda c: c.update(diagnoses=["I10"] * 13), "diagnoses")

    def test_too_many_lines_is_refused(self):
        line = {"code": "99213", "units": 1, "cents": 100, "service_date": "2026-11-01"}
        self.assertRefused(lambda c: c.update(lines=[line] * (MAX_LINES + 1)), "service lines")

    def test_zero_units_is_refused(self):
        self.assertRefused(lambda c: c["lines"][0].update(units=0), "units")

    def test_fractional_cents_are_refused(self):
        self.assertRefused(lambda c: c["lines"][0].update(cents=75.5), "cents")

    def test_reserved_separator_in_name_is_refused(self):
        self.assertRefused(lambda c: c["payer_identity"].update(name="DEMO*PAYER"), "reserved separator")

    def test_patient_control_over_twenty_characters_is_refused(self):
        self.assertRefused(lambda c: c.update(patient_control="X" * 21), "20 characters")

    def test_bad_control_number_is_refused(self):
        with self.assertRaisesRegex(ValueError, "four digits"):
            build(control="12")

    def test_unknown_kind_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Unknown claim kind"):
            build(kind="rebill")

    def test_safe_is_shared_with_x12(self):
        self.assertEqual(safe("ok"), "ok")
        with self.assertRaises(ValueError):
            safe("a~b")


if __name__ == "__main__":
    unittest.main()
