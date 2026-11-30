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

    def body(self, delivery_id):
        return self.ledger.db.execute(
            "SELECT body FROM delivery WHERE id=?", (delivery_id,)
        ).fetchone()[0]

    def test_correction_after_receipt_is_a_replacement_with_frequency_7(self):
        first = self.sent_original()
        _, second = self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        self.assertNotEqual(first, second)
        self.assertEqual("replacement", self.ledger.explain(second)["kind"])
        self.ledger.dispatch(second, self.gateway)
        self.assertEqual("received", self.ledger.explain(second)["state"])
        self.assertIn("***11:B:7", self.body(second))
        self.assertIn(f"REF*F8*{first}", self.body(second))

    def test_restaging_identical_content_after_receipt_is_a_no_op(self):
        first = self.sent_original()
        _, again = self.ledger.stage(self.ledger.intake(self.claim(1, 12000)))
        self.assertEqual(first, again)

    def test_older_revision_after_receipt_is_rejected(self):
        self.sent_original()
        self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        with self.assertRaises(ValueError):
            self.ledger.stage(self.ledger.intake(self.claim(1, 9000)))

    def test_unresolved_send_blocks_a_correction(self):
        _, delivery = self.ledger.stage(self.ledger.intake(self.claim(1, 12000)))
        with self.assertRaises(TimeoutError):
            self.ledger.dispatch(delivery, self.gateway, lose_receipt=True)
        with self.assertRaises(ValueError):
            self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))

    def test_void_needs_approval_and_sends_frequency_8(self):
        original = self.sent_original()
        void = self.ledger.void(original)
        self.assertEqual("void", self.ledger.explain(void)["kind"])
        with self.assertRaises(ValueError):
            self.ledger.dispatch(void, self.gateway)
        self.ledger.approve(void, "reviewer-7")
        self.ledger.dispatch(void, self.gateway)
        self.assertEqual("received", self.ledger.explain(void)["state"])
        self.assertIn("***11:B:8", self.body(void))
        self.assertIn(f"REF*F8*{original}", self.body(void))

    def test_only_the_latest_received_delivery_can_be_voided(self):
        original = self.sent_original()
        self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))
        second = self.ledger.db.execute(
            "SELECT id FROM delivery WHERE kind='replacement'"
        ).fetchone()[0]
        with self.assertRaises(ValueError):
            self.ledger.void(original)
        with self.assertRaises(ValueError):
            self.ledger.void(second)  # not yet received

    def test_pending_void_blocks_a_new_submission(self):
        original = self.sent_original()
        self.ledger.void(original)
        with self.assertRaises(ValueError):
            self.ledger.stage(self.ledger.intake(self.claim(2, 15000)))

    def test_resubmission_after_void_is_a_new_original(self):
        original = self.sent_original()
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


if __name__ == "__main__":
    unittest.main()
