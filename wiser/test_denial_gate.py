import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from claims import Ledger, SimulatedClearinghouse  # noqa: E402
from denial_gate import route_remittance  # noqa: E402

CLAIM = {
    "hospital": "h", "source": "d1", "revision": 1, "payer": "demo-payer",
    "type": "P", "service_date": "2026-03-10", "state": "TX",
    "decision_date": "2026-03-01", "diagnoses": ["G40.219"],
    "utns": ["ABCDEFGH123456"],
    "lines": [{"code": "64568", "units": 1, "cents": 12000}],
}


class DenialGateTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        self.ledger = Ledger(path / "ledger.db", denial_router=route_remittance)
        self.gateway = SimulatedClearinghouse(path / "gateway.db")
        self.addCleanup(self.gateway.db.close)
        self.addCleanup(self.ledger.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate("demo-payer", "v1")
        _, self.delivery = self.ledger.stage(self.ledger.intake(CLAIM))
        self.ledger.dispatch(self.delivery, self.gateway)

    def remit(self, lines, event_id="835-1"):
        self.ledger.receive({"sender": "payer", "id": event_id, "kind": "835",
                             "payer": "demo-payer", "reference": self.delivery, "lines": lines})

    def queue_of(self):
        routes = self.ledger.explain(self.delivery)["denial_routes"]
        return [r["queue"] for r in routes]

    def test_non_affirmation_routes_to_non_affirmation_and_is_not_appealable(self):
        self.remit([{"hcpcs": "64568", "group_code": "CO", "carc": "39", "rarc": "N210"}])
        self.assertEqual(["non_affirmation"], self.queue_of())
        self.assertIn("not appealable", self.ledger.explain(self.delivery)["denial_routes"][0]["remedy"])

    def test_utn_mismatch_routes_to_claim_correction(self):
        self.remit([{"hcpcs": "64568", "group_code": "CO", "carc": "284", "rarc": "MA130"}])
        self.assertEqual(["claim_correction"], self.queue_of())

    def test_documentation_request_routes_to_adr_response(self):
        self.remit([{"hcpcs": "64568", "group_code": "CO", "carc": "16", "rarc": "M62"}])
        self.assertEqual(["adr_response"], self.queue_of())

    def test_paid_line_has_no_queue(self):
        self.remit([{"hcpcs": "64568"}])
        self.assertEqual(["none"], self.queue_of())

    def test_unknown_remittance_field_is_refused_at_receipt(self):
        with self.assertRaises(ValueError):
            self.remit([{"hcpcs": "64568", "carc": "39", "colour": "blue"}])
        self.assertEqual([], self.ledger.find_unmatched_responses())

    def test_line_without_hcpcs_is_refused(self):
        with self.assertRaises(ValueError):
            self.remit([{"carc": "39"}])

    def test_no_router_means_no_routes(self):
        plain = Ledger(Path(tempfile.mkdtemp()) / "plain.db")
        plain.publish("v1", {})
        plain.activate("demo-payer", "v1")
        _, delivery = plain.stage(plain.intake(CLAIM))
        self.assertEqual([], plain.explain(delivery)["denial_routes"])


if __name__ == "__main__":
    unittest.main()
