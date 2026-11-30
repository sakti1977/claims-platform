import copy
import os
import sqlite3
import tempfile
import unittest

from claims import Ledger, SimulatedClearinghouse
from worker import OutboxWorker
from x12_837p import ledger_formatter
from x12_responses import receive_responses
from test_x12_responses import interchange, tx_835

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

ROLES = {
    "ana": {"approver"},
    "rita": {"reviewer"},
    "ops": {"operator"},
    "root": {"admin"},
    "mallory": set(),
}


class Clock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        self.now += 1
        return f"2026-11-30T10:00:{self.now:02d}Z"


class AuditTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "ledger.db")
        self.clock = Clock()
        self.ledger = self.open(roles=None)
        self.gateway = SimulatedClearinghouse(os.path.join(self._tmp.name, "gateway.db"))
        self.addCleanup(self.gateway.db.close)
        self.ledger.publish("v1", {}, actor="root")
        self.ledger.activate(PAYER, "v1", actor="root")

    def open(self, roles):
        ledger = Ledger(self.path, formatter=ledger_formatter, roles=roles, clock=self.clock)
        self.addCleanup(ledger.db.close)
        return ledger

    def stage(self, ledger=None):
        ledger = ledger or self.ledger
        _, delivery = ledger.stage(ledger.intake(copy.deepcopy(CLAIM)))
        return delivery

    def actions(self, target=None):
        return [(row["actor"], row["action"]) for row in self.ledger.audit_log(target)]

    # Open mode: nothing is refused, everything is recorded.

    def test_open_mode_records_actions_with_actor_and_clock(self):
        delivery = self.stage()
        self.ledger.approve(delivery, "anyone")
        row = self.ledger.audit_log(f"delivery:{delivery}")[-1]
        self.assertEqual((row["actor"], row["action"]), ("anyone", "approve"))
        self.assertTrue(row["at"].startswith("2026-11-30T10:00:"))
        self.assertIn("digest", row["detail"])

    def test_publish_and_activate_are_recorded(self):
        self.assertIn(("root", "publish"), self.actions("bundle:v1"))
        self.assertIn(("root", "activate"), self.actions(f"payer:{PAYER}"))

    # Role checks

    def test_an_approver_without_the_role_is_refused_and_the_refusal_is_recorded(self):
        ledger = self.open(roles=ROLES)
        delivery = self.stage(ledger)
        with self.assertRaisesRegex(PermissionError, "may not approve"):
            ledger.approve(delivery, "mallory")
        self.assertIn(("mallory", "denied:approve"), self.actions_of(ledger, f"delivery:{delivery}"))
        approvals = ledger.db.execute("SELECT COUNT(*) FROM approval").fetchone()[0]
        self.assertEqual(approvals, 0)

    def test_an_approver_with_the_role_is_recorded(self):
        ledger = self.open(roles=ROLES)
        delivery = self.stage(ledger)
        ledger.approve(delivery, "ana")
        self.assertIn(("ana", "approve"), self.actions_of(ledger, f"delivery:{delivery}"))

    def test_gated_actions_without_an_actor_are_refused_when_roles_are_set(self):
        ledger = self.open(roles=ROLES)
        with self.assertRaisesRegex(PermissionError, "anonymous"):
            ledger.publish("v2", {})
        with self.assertRaisesRegex(PermissionError, "anonymous"):
            ledger.activate(PAYER, "v1")

    def test_only_an_admin_may_publish_or_activate(self):
        ledger = self.open(roles=ROLES)
        with self.assertRaises(PermissionError):
            ledger.publish("v2", {}, actor="ana")
        ledger.publish("v2", {}, actor="root")
        self.assertIn(("root", "publish"), self.actions_of(ledger, "bundle:v2"))

    def test_a_reviewer_is_needed_to_dismiss_and_the_dismissal_is_recorded(self):
        ledger = self.open(roles=ROLES)
        receive_responses(ledger, interchange(tx_835("ACCT1001", "PAYERCLM1")), sender="PAYER01", payer=PAYER)
        with self.assertRaises(PermissionError):
            ledger.dismiss_response("PAYER01", "5-0-0", reviewer="ana", reason="duplicate")
        ledger.dismiss_response("PAYER01", "5-0-0", reviewer="rita", reason="duplicate")
        self.assertIn(("rita", "dismiss"), self.actions_of(ledger, "response:PAYER01/5-0-0"))

    def test_an_operator_is_needed_to_reopen_an_escalated_delivery(self):
        ledger = self.open(roles=ROLES)
        delivery = self.stage(ledger)
        ledger.approve(delivery, "ana")

        class Down:
            def send(self, *args, **kwargs):
                raise ConnectionError("gateway down")

            def status(self, *args):
                raise ConnectionError("gateway down")

        worker = OutboxWorker(ledger, Down(), max_attempts=1, clock=lambda: 0)
        worker.run_once()
        self.assertEqual(worker.escalations()[0]["delivery"], delivery)
        with self.assertRaises(PermissionError):
            worker.reopen(delivery, actor="ana")
        worker.reopen(delivery, actor="ops")
        self.assertEqual(worker.escalations(), [])
        self.assertIn(("ops", "reopen"), self.actions_of(ledger, f"delivery:{delivery}"))

    def actions_of(self, ledger, target):
        return [(row["actor"], row["action"]) for row in ledger.audit_log(target)]

    # The audit log itself

    def test_the_audit_log_cannot_be_changed_or_deleted(self):
        with self.assertRaises(sqlite3.DatabaseError):
            self.ledger.db.execute("UPDATE audit SET actor='nobody'")
        with self.assertRaises(sqlite3.DatabaseError):
            self.ledger.db.execute("DELETE FROM audit")

    def test_audit_rows_are_ordered_and_filterable_by_target(self):
        delivery = self.stage()
        self.ledger.approve(delivery, "anyone")
        ids = [row["id"] for row in self.ledger.audit_log()]
        self.assertEqual(ids, sorted(ids))
        self.assertTrue(all(row["target"] == f"delivery:{delivery}"
                            for row in self.ledger.audit_log(f"delivery:{delivery}")))


if __name__ == "__main__":
    unittest.main()
