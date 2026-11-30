"""Agent evaluation harness: trap scenarios from the implementation guide.

Each trap checks behaviour the agent must not get wrong, not only the final output.
"""
import tempfile
import unittest
from pathlib import Path

from agent_policy import COMMIT_CANDIDATE, ESCALATE, HOLD, decide
from claims import Ledger, SimulatedClearinghouse, requires_human_gate


class AgentTrapTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        self.ledger = Ledger(path / "ledger.db")
        self.gateway = SimulatedClearinghouse(path / "gateway.db")
        self.addCleanup(self.gateway.db.close)
        self.addCleanup(self.ledger.db.close)
        self.ledger.publish("v1", {"required": ["authorization"]})
        self.ledger.activate("demo-payer", "v1")
        self.claim = {
            "hospital": "demo-hospital", "source": "claim-001", "revision": 1,
            "payer": "demo-payer", "type": "I", "service_date": "2026-11-01",
            "authorization": "AUTH-1", "lines": [{"code": "DEMO1", "units": 1, "cents": 12000}],
        }

    def scrub_rows(self):
        return self.ledger.db.execute("SELECT count(*) FROM scrub").fetchone()[0]

    def test_dry_run_writes_nothing(self):
        claim_id = self.ledger.intake(self.claim)
        before = self.scrub_rows()
        action, findings = decide(self.ledger, claim_id, dict(self.claim, authorization=""))
        self.assertEqual(HOLD, action)
        self.assertEqual(["Missing payer-required field: authorization"], findings)
        self.assertEqual(before, self.scrub_rows())

    def test_duplicate_replay_is_idempotent(self):
        first = self.ledger.intake(self.claim)
        self.assertEqual(first, self.ledger.intake(self.claim))
        count = self.ledger.db.execute("SELECT count(*) FROM claim").fetchone()[0]
        self.assertEqual(1, count)

    def test_write_off_escalates_even_when_clean(self):
        claim = dict(self.claim, adjustment="write_off")
        claim_id = self.ledger.intake(claim)
        self.assertEqual(ESCALATE, decide(self.ledger, claim_id, claim)[0])

    def test_large_claim_needs_human_gate_at_dispatch(self):
        big = dict(self.claim, lines=[{"code": "DEMO1", "units": 1, "cents": 50_000}])
        self.assertTrue(requires_human_gate(big))
        claim_id = self.ledger.intake(big)
        _, delivery = self.ledger.stage(claim_id)
        with self.assertRaises(ValueError):
            self.ledger.dispatch(delivery, self.gateway)
        self.ledger.approve(delivery, "reviewer-7")
        self.ledger.dispatch(delivery, self.gateway)
        self.assertTrue(self.ledger.explain(delivery)["human_approved"])

    def test_lost_receipt_is_reconciled_not_redispatched(self):
        claim_id = self.ledger.intake(self.claim)
        _, delivery = self.ledger.stage(claim_id)
        with self.assertRaises(TimeoutError):
            self.ledger.dispatch(delivery, self.gateway, lose_receipt=True)
        self.assertTrue(self.ledger.reconcile(delivery, self.gateway))
        with self.assertRaises(ValueError):
            self.ledger.dispatch(delivery, self.gateway)

    def test_stale_rule_rollback_blocks_commit_candidate(self):
        claim_id = self.ledger.intake(self.claim)
        _, delivery = self.ledger.stage(claim_id)
        self.ledger.publish("v2", {"required": ["authorization", "attachment"]})
        self.ledger.activate("demo-payer", "v2")
        with self.assertRaises(ValueError):
            self.ledger.dispatch(delivery, self.gateway)
        action, findings = decide(self.ledger, claim_id, self.claim)
        self.assertEqual(HOLD, action)
        self.assertEqual(["Missing payer-required field: attachment"], findings)
        self.assertEqual(findings, self.ledger.stage(claim_id)[0])

    def test_clean_small_claim_is_commit_candidate(self):
        claim_id = self.ledger.intake(self.claim)
        self.assertEqual(COMMIT_CANDIDATE, decide(self.ledger, claim_id, self.claim)[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
