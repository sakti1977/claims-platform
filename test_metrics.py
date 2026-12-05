import os
import tempfile
import unittest

from claims import Ledger, SimulatedClearinghouse
from metrics import alerts, snapshot
from test_worker import Clock, FlakyGateway
from worker import OutboxWorker


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        path = lambda name: os.path.join(self._tmp.name, name)
        self.ledger = Ledger(path("ledger.db"))
        self.inner = SimulatedClearinghouse(path("gateway.db"))
        self.ledger.publish("v1", {})
        self.ledger.activate("demo-payer", "v1")
        self.clock = Clock()
        self.counter = 0

    def tearDown(self):
        self._tmp.cleanup()

    def stage(self):
        self.counter += 1
        claim_id = self.ledger.intake({
            "hospital": "demo-hospital", "source": f"claim-{self.counter:03d}", "revision": 1,
            "payer": "demo-payer", "type": "I", "service_date": "2026-11-01",
            "lines": [{"code": "DEMO1", "units": 1, "cents": 12000}],
        })
        _, delivery_id = self.ledger.stage(claim_id)
        return delivery_id

    def test_empty_ledger_reports_zero_and_no_alerts(self):
        counts = snapshot(self.ledger)
        self.assertEqual(counts["deliveries"], {"held": 0, "staged": 0, "unknown": 0, "received": 0})
        self.assertEqual(counts["escalated"], 0)
        self.assertEqual(counts["review_queue"], 0)
        self.assertEqual(alerts(counts), [])

    def test_staged_deliveries_are_counted(self):
        self.stage()
        self.stage()
        counts = snapshot(self.ledger)
        self.assertEqual(counts["deliveries"]["staged"], 2)
        self.assertEqual(alerts(counts), [])

    def test_unconfirmed_send_raises_an_alert(self):
        delivery_id = self.stage()
        # A send that loses its receipt leaves the delivery unknown until reconciled.
        with self.assertRaises(TimeoutError):
            self.ledger.dispatch(delivery_id, self.inner, lose_receipt=True)
        counts = snapshot(self.ledger)
        self.assertEqual(counts["unknown_unconfirmed"], 1)
        self.assertTrue(any("unconfirmed" in line for line in alerts(counts)))

    def test_escalation_is_counted_and_alerted(self):
        self.stage()
        gateway = FlakyGateway(self.inner, mode="drop")
        worker = OutboxWorker(self.ledger, gateway, max_attempts=1, clock=self.clock)
        worker.run_once()
        counts = snapshot(self.ledger)
        self.assertEqual(counts["escalated"], 1)
        self.assertTrue(any("escalated" in line for line in alerts(counts)))

    def test_unmatched_response_counts_in_review_queue(self):
        from test_x12_responses import interchange, tx_835
        from x12_responses import receive_responses
        receive_responses(self.ledger, interchange(tx_835("NOPE", "PAYERCLM1"), control=5),
                          sender="gateway", payer="demo-payer")
        counts = snapshot(self.ledger)
        self.assertEqual(counts["review_queue"], 1)
        self.assertTrue(any("review" in line for line in alerts(counts)))

    def test_snapshot_does_not_change_the_ledger(self):
        self.stage()
        before = self.ledger.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
        snapshot(self.ledger)
        snapshot(self.ledger)
        after = self.ledger.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
