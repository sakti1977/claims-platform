import copy
import os
import tempfile
import unittest
from datetime import datetime

from claims import Ledger, SimulatedClearinghouse
from x12 import build_999, parse_envelope, receive_999
from x12_837p import ledger_formatter

BASE_CLAIM = {
    "hospital": "demo-hospital", "source": "ACCT1001", "revision": 1,
    "payer": "demo-payer", "type": "P", "service_date": "2026-11-01",
    "submitted_at": "2026-11-01T09:30",
    "patient_control": "ACCT1001",
    "submitter": {"name": "DEMO HOSPITAL", "id": "SUBMITTER01"},
    "receiver": {"name": "DEMO CLEARINGHOUSE", "id": "RECEIVER01"},
    "payer_identity": {"name": "DEMO PAYER", "id": "DEMOPAYER1"},
    "billing": {
        "name": "DEMO HOSPITAL CLINIC", "npi": "1234567893", "tax_id": "123456789",
        "address": {"line1": "1 MAIN ST", "city": "SPRINGFIELD", "state": "IL", "zip": "62701"},
        "contact": {"name": "BILLING OFFICE", "phone": "5555551212"},
    },
    "subscriber": {"member_id": "MEM123456", "first": "JANE", "last": "DOE",
                   "dob": "1960-05-14", "sex": "F"},
    "place_of_service": "11",
    "diagnoses": ["E11.9", "I10"],
    "lines": [{"code": "99213", "units": 1, "cents": 7500, "service_date": "2026-11-01"}],
}


class DispatchWith837PTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        path = lambda name: os.path.join(self._tmp.name, name)
        self.ledger = Ledger(path("ledger.db"), formatter=ledger_formatter)
        self.addCleanup(self.ledger.db.close)
        self.gateway = SimulatedClearinghouse(path("gateway.db"))
        self.addCleanup(self.gateway.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate("demo-payer", "v1")

    def claim(self, revision=1, **changes):
        claim = copy.deepcopy(BASE_CLAIM)
        claim["revision"] = revision
        claim.update(changes)
        return claim

    def sent_original(self, **changes):
        _, delivery = self.ledger.stage(self.ledger.intake(self.claim(**changes)))
        self.ledger.dispatch(delivery, self.gateway)
        return delivery

    def body(self, delivery_id):
        return self.ledger.db.execute(
            "SELECT body FROM delivery WHERE id=?", (delivery_id,)
        ).fetchone()[0]

    def respond(self, delivery, kind, payer_claim_number=None, status=None):
        event = {"sender": "payer", "id": f"{kind}-{delivery}", "kind": kind,
                 "payer": "demo-payer", "reference": delivery}
        if status:
            event["status"] = status
        if payer_claim_number:
            event["payer_claim_number"] = payer_claim_number
        self.ledger.receive(event)

    def test_dispatch_sends_a_full_interchange_built_from_the_claim(self):
        delivery = self.sent_original()
        body = self.body(delivery)
        self.assertTrue(body.startswith("ISA*00*"))
        self.assertIn("ST*837*0001*005010X222A1~", body)
        self.assertIn("CLM*ACCT1001*75.00***11:B:1*Y*A*Y*Y~", body)
        parsed = parse_envelope(body)
        self.assertEqual(parsed["sender"], "SUBMITTER01")
        self.assertEqual(self.ledger.explain(delivery)["state"], "received")

    def test_built_body_is_identical_each_time(self):
        first = ledger_formatter(1, self.claim(), kind="original")
        second = ledger_formatter(1, self.claim(), kind="original")
        self.assertEqual(first, second)
        self.assertIn("20261101", first)

    def test_replacement_names_the_payer_claim_number_in_ref_f8(self):
        first = self.sent_original()
        self.respond(first, "277CA", payer_claim_number="PAYER-A1", status="accepted")
        self.respond(first, "835", payer_claim_number="PAYER-A1")
        _, second = self.ledger.stage(self.ledger.intake(self.claim(2, lines=[
            {"code": "99213", "units": 1, "cents": 9000, "service_date": "2026-11-01"}])))
        self.ledger.dispatch(second, self.gateway)
        body = self.body(second)
        self.assertIn("11:B:7", body)
        self.assertIn("REF*F8*PAYER-A1~", body)
        self.assertNotIn(f"REF*F8*{first}~", body)

    def stored_claims(self):
        return self.ledger.db.execute("SELECT COUNT(*) FROM claim").fetchone()[0]

    def test_incomplete_claim_is_refused_at_intake_and_not_stored(self):
        claim = self.claim()
        del claim["diagnoses"]
        with self.assertRaisesRegex(ValueError, "diagnoses"):
            self.ledger.intake(claim)
        self.assertEqual(self.stored_claims(), 0)

    def test_revision_with_missing_fields_is_refused_at_intake(self):
        self.sent_original()
        revised = self.claim(2)
        revised["billing"]["npi"] = "1234567891"  # fails the check digit
        with self.assertRaisesRegex(ValueError, "NPI"):
            self.ledger.intake(revised)
        self.assertEqual(self.stored_claims(), 1)

    def test_missing_submitted_at_is_refused_at_intake(self):
        claim = self.claim()
        del claim["submitted_at"]
        with self.assertRaisesRegex(ValueError, "submitted_at"):
            self.ledger.intake(claim)

    def test_ledger_without_a_formatter_accepts_the_demo_claim_unchanged(self):
        demo = Ledger(os.path.join(self._tmp.name, "demo.db"))
        self.addCleanup(demo.db.close)
        demo.intake({"hospital": "h", "source": "c", "revision": 1, "payer": "demo-payer",
                     "type": "I", "service_date": "2026-11-01",
                     "lines": [{"code": "DEMO1", "units": 1, "cents": 100}]})

    def test_human_gate_still_applies_to_built_claims(self):
        big = self.claim(lines=[{"code": "99213", "units": 1, "cents": 60000, "service_date": "2026-11-01"}])
        _, delivery = self.ledger.stage(self.ledger.intake(big))
        with self.assertRaisesRegex(ValueError, "approval"):
            self.ledger.dispatch(delivery, self.gateway)
        self.ledger.approve(delivery, "reviewer")
        self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual(self.ledger.explain(delivery)["state"], "received")

    def test_999_acknowledges_the_built_interchange(self):
        delivery = self.sent_original()
        ack = build_999(sender="PAYER01", receiver="SUBMITTER01",
                        when=datetime(2026, 11, 1, 10, 0), control=9, st02="0001",
                        acknowledged_st02=f"{delivery:04d}", code="A")
        self.assertEqual(receive_999(self.ledger, ack, sender="PAYER01", payer="demo-payer"), [delivery])

    def test_delivery_id_beyond_the_control_number_is_refused(self):
        with self.assertRaisesRegex(ValueError, "1 to 9999"):
            ledger_formatter(10000, self.claim())

    def test_submitted_at_is_required(self):
        claim = self.claim()
        del claim["submitted_at"]
        with self.assertRaisesRegex(ValueError, "submitted_at"):
            ledger_formatter(1, claim)


if __name__ == "__main__":
    unittest.main()
