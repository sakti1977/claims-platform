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
        self.moment = "2026-12-01T10:00:00+00:00"
        self.ledger = Ledger(path("ledger.db"), clock=lambda: self.moment)
        self.inner = SimulatedClearinghouse(path("gateway.db"))
        self.ledger.publish("v1", {})
        self.ledger.activate("Cigna", "v1")
        self.clock = Clock()
        self.counter = 0

    def tearDown(self):
        self._tmp.cleanup()

    def stage(self):
        self.counter += 1
        claim_id = self.ledger.intake({
            "hospital": "demo-hospital", "source": f"claim-{self.counter:03d}", "revision": 1,
            "payer": "Cigna", "network": "participating", "type": "I",
            "service_date": "2026-11-01",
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

    def test_oldest_open_age_uses_creation_time(self):
        self.stage()
        self.moment = "2026-12-01T10:30:00+00:00"
        self.stage()
        counts = snapshot(self.ledger, now="2026-12-01T11:00:00+00:00")
        self.assertEqual(counts["oldest_open_seconds"], 3600)
        self.assertEqual(counts["untimed"], 0)

    def test_receipt_time_is_measured_from_creation(self):
        delivery_id = self.stage()
        self.moment = "2026-12-01T10:02:30+00:00"
        self.ledger.dispatch(delivery_id, self.inner)
        counts = snapshot(self.ledger, now="2026-12-01T11:00:00+00:00")
        self.assertEqual(counts["receipts_timed"], 1)
        self.assertEqual(counts["receipt_seconds_max"], 150)
        self.assertIsNone(counts["oldest_open_seconds"])

    def test_legacy_rows_without_timestamps_are_untimed_not_guessed(self):
        self.stage()
        self.ledger.db.execute("UPDATE delivery SET created_at=NULL")
        counts = snapshot(self.ledger, now="2026-12-01T11:00:00+00:00")
        self.assertEqual(counts["untimed"], 1)
        self.assertIsNone(counts["oldest_open_seconds"])

    def test_held_age_alert_only_when_over_the_limit(self):
        self.stage()
        counts = snapshot(self.ledger, now="2026-12-01T10:10:00+00:00")
        self.assertEqual(alerts(counts, held_age_limit_seconds=900), [])
        counts = snapshot(self.ledger, now="2026-12-01T10:30:00+00:00")
        self.assertTrue(any("seconds old" in line for line in alerts(counts, held_age_limit_seconds=900)))

    def test_days_left_to_filing_deadline(self):
        self.stage()  # service 2026-11-01, Cigna participating: 90 days -> 2027-01-30
        counts = snapshot(self.ledger, now="2026-12-01T11:00:00+00:00")
        self.assertEqual(counts["filing_days_left_min"], 60)
        self.assertEqual(counts["filing_deadlines_checked"], 1)
        self.assertEqual(counts["filing_no_rule"], 0)

    def test_filing_warning_fires_inside_the_window_only(self):
        self.stage()
        far = snapshot(self.ledger, now="2026-12-01T11:00:00+00:00")
        self.assertEqual(alerts(far, filing_warning_days=14), [])
        near = snapshot(self.ledger, now="2027-01-20T11:00:00+00:00")
        self.assertTrue(any("filing deadline" in line for line in alerts(near, filing_warning_days=14)))

    def test_claim_without_a_rule_is_counted_not_dropped(self):
        self.ledger.activate("Nobody Health", "v1")
        claim_id = self.ledger.intake({
            "hospital": "demo-hospital", "source": "no-rule", "revision": 1,
            "payer": "Nobody Health", "type": "I", "service_date": "2026-11-01",
            "lines": [{"code": "DEMO1", "units": 1, "cents": 1000}],
        })
        self.ledger.stage(claim_id)
        counts = snapshot(self.ledger, now="2026-12-01T11:00:00+00:00")
        self.assertEqual(counts["filing_no_rule"], 1)
        self.assertTrue(any("no verified filing rule" in line for line in alerts(counts)))

    def test_snapshot_does_not_change_the_ledger(self):
        self.stage()
        before = self.ledger.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
        snapshot(self.ledger)
        snapshot(self.ledger)
        after = self.ledger.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
