import contextlib
import copy
import fcntl
import io
import json
import os
import tempfile
import unittest

from claims import Ledger, SimulatedClearinghouse
from runner import lock_path_for, main, run_pass

PAYER = "demo-payer"

CLAIM = {
    "hospital": "demo-hospital", "source": "ACCT1001", "revision": 1, "payer": PAYER,
    "type": "P", "service_date": "2026-11-01", "patient_control": "ACCT1001",
    "lines": [{"code": "99213", "units": 1, "cents": 7500, "service_date": "2026-11-01"}],
}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = os.path.join(self._tmp.name, "ledger.db")
        self.gateway_db = os.path.join(self._tmp.name, "gateway.db")
        self.ledger = Ledger(self.db)
        self.addCleanup(self.ledger.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate(PAYER, "v1")
        self.gateway = SimulatedClearinghouse(self.gateway_db)
        self.addCleanup(self.gateway.db.close)
        self.lock = lock_path_for(self.db)

    def stage(self):
        _, delivery = self.ledger.stage(self.ledger.intake(copy.deepcopy(CLAIM)))
        return delivery

    def state(self, delivery):
        return self.ledger.explain(delivery)["state"]

    def test_a_pass_sends_a_staged_delivery(self):
        delivery = self.stage()
        report = run_pass(self.ledger, self.gateway, lock_path=self.lock)
        self.assertEqual(report["sent"], 1)
        self.assertEqual(self.state(delivery), "received")

    def test_a_pass_is_skipped_while_another_holds_the_lock(self):
        delivery = self.stage()
        holder = os.open(self.lock, os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report = run_pass(self.ledger, self.gateway, lock_path=self.lock)
        self.assertIn("skipped", report)
        self.assertEqual(self.state(delivery), "staged")

    def test_the_lock_is_released_after_a_pass(self):
        delivery = self.stage()
        run_pass(self.ledger, self.gateway, lock_path=self.lock)
        self.assertEqual(self.state(delivery), "received")
        # A later pass can take the lock again.
        self.assertNotIn("skipped", run_pass(self.ledger, self.gateway, lock_path=self.lock))

    def test_the_lock_is_released_when_the_pass_fails(self):
        self.stage()

        class Broken:
            def send(self, *args, **kwargs):
                raise RuntimeError("gateway down")

            def status(self, *args):
                raise RuntimeError("gateway down")

        run_pass(self.ledger, Broken(), lock_path=self.lock)
        self.assertNotIn("skipped", run_pass(self.ledger, self.gateway, lock_path=self.lock))

    def test_main_prints_a_json_summary(self):
        self.stage()
        self.ledger.db.close()
        self.gateway.db.close()
        out = io.StringIO()
        code = main(["--db", self.db, "--gateway", "simulated", "--gateway-db", self.gateway_db], out=out)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["sent"], 1)

    def test_main_refuses_zero_attempts(self):
        err = io.StringIO()
        code = main(["--db", self.db, "--gateway", "simulated", "--gateway-db", self.gateway_db,
                     "--max-attempts", "0"], err=err)
        self.assertEqual(code, 2)
        self.assertIn("at least 1", err.getvalue())

    def test_http_gateway_needs_a_url_and_a_token_in_the_environment(self):
        err = io.StringIO()
        self.assertEqual(main(["--db", self.db, "--gateway", "http", "--gateway-url", "https://gw.example"],
                              err=err, environ={}), 2)
        self.assertIn("CLAIMS_GATEWAY_TOKEN", err.getvalue())

    def test_http_gateway_refuses_plain_http_to_a_remote_host(self):
        err = io.StringIO()
        code = main(["--db", self.db, "--gateway", "http", "--gateway-url", "http://gw.example",
                     ], err=err, environ={"CLAIMS_GATEWAY_TOKEN": "t"})
        self.assertEqual(code, 2)
        self.assertIn("https", err.getvalue())

    def test_simulated_gateway_needs_its_database(self):
        err = io.StringIO()
        self.assertEqual(main(["--db", self.db, "--gateway", "simulated"], err=err), 2)

    def test_main_rejects_an_unknown_gateway(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            main(["--db", self.db, "--gateway", "production", "--gateway-db", self.gateway_db])
        self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
