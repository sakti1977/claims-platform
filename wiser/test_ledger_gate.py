import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from claims import Ledger, SimulatedClearinghouse  # noqa: E402
from ledger_gate import wiser_check  # noqa: E402

GOOD_UTN = "ABCDEFGH123456"


def wiser_claim(**overrides):
    claim = {
        "hospital": "h", "source": "w1", "revision": 1, "payer": "demo-payer",
        "type": "P", "service_date": "2026-03-10", "state": "TX",
        "decision_date": "2026-03-01", "diagnoses": ["G40.219"], "utns": [GOOD_UTN],
        "lines": [{"code": "64568", "units": 1, "cents": 12000}],
    }
    claim.update(overrides)
    return claim


class WiserLedgerGateTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        self.ledger = Ledger(path / "ledger.db", checks=[wiser_check])
        self.gateway = SimulatedClearinghouse(path / "gateway.db")
        self.addCleanup(self.gateway.db.close)
        self.addCleanup(self.ledger.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate("demo-payer", "v1")

    def test_in_scope_claim_with_valid_utn_is_staged_and_sent(self):
        findings, delivery = self.ledger.stage(self.ledger.intake(wiser_claim()))
        self.assertEqual([], findings)
        self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual("received", self.ledger.explain(delivery)["state"])

    def test_in_scope_claim_without_utn_is_held_and_cannot_dispatch(self):
        findings, delivery = self.ledger.stage(self.ledger.intake(wiser_claim(utns=[], source="w2")))
        self.assertTrue(any(f.startswith("WISeR BLOCKED") for f in findings))
        self.assertEqual("held", self.ledger.explain(delivery)["state"])
        with self.assertRaises(ValueError):
            self.ledger.dispatch(delivery, self.gateway)

    def test_out_of_state_claim_without_utn_is_staged(self):
        findings, delivery = self.ledger.stage(
            self.ledger.intake(wiser_claim(state="CA", utns=[], source="w3"))
        )
        self.assertEqual([], findings)
        self.ledger.dispatch(delivery, self.gateway)

    def test_out_of_state_claim_carrying_a_utn_is_blocked(self):
        findings, _ = self.ledger.stage(self.ledger.intake(wiser_claim(state="CA", source="w7")))
        self.assertTrue(any(f.startswith("WISeR BLOCKED") for f in findings))

    def test_claim_without_state_is_held_for_review(self):
        claim = wiser_claim(source="w4")
        del claim["state"]
        findings, delivery = self.ledger.stage(self.ledger.intake(claim))
        self.assertTrue(any("service state missing" in f for f in findings))
        self.assertEqual("held", self.ledger.explain(delivery)["state"])

    def test_undecided_line_is_held_for_review(self):
        findings, delivery = self.ledger.stage(
            self.ledger.intake(wiser_claim(diagnoses=[], utns=[], source="w5"))
        )
        self.assertTrue(any(f.startswith("WISeR NEEDS_REVIEW") for f in findings))
        self.assertEqual("held", self.ledger.explain(delivery)["state"])

    def test_agent_dry_run_sees_the_same_wiser_finding(self):
        claim_id = self.ledger.intake(wiser_claim(utns=[], source="w6"))
        proposed = wiser_claim(utns=[], source="w6")
        self.assertTrue(any(
            f.startswith("WISeR BLOCKED") for f in self.ledger.dry_run_scrub(claim_id, proposed)
        ))
        count = self.ledger.db.execute("SELECT count(*) FROM scrub").fetchone()[0]
        self.assertEqual(0, count)  # the dry run wrote nothing


if __name__ == "__main__":
    unittest.main()
