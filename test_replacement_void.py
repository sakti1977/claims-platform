import tempfile
import unittest
from pathlib import Path

from claims import Ledger, SimulatedClearinghouse


class ReplacementAndVoidTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        self.ledger = Ledger(path / "ledger.db")
        self.gateway = SimulatedClearinghouse(path / "gateway.db")
        self.addCleanup(self.gateway.db.close)
        self.addCleanup(self.ledger.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate("demo-payer", "v1")

    def claim(self, revision, cents):
        return {
            "hospital": "h", "source": "c1", "revision": revision, "payer": "demo-payer",
            "type": "I", "service_date": "2026-11-01",
            "lines": [{"code": "DEMO1", "units": 1, "cents": cents}],
        }

    def sent_original(self, cents=12000):
        _, delivery = self.ledger.stage(self.ledger.intake(self.claim(1, cents)))
        self.ledger.dispatch(delivery, self.gateway)
        return delivery

    PAYER_NUMBER = "PAYER-A1"

    def respond(self, delivery, kind, status=None, payer_claim_number=None):
        event = {"sender": "payer", "id": f"{kind}-{delivery}", "kind": kind,
                 "payer": "demo-payer", "reference": delivery}
        if status:
            event["status"] = status
        if payer_claim_number:
            event["payer_claim_number"] = payer_claim_number
        self.ledger.receive(event)

    def adjudicate(self, delivery, payer_claim_number=PAYER_NUMBER):
        self.respond(delivery, "277CA", "accepted", payer_claim_number=payer_claim_number)
        self.respond(delivery, "835", payer_claim_number=payer_claim_number)

    def body(self, delivery_id):
        return self.ledger.db.execute(
            "SELECT body FROM delivery WHERE id=?", (delivery_id,)
        ).fetchone()[0]

    def test_correction_after_adjudication_is_a_replacement_with_frequency_7(self):
        first = self.sent_original()
        self.adjudicate(first)
        _, second = self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        self.assertEqual("replacement", self.ledger.explain(second)["kind"])
        self.ledger.dispatch(second, self.gateway)
        self.assertEqual("received", self.ledger.explain(second)["state"])
        self.assertIn("***11:B:7", self.body(second))
        self.assertIn(f"REF*F8*{self.PAYER_NUMBER}", self.body(second))
        self.assertNotIn(f"REF*F8*{first}", self.body(second))

    def test_replacement_is_refused_when_the_payer_claim_number_is_unknown(self):
        first = self.sent_original()
        self.respond(first, "277CA", "accepted")
        self.respond(first, "835")  # adjudicated, but no claim number carried
        _, second = self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        with self.assertRaisesRegex(ValueError, "payer claim number"):
            self.ledger.dispatch(second, self.gateway)
        self.assertEqual("staged", self.ledger.explain(second)["state"])
        self.assertIsNone(self.ledger.explain(second)["payer_claim_number"])

    def test_payer_claim_number_from_the_277ca_is_used_when_the_835_omits_it(self):
        first = self.sent_original()
        self.respond(first, "277CA", "accepted", payer_claim_number="PAYER-277")
        self.respond(first, "835")
        _, second = self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        self.ledger.dispatch(second, self.gateway)
        self.assertIn("REF*F8*PAYER-277", self.body(second))

    def test_newest_payer_claim_number_wins(self):
        first = self.sent_original()
        self.respond(first, "277CA", "accepted", payer_claim_number="PAYER-OLD")
        self.respond(first, "835", payer_claim_number="PAYER-NEW")
        self.assertEqual("PAYER-NEW", self.ledger.explain(first)["payer_claim_number"])
        _, second = self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        self.ledger.dispatch(second, self.gateway)
        self.assertIn("REF*F8*PAYER-NEW", self.body(second))

    def test_payer_claim_number_must_be_safe_to_place_in_the_segment(self):
        original = self.sent_original()
        with self.assertRaisesRegex(ValueError, "payer_claim_number"):
            self.respond(original, "835", payer_claim_number="A*B")

    def test_correction_before_adjudication_is_refused(self):
        first = self.sent_original()
        self.respond(first, "277CA", "accepted")
        with self.assertRaises(ValueError):
            self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))

    def test_correction_after_277ca_rejection_is_a_new_original_without_reference(self):
        first = self.sent_original()
        self.respond(first, "277CA", "rejected")
        _, second = self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        audit = self.ledger.explain(second)
        self.assertEqual("original", audit["kind"])
        self.assertEqual(first, audit["supersedes"])
        self.ledger.dispatch(second, self.gateway)
        self.assertIn("***11:B:1", self.body(second))
        self.assertNotIn("REF*F8", self.body(second))

    def test_restaging_identical_content_after_adjudication_is_a_no_op(self):
        first = self.sent_original()
        self.adjudicate(first)
        _, again = self.ledger.stage(self.ledger.intake(self.claim(1, 12000)))
        self.assertEqual(first, again)

    def test_older_revision_after_adjudication_is_rejected(self):
        first = self.sent_original()
        self.adjudicate(first)
        self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        with self.assertRaises(ValueError):
            self.ledger.stage(self.ledger.intake(self.claim(1, 9000)))

    def test_unresolved_send_blocks_a_correction(self):
        _, delivery = self.ledger.stage(self.ledger.intake(self.claim(1, 12000)))
        with self.assertRaises(TimeoutError):
            self.ledger.dispatch(delivery, self.gateway, lose_receipt=True)
        with self.assertRaises(ValueError):
            self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))

    def test_void_requires_adjudication(self):
        original = self.sent_original()
        with self.assertRaises(ValueError):
            self.ledger.void(original)
        self.respond(original, "277CA", "accepted")
        with self.assertRaises(ValueError):
            self.ledger.void(original)

    def test_rejected_claim_is_not_voided(self):
        original = self.sent_original()
        self.respond(original, "277CA", "rejected")
        with self.assertRaises(ValueError):
            self.ledger.void(original)

    def test_void_needs_approval_and_sends_frequency_8(self):
        original = self.sent_original()
        self.adjudicate(original)
        void = self.ledger.void(original)
        self.assertEqual("void", self.ledger.explain(void)["kind"])
        with self.assertRaises(ValueError):
            self.ledger.dispatch(void, self.gateway)
        self.ledger.approve(void, "reviewer-7")
        self.ledger.dispatch(void, self.gateway)
        self.assertEqual("received", self.ledger.explain(void)["state"])
        self.assertIn("***11:B:8", self.body(void))
        self.assertIn(f"REF*F8*{self.PAYER_NUMBER}", self.body(void))
        self.assertNotIn(f"REF*F8*{original}", self.body(void))

    def test_void_of_a_void_is_refused(self):
        original = self.sent_original()
        self.adjudicate(original)
        void = self.ledger.void(original)
        self.ledger.approve(void, "reviewer-7")
        self.ledger.dispatch(void, self.gateway)
        with self.assertRaises(ValueError):
            self.ledger.void(void)

    def test_only_the_latest_received_delivery_can_be_voided(self):
        original = self.sent_original()
        self.adjudicate(original)
        _, second = self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        with self.assertRaises(ValueError):
            self.ledger.void(original)
        with self.assertRaises(ValueError):
            self.ledger.void(second)  # not yet received

    def test_pending_void_blocks_a_new_submission(self):
        original = self.sent_original()
        self.adjudicate(original)
        self.ledger.void(original)
        with self.assertRaises(ValueError):
            self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))

    def test_resubmission_after_void_is_a_new_original(self):
        original = self.sent_original()
        self.adjudicate(original)
        void = self.ledger.void(original)
        self.ledger.approve(void, "reviewer-7")
        self.ledger.dispatch(void, self.gateway)
        _, again = self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        audit = self.ledger.explain(again)
        self.assertEqual("original", audit["kind"])
        self.assertEqual(3, audit["sequence"])
        self.assertEqual(void, audit["supersedes"])
        self.ledger.dispatch(again, self.gateway)
        self.assertIn("***11:B:1", self.body(again))
        self.assertNotIn("REF*F8", self.body(again))

    def test_277ca_must_carry_a_status(self):
        original = self.sent_original()
        with self.assertRaises(ValueError):
            self.ledger.receive({"sender": "payer", "id": "x", "kind": "277CA",
                                 "payer": "demo-payer", "reference": original})

    def test_explain_reports_payer_outcome(self):
        original = self.sent_original()
        self.assertEqual("none", self.ledger.explain(original)["payer_outcome"])
        self.respond(original, "277CA", "accepted")
        self.assertEqual("accepted", self.ledger.explain(original)["payer_outcome"])
        self.respond(original, "835")
        self.assertEqual("adjudicated", self.ledger.explain(original)["payer_outcome"])


if __name__ == "__main__":
    unittest.main()
