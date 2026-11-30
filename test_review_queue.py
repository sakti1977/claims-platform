import copy
import os
import tempfile
import unittest

from claims import Ledger, SimulatedClearinghouse
from x12_837p import ledger_formatter
from x12_responses import receive_responses
from test_x12_responses import interchange, tx_277, tx_835

PAYER = "demo-payer"

CLAIM = {
    "hospital": "demo-hospital", "source": "ACCT1001", "revision": 1, "payer": PAYER,
    "type": "P", "service_date": "2026-11-01", "submitted_at": "2026-11-01T09:30",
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
    "lines": [{"code": "99213", "units": 1, "cents": 7500, "service_date": "2026-11-01"}],
}


class ReviewQueueTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        path = lambda name: os.path.join(self._tmp.name, name)
        self.path = path("ledger.db")
        self.ledger = Ledger(self.path, formatter=ledger_formatter)
        self.addCleanup(self.ledger.db.close)
        self.gateway = SimulatedClearinghouse(path("gateway.db"))
        self.addCleanup(self.gateway.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate(PAYER, "v1")

    def claim(self, **changes):
        claim = copy.deepcopy(CLAIM)
        claim.update(changes)
        return claim

    def stage(self, **changes):
        _, delivery = self.ledger.stage(self.ledger.intake(self.claim(**changes)))
        return delivery

    def respond_835(self, patient="ACCT1001", number="PAYERCLM1", control=5):
        return receive_responses(self.ledger, interchange(tx_835(patient, number), control=control),
                                 sender="PAYER01", payer=PAYER)

    def unmatched(self):
        return [(item["sender"], item["event_id"]) for item in self.ledger.review_queue()]

    # Fix: a response that arrives before its claim is sent is matched at dispatch.

    def test_response_arriving_before_dispatch_is_linked_when_the_claim_is_sent(self):
        delivery = self.stage()
        self.assertEqual(self.respond_835()[0][2], None)
        self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual(self.ledger.explain(delivery)["payer_outcome"], "adjudicated")
        self.assertEqual(self.ledger.explain(delivery)["payer_claim_number"], "PAYERCLM1")
        self.assertEqual(self.ledger.review_queue(), [])

    def test_patient_control_match_does_not_cross_payers(self):
        delivery = self.stage()
        receive_responses(self.ledger, interchange(tx_835("ACCT1001", "PAYERCLM1")),
                          sender="PAYER01", payer="other-payer")
        self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual(self.ledger.explain(delivery)["payer_outcome"], "none")

    # Review queue

    def test_unmatched_response_is_listed_with_candidate_deliveries(self):
        staged = self.stage()
        self.respond_835()
        queue = self.ledger.review_queue()
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["patient_control"], "ACCT1001")
        self.assertEqual(queue[0]["candidates"], [{"id": staged, "state": "staged"}])

    def test_link_attaches_a_response_whose_patient_control_differs_when_a_reason_is_given(self):
        sent = self.stage()
        self.ledger.dispatch(sent, self.gateway)
        self.respond_835(patient="WRONG-NUMBER", number="PAYERCLM7", control=7)
        self.assertEqual(self.unmatched(), [("PAYER01", "7-0-0")])
        self.ledger.link_response("PAYER01", "7-0-0", delivery_id=sent, reviewer="reviewer",
                                  reason="payer echoed the wrong account number")
        self.assertEqual(self.unmatched(), [])
        self.assertEqual(self.ledger.explain(sent)["payer_outcome"], "adjudicated")

    def test_link_refuses_a_different_patient_control_without_a_reason(self):
        sent = self.stage()
        self.ledger.dispatch(sent, self.gateway)
        self.respond_835(patient="WRONG-NUMBER", control=7)
        with self.assertRaisesRegex(ValueError, "give a reason"):
            self.ledger.link_response("PAYER01", "7-0-0", delivery_id=sent, reviewer="reviewer")

    def test_link_refuses_a_delivery_for_a_different_payer(self):
        sent = self.stage()
        self.ledger.dispatch(sent, self.gateway)
        receive_responses(self.ledger, interchange(tx_835("ACCT1001"), control=8),
                          sender="PAYER01", payer="other-payer")
        with self.assertRaisesRegex(ValueError, "different payer"):
            self.ledger.link_response("PAYER01", "8-0-0", delivery_id=sent, reviewer="reviewer",
                                      reason="check")

    def test_link_refuses_a_delivery_that_has_not_been_sent(self):
        staged = self.stage()
        self.respond_835()
        with self.assertRaisesRegex(ValueError, "not been sent"):
            self.ledger.link_response("PAYER01", "5-0-0", delivery_id=staged, reviewer="reviewer")

    def test_link_needs_a_reviewer(self):
        staged = self.stage()
        self.respond_835()
        with self.assertRaisesRegex(ValueError, "reviewer"):
            self.ledger.link_response("PAYER01", "5-0-0", delivery_id=staged, reviewer="")

    def test_link_refuses_an_unknown_response(self):
        with self.assertRaisesRegex(ValueError, "Unknown response"):
            self.ledger.link_response("PAYER01", "nope", delivery_id=1, reviewer="reviewer")

    # Dismissal

    def test_dismissed_response_leaves_the_queue_and_is_not_matched_later(self):
        self.respond_835()
        self.ledger.dismiss_response("PAYER01", "5-0-0", reviewer="reviewer",
                                     reason="duplicate of an earlier remittance")
        self.assertEqual(self.ledger.review_queue(), [])
        delivery = self.stage()
        self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual(self.ledger.explain(delivery)["payer_outcome"], "none")

    def test_dismiss_needs_a_reason_and_a_reviewer(self):
        self.respond_835()
        with self.assertRaisesRegex(ValueError, "reason"):
            self.ledger.dismiss_response("PAYER01", "5-0-0", reviewer="reviewer", reason="")
        with self.assertRaisesRegex(ValueError, "reviewer"):
            self.ledger.dismiss_response("PAYER01", "5-0-0", reviewer="", reason="checked")

    def test_linked_response_cannot_be_dismissed(self):
        sent = self.stage()
        self.ledger.dispatch(sent, self.gateway)
        self.respond_835(patient="WRONG-NUMBER", control=9)
        self.ledger.link_response("PAYER01", "9-0-0", delivery_id=sent, reviewer="reviewer",
                                  reason="payer typo")
        with self.assertRaisesRegex(ValueError, "already linked"):
            self.ledger.dismiss_response("PAYER01", "9-0-0", reviewer="reviewer", reason="late")


if __name__ == "__main__":
    unittest.main()
