import copy
import os
import tempfile
import unittest
from datetime import datetime

from claims import Ledger, SimulatedClearinghouse
from x12 import build_999, envelope, parse_envelope
from x12_837p import ledger_formatter
from x12_responses import parse_277ca, parse_835, receive_responses

WHEN = datetime(2026, 11, 2, 9, 30)
PAYER = "demo-payer"


def tx_277(patient, category, payer_number=None, control="0001", extra_patients=()):
    segs = [
        f"ST*277*{control}*005010X214",
        "BHT*0085*08*REF1*20261102*0930*TH",
        "HL*1**20*1",
        "NM1*PR*2*DEMO PAYER*****PI*DEMOPAYER1",
        f"TRN*2*{patient}",
        f"STC*{category}:19*20261102*WQ*75",
    ]
    if payer_number:
        segs.append(f"REF*1K*{payer_number}")
    for other in extra_patients:
        segs += [f"TRN*2*{other}", f"STC*{category}:19*20261102*WQ*75"]
    segs.append(f"SE*{len(segs) + 1}*{control}")
    return "~".join(segs) + "~"


def tx_835(patient, payer_number=None, control="0001", adjusted=True):
    clp = f"CLP*{patient}*4*75*0*0*MC*{payer_number or ''}"
    segs = ["ST*835*" + control + "*005010X221A1", "BPR*I*0*C*ACH", "TRN*1*TRACE1", clp]
    segs.append("SVC*HC:99213*75*0**1")
    if adjusted:
        segs += ["CAS*CO*45*75", "LQ*HE*N130"]
    segs.append("DTM*472*20261101")
    segs.append(f"SE*{len(segs) + 1}*{control}")
    return "~".join(segs) + "~"


def interchange(*transactions, control=5):
    return envelope(list(transactions), sender="PAYER01", receiver="SUBMITTER01",
                    when=WHEN, control=control, functional_id="HP", guide="005010X221A1")


class ParsingTests(unittest.TestCase):
    def test_277ca_accepted_category_and_payer_number(self):
        segs = parse_envelope(interchange(tx_277("ACCT1", "A2", "PAYERCLM1")))["transactions"][0]
        self.assertEqual(parse_277ca(segs), {"patient_control": "ACCT1", "category": "A2",
                                             "status": "accepted", "payer_claim_number": "PAYERCLM1"})

    def test_277ca_rejection_categories(self):
        for category in ("A3", "A6", "A7", "A8"):
            segs = parse_envelope(interchange(tx_277("ACCT1", category)))["transactions"][0]
            self.assertEqual(parse_277ca(segs)["status"], "rejected", category)

    def test_277ca_receipt_is_not_a_decision(self):
        segs = parse_envelope(interchange(tx_277("ACCT1", "A1")))["transactions"][0]
        self.assertIsNone(parse_277ca(segs)["status"])

    def test_277ca_with_two_claim_blocks_is_refused(self):
        bad = tx_277("ACCT1", "A2", extra_patients=("ACCT2",))
        segs = parse_envelope(interchange(bad))["transactions"][0]
        with self.assertRaisesRegex(ValueError, "one claim status block"):
            parse_277ca(segs)

    def test_835_claim_amounts_and_payer_number(self):
        segs = parse_envelope(interchange(tx_835("ACCT1", "PAYERCLM1")))["transactions"][0]
        claim = parse_835(segs)[0]
        self.assertEqual(claim["patient_control"], "ACCT1")
        self.assertEqual(claim["charge_cents"], 7500)
        self.assertEqual(claim["paid_cents"], 0)
        self.assertEqual(claim["payer_claim_number"], "PAYERCLM1")

    def test_835_adjusted_line_carries_group_code_reason_and_remark(self):
        segs = parse_envelope(interchange(tx_835("ACCT1", "PAYERCLM1")))["transactions"][0]
        line = parse_835(segs)[0]["lines"][0]
        self.assertEqual(line, {"hcpcs": "99213", "group_code": "CO", "carc": "45", "rarc": "N130"})

    def test_835_unadjusted_line_is_not_passed_on(self):
        segs = parse_envelope(interchange(tx_835("ACCT1", "PAYERCLM1", adjusted=False)))["transactions"][0]
        self.assertEqual(parse_835(segs)[0]["lines"], [])


class ReceiveTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        path = lambda name: os.path.join(self._tmp.name, name)
        self.ledger = Ledger(path("ledger.db"), formatter=ledger_formatter)
        self.addCleanup(self.ledger.db.close)
        self.gateway = SimulatedClearinghouse(path("gateway.db"))
        self.addCleanup(self.gateway.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate(PAYER, "v1")

    def claim(self, revision=1, cents=7500):
        return {
            "hospital": "demo-hospital", "source": "ACCT1001", "revision": revision,
            "payer": PAYER, "type": "P", "service_date": "2026-11-01", "submitted_at": "2026-11-01T09:30",
            "patient_control": "ACCT1001",
            "submitter": {"name": "DEMO HOSPITAL", "id": "SUBMITTER01"},
            "receiver": {"name": "DEMO CLEARINGHOUSE", "id": "RECEIVER01"},
            "payer_identity": {"name": "DEMO PAYER", "id": "DEMOPAYER1"},
            "billing": {"name": "DEMO HOSPITAL CLINIC", "npi": "1234567893", "tax_id": "123456789",
                        "address": {"line1": "1 MAIN ST", "city": "SPRINGFIELD", "state": "IL", "zip": "62701"},
                        "contact": {"name": "BILLING OFFICE", "phone": "5555551212"}},
            "subscriber": {"member_id": "MEM123456", "first": "JANE", "last": "DOE",
                           "dob": "1960-05-14", "sex": "F"},
            "place_of_service": "11", "diagnoses": ["E11.9"],
            "lines": [{"code": "99213", "units": 1, "cents": cents, "service_date": "2026-11-01"}],
        }

    def sent_original(self):
        _, delivery = self.ledger.stage(self.ledger.intake(self.claim()))
        self.ledger.dispatch(delivery, self.gateway)
        return delivery

    def state(self, delivery):
        return self.ledger.explain(delivery)["state"]

    def test_277ca_acceptance_marks_the_claim_accepted_and_stores_the_payer_number(self):
        delivery = self.sent_original()
        outcomes = receive_responses(self.ledger, interchange(tx_277("ACCT1001", "A2", "PAYERCLM1")),
                                     sender="PAYER01", payer=PAYER)
        self.assertEqual(outcomes, [("277CA", "ACCT1001", delivery)])
        self.assertEqual(self.ledger.explain(delivery)["payer_outcome"], "accepted")
        self.assertEqual(self.ledger.explain(delivery)["payer_claim_number"], "PAYERCLM1")

    def test_277ca_rejection_is_recorded_as_rejected(self):
        delivery = self.sent_original()
        receive_responses(self.ledger, interchange(tx_277("ACCT1001", "A3")), sender="PAYER01", payer=PAYER)
        self.assertEqual(self.ledger.explain(delivery)["payer_outcome"], "rejected")

    def test_receipt_only_277ca_is_ignored(self):
        self.sent_original()
        outcomes = receive_responses(self.ledger, interchange(tx_277("ACCT1001", "A1")),
                                     sender="PAYER01", payer=PAYER)
        self.assertEqual(outcomes, [])
        self.assertEqual(self.ledger.find_unmatched_responses(), [])

    def test_835_adjudicates_and_its_payer_number_is_used_for_the_replacement(self):
        first = self.sent_original()
        receive_responses(self.ledger, interchange(tx_835("ACCT1001", "PAYERCLM1")), sender="PAYER01", payer=PAYER)
        self.assertEqual(self.ledger.explain(first)["payer_outcome"], "adjudicated")
        _, second = self.ledger.stage(self.ledger.intake(self.claim(revision=2, cents=9000)))
        self.ledger.dispatch(second, self.gateway)
        body = self.ledger.db.execute("SELECT body FROM delivery WHERE id=?", (second,)).fetchone()[0]
        self.assertIn("REF*F8*PAYERCLM1~", body)

    def test_835_line_adjustments_reach_the_event(self):
        delivery = self.sent_original()
        receive_responses(self.ledger, interchange(tx_835("ACCT1001", "PAYERCLM1")), sender="PAYER01", payer=PAYER)
        response = self.ledger.db.execute(
            "SELECT body FROM response WHERE delivery=? AND kind='835'", (delivery,)).fetchone()[0]
        self.assertIn('"group_code":"CO"', response)
        self.assertIn('"carc":"45"', response)

    def test_response_for_an_unknown_claim_is_saved_as_unmatched(self):
        outcomes = receive_responses(self.ledger, interchange(tx_835("NOSUCH", "PAYERCLM9")),
                                     sender="PAYER01", payer=PAYER)
        self.assertEqual(outcomes, [("835", "NOSUCH", None)])
        self.assertEqual(len(self.ledger.find_unmatched_responses()), 1)

    def test_a_replacement_chain_is_matched_to_its_newest_delivery(self):
        first = self.sent_original()
        receive_responses(self.ledger, interchange(tx_835("ACCT1001", "PAYERCLM1")), sender="PAYER01", payer=PAYER)
        _, second = self.ledger.stage(self.ledger.intake(self.claim(revision=2, cents=9000)))
        self.ledger.dispatch(second, self.gateway)
        outcomes = receive_responses(self.ledger, interchange(tx_277("ACCT1001", "A2", "PAYERCLM1"), control=6),
                                     sender="PAYER01", payer=PAYER)
        self.assertEqual(outcomes, [("277CA", "ACCT1001", second)])
        self.assertNotEqual(first, second)

    def test_999_and_responses_can_share_a_payer_connection(self):
        delivery = self.sent_original()
        ack = build_999(sender="PAYER01", receiver="SUBMITTER01", when=WHEN, control=7,
                        st02="0001", acknowledged_st02=f"{delivery:04d}", code="A")
        self.assertIn("FA", ack.split("~")[1])  # functional acknowledgment group
        self.assertEqual(len(parse_envelope(ack)["transactions"]), 1)


if __name__ == "__main__":
    unittest.main()
