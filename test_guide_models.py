import tempfile
import unittest
from pathlib import Path

from agent_context import build_agent_context
from claims import Ledger, SimulatedClearinghouse, requires_human_gate
from model_router import CHEAP, HUMAN_ESCALATION, STRONG, route


class LedgerGuideTest(unittest.TestCase):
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
            "hospital": "h", "source": "c1", "revision": 1, "payer": "demo-payer",
            "type": "I", "service_date": "2026-11-01", "authorization": "A-1",
            "patient_name": "Test Patient", "member_id": "M-123", "dob": "1950-01-01",
            "lines": [{"code": "DEMO1", "units": 1, "cents": 12000}],
        }

    def test_stale_revision_cannot_be_staged_after_newer(self):
        self.ledger.intake(dict(self.claim, revision=2))
        newer = self.ledger.db.execute("SELECT id FROM claim WHERE revision=2").fetchone()[0]
        self.ledger.stage(newer)
        older = self.ledger.intake(dict(self.claim, revision=1))
        with self.assertRaises(ValueError):
            self.ledger.stage(older)

    def test_unmatched_responses_are_listed(self):
        self.ledger.receive({"sender": "gw", "id": "x1", "kind": "835",
                             "payer": "demo-payer", "reference": 404})
        self.assertEqual([{"sender": "gw", "event_id": "x1", "kind": "835"}],
                         self.ledger.find_unmatched_responses())

    def test_explain_reports_state_approval_and_responses(self):
        big = dict(self.claim, lines=[{"code": "DEMO1", "units": 1, "cents": 60_000}])
        claim_id = self.ledger.intake(big)
        _, delivery = self.ledger.stage(claim_id)
        self.ledger.approve(delivery, "reviewer-7")
        self.ledger.dispatch(delivery, self.gateway)
        self.ledger.receive({"sender": "gw", "id": "r1", "kind": "999",
                             "payer": "demo-payer", "reference": delivery})
        audit = self.ledger.explain(delivery)
        self.assertEqual("received", audit["state"])
        self.assertTrue(audit["human_approved"])
        self.assertEqual([{"sender": "gw", "event_id": "r1", "kind": "999"}], audit["responses"])

    def test_approval_does_not_carry_over_to_a_revised_claim(self):
        big = dict(self.claim, lines=[{"code": "DEMO1", "units": 1, "cents": 60_000}])
        _, delivery = self.ledger.stage(self.ledger.intake(big))
        self.ledger.approve(delivery, "reviewer-7")
        revised = dict(big, revision=2, lines=[{"code": "DEMO1", "units": 1, "cents": 90_000}])
        _, same_delivery = self.ledger.stage(self.ledger.intake(revised))
        self.assertEqual(delivery, same_delivery)
        self.assertFalse(self.ledger.explain(delivery)["human_approved"])
        with self.assertRaises(ValueError):
            self.ledger.dispatch(delivery, self.gateway)

    def test_response_received_before_send_is_linked_on_dispatch(self):
        _, delivery = self.ledger.stage(self.ledger.intake(self.claim))
        self.assertIsNone(self.ledger.receive({"sender": "gw", "id": "e1", "kind": "999",
                                               "payer": "demo-payer", "reference": delivery}))
        self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual([], self.ledger.find_unmatched_responses())
        self.assertEqual(["e1"], [r["event_id"] for r in self.ledger.explain(delivery)["responses"]])

    def test_explain_rejects_unknown_delivery(self):
        with self.assertRaises(ValueError):
            self.ledger.explain(9999)

    def test_human_gate_covers_write_offs_and_large_totals(self):
        self.assertFalse(requires_human_gate(self.claim))
        self.assertTrue(requires_human_gate(dict(self.claim, adjustment="write_off")))
        self.assertTrue(requires_human_gate(
            dict(self.claim, lines=[{"code": "X", "units": 1, "cents": 50_000}])))


class RouterTest(unittest.TestCase):
    def test_missing_field_uses_cheap_model(self):
        self.assertEqual(CHEAP, route(["Missing payer-required field: authorization"]))

    def test_edit_findings_use_strong_model(self):
        self.assertEqual(STRONG, route(["NCCI-1: code pair requires review"]))

    def test_nothing_held_gets_no_model(self):
        self.assertIsNone(route([]))
        self.assertEqual(HUMAN_ESCALATION, "HUMAN_ESCALATION")


class ContextTest(unittest.TestCase):
    def test_phi_fields_never_reach_the_agent(self):
        claim = {"hospital": "h", "source": "s", "revision": 1, "payer": "demo-payer",
                 "type": "I", "service_date": "2026-11-01", "patient_name": "Test Patient",
                 "member_id": "M-123", "dob": "1950-01-01",
                 "lines": [{"code": "DEMO1", "units": 2, "cents": 12000, "note": "pt text"}]}
        context = build_agent_context(claim, ["x"])
        flat = repr(context)
        for leaked in ("Test Patient", "M-123", "1950-01-01", "pt text", "'hospital'", "'source'"):
            self.assertNotIn(leaked, flat)
        self.assertEqual(12000, context["total_cents"])
        self.assertEqual(["x"], context["findings"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
