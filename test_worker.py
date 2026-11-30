import os
import tempfile
import unittest

from claims import Ledger, SimulatedClearinghouse
from worker import MAX_BACKOFF_SECONDS, OutboxWorker, backoff_seconds


class Clock:
    def __init__(self, start=1_000_000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FlakyGateway:
    """Wraps the simulator and injects transport failures.

    drop: the send fails before the payload is stored.
    lose_receipt: the first send stores the payload, then the receipt is lost.
    """

    def __init__(self, inner, mode="ok"):
        self.inner = inner
        self.mode = mode
        self.sends = 0

    def send(self, delivery_id, body, *, lose_receipt=False):
        self.sends += 1
        if self.mode == "drop":
            raise TimeoutError("connection reset before storage")
        if self.mode == "lose_receipt":
            self.mode = "ok"
            return self.inner.send(delivery_id, body, lose_receipt=True)
        return self.inner.send(delivery_id, body)

    def status(self, delivery_id):
        return self.inner.status(delivery_id)


class OutboxWorkerTests(unittest.TestCase):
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

    def stage(self, cents=12000):
        self.counter += 1
        claim_id = self.ledger.intake({
            "hospital": "demo-hospital", "source": f"claim-{self.counter:03d}", "revision": 1,
            "payer": "demo-payer", "type": "I", "service_date": "2026-11-01",
            "lines": [{"code": "DEMO1", "units": 1, "cents": cents}],
        })
        _, delivery_id = self.ledger.stage(claim_id)
        return delivery_id

    def state(self, delivery_id):
        return self.ledger.db.execute("SELECT state FROM delivery WHERE id=?", (delivery_id,)).fetchone()[0]

    def outbox_row(self, delivery_id):
        return self.ledger.db.execute("SELECT * FROM outbox WHERE delivery=?", (delivery_id,)).fetchone()

    def test_staged_delivery_is_sent_and_cleared(self):
        delivery_id = self.stage()
        gateway = FlakyGateway(self.inner)
        worker = OutboxWorker(self.ledger, gateway, clock=self.clock)
        report = worker.run_once()
        self.assertEqual(report["sent"], 1)
        self.assertEqual(self.state(delivery_id), "received")
        self.assertIsNone(self.outbox_row(delivery_id))
        self.assertEqual(gateway.sends, 1)

    def test_lost_receipt_is_settled_without_resending(self):
        delivery_id = self.stage()
        gateway = FlakyGateway(self.inner, mode="lose_receipt")
        worker = OutboxWorker(self.ledger, gateway, clock=self.clock)
        self.assertEqual(worker.run_once()["retry"], 1)
        self.assertEqual(self.state(delivery_id), "unknown")
        self.clock.advance(MAX_BACKOFF_SECONDS)
        self.assertEqual(worker.run_once()["sent"], 1)
        self.assertEqual(self.state(delivery_id), "received")
        self.assertEqual(gateway.sends, 1, "an unknown delivery must never be sent again")

    def test_unconfirmed_send_escalates_and_is_never_resent(self):
        delivery_id = self.stage()
        gateway = FlakyGateway(self.inner, mode="drop")
        worker = OutboxWorker(self.ledger, gateway, max_attempts=3, clock=self.clock)
        for _ in range(5):
            worker.run_once()
            self.clock.advance(MAX_BACKOFF_SECONDS * 10)
        self.assertEqual(gateway.sends, 1)
        self.assertEqual(self.state(delivery_id), "unknown")
        escalations = worker.escalations()
        self.assertEqual([e["delivery"] for e in escalations], [delivery_id])
        self.assertIn("no receipt", escalations[0]["last_error"])

    def test_reopen_returns_an_escalated_delivery_to_the_queue(self):
        self.stage()
        gateway = FlakyGateway(self.inner, mode="drop")
        worker = OutboxWorker(self.ledger, gateway, max_attempts=1, clock=self.clock)
        worker.run_once()
        self.assertEqual(len(worker.escalations()), 1)
        worker.reopen(worker.escalations()[0]["delivery"])
        self.assertEqual(worker.escalations(), [])
        self.assertEqual(worker.run_once()["escalated"], 1, "still unconfirmed, so it escalates again")

    def test_failed_retry_waits_for_its_backoff(self):
        self.stage()
        gateway = FlakyGateway(self.inner, mode="drop")
        worker = OutboxWorker(self.ledger, gateway, clock=self.clock)
        worker.run_once()
        report = worker.run_once()
        self.assertEqual(report["waiting"], 1)
        self.assertEqual(gateway.sends, 1)

    def test_human_gate_blocks_without_using_attempts(self):
        delivery_id = self.stage(cents=60000)  # at or above $500
        gateway = FlakyGateway(self.inner)
        worker = OutboxWorker(self.ledger, gateway, clock=self.clock)
        report = worker.run_once()
        self.assertEqual(report["blocked"], 1)
        self.assertEqual(self.state(delivery_id), "staged")
        self.assertEqual(self.outbox_row(delivery_id)["attempts"], 0)
        self.assertIn("approval", self.outbox_row(delivery_id)["last_error"])
        self.assertEqual(gateway.sends, 0)
        self.ledger.approve(delivery_id, "reviewer")
        self.assertEqual(worker.run_once()["sent"], 1)

    def test_stale_rule_generation_blocks_without_sending(self):
        delivery_id = self.stage()
        self.ledger.activate("demo-payer", "v1")  # bumps the route generation
        gateway = FlakyGateway(self.inner)
        worker = OutboxWorker(self.ledger, gateway, clock=self.clock)
        self.assertEqual(worker.run_once()["blocked"], 1)
        self.assertEqual(self.state(delivery_id), "staged")
        self.assertEqual(gateway.sends, 0)

    def test_backoff_doubles_and_is_capped(self):
        self.assertEqual(backoff_seconds(1), 60)
        self.assertEqual(backoff_seconds(2), 120)
        self.assertEqual(backoff_seconds(10), MAX_BACKOFF_SECONDS)

    def test_max_attempts_must_be_positive(self):
        with self.assertRaises(ValueError):
            OutboxWorker(self.ledger, FlakyGateway(self.inner), max_attempts=0)


if __name__ == "__main__":
    unittest.main()
