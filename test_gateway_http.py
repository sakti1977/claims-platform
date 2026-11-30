import copy
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from claims import Ledger, digest
from gateway_http import HttpClearinghouse, UrllibTransport
from x12_837p import ledger_formatter

PAYLOAD = "ST*837*0001*005010X222A1~SE*2*0001~"


class FakeTransport:
    def __init__(self, post=(200, {}), get=(404, {})):
        self.post_reply = post
        self.get_reply = get
        self.posted = []
        self.gets = []

    def post(self, path, payload):
        self.posted.append((path, payload))
        return self.post_reply

    def get(self, path):
        self.gets.append(path)
        return self.get_reply


class AdapterTests(unittest.TestCase):
    def test_accepted_send_posts_the_key_payload_and_digest(self):
        transport = FakeTransport(post=(201, {}))
        HttpClearinghouse(transport).send(7, PAYLOAD)
        path, sent = transport.posted[0]
        self.assertEqual(path, "/submissions")
        self.assertEqual(sent, {"idempotency_key": "7", "payload": PAYLOAD,
                                "payload_sha256": digest(PAYLOAD)})

    def test_a_409_with_the_same_payload_is_an_idempotent_success(self):
        HttpClearinghouse(FakeTransport(post=(409, {"payload_sha256": digest(PAYLOAD)}))).send(7, PAYLOAD)

    def test_a_409_with_a_different_payload_is_refused(self):
        with self.assertRaisesRegex(ValueError, "different payload"):
            HttpClearinghouse(FakeTransport(post=(409, {"payload_sha256": "0" * 64}))).send(7, PAYLOAD)

    def test_a_4xx_refusal_raises_as_a_refusal(self):
        with self.assertRaisesRegex(ValueError, "refused the payload: HTTP 422"):
            HttpClearinghouse(FakeTransport(post=(422, {}))).send(7, PAYLOAD)

    def test_a_5xx_is_an_unknown_outcome(self):
        with self.assertRaisesRegex(ConnectionError, "outcome unknown"):
            HttpClearinghouse(FakeTransport(post=(503, {}))).send(7, PAYLOAD)

    def test_lose_receipt_is_a_simulator_option_only(self):
        with self.assertRaisesRegex(ValueError, "simulator option"):
            HttpClearinghouse(FakeTransport()).send(7, PAYLOAD, lose_receipt=True)

    def test_status_returns_the_stored_digest(self):
        transport = FakeTransport(get=(200, {"payload_sha256": digest(PAYLOAD)}))
        self.assertEqual(HttpClearinghouse(transport).status(7), digest(PAYLOAD))
        self.assertEqual(transport.gets, ["/submissions/7"])

    def test_status_404_means_nothing_is_stored(self):
        self.assertIsNone(HttpClearinghouse(FakeTransport(get=(404, {}))).status(7))

    def test_status_server_error_raises(self):
        with self.assertRaises(ConnectionError):
            HttpClearinghouse(FakeTransport(get=(500, {}))).status(7)

    def test_transport_requires_https_outside_localhost(self):
        with self.assertRaisesRegex(ValueError, "https"):
            UrllibTransport("http://gateway.example.com", "token")
        UrllibTransport("https://gateway.example.com", "token")
        UrllibTransport("http://localhost:9999", "token")


class _Store:
    def __init__(self):
        self.items = {}
        self.post_status = None  # force a status for the next POST, e.g. 503


class _Handler(BaseHTTPRequestHandler):
    store = None

    def log_message(self, *args):
        pass

    def _reply(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _authorized(self):
        return self.headers.get("Authorization") == "Bearer test-token"

    def do_POST(self):
        if not self._authorized():
            return self._reply(401, {})
        length = int(self.headers.get("Content-Length", 0))
        message = json.loads(self.rfile.read(length))
        if self.store.post_status:
            status, self.store.post_status = self.store.post_status, None
            return self._reply(status, {})
        key = message["idempotency_key"]
        stored = digest(message["payload"])  # the gateway computes its own digest
        if key in self.store.items:
            return self._reply(409, {"payload_sha256": self.store.items[key]})
        self.store.items[key] = stored
        return self._reply(201, {})

    def do_GET(self):
        if not self._authorized():
            return self._reply(401, {})
        key = self.path.rsplit("/", 1)[-1]
        if key not in self.store.items:
            return self._reply(404, {})
        return self._reply(200, {"payload_sha256": self.store.items[key]})


class LocalServerLedgerTests(unittest.TestCase):
    """Runs the real UrllibTransport against a local HTTP server, through the ledger."""

    def setUp(self):
        self.store = _Store()
        handler = type("Handler", (_Handler,), {"store": self.store})
        server = HTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.gateway = HttpClearinghouse(UrllibTransport(f"http://localhost:{server.server_port}", "test-token"))

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ledger = Ledger(os.path.join(self._tmp.name, "ledger.db"), formatter=ledger_formatter)
        self.addCleanup(self.ledger.db.close)
        self.ledger.publish("v1", {})
        self.ledger.activate("demo-payer", "v1")

    def stage(self):
        claim = {
            "hospital": "demo-hospital", "source": "ACCT1001", "revision": 1, "payer": "demo-payer",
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
        _, delivery = self.ledger.stage(self.ledger.intake(claim))
        return delivery

    def test_a_delivery_is_confirmed_through_the_real_transport(self):
        delivery = self.stage()
        self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual(self.ledger.explain(delivery)["state"], "received")

    def test_a_server_error_leaves_the_delivery_unknown_not_resent(self):
        delivery = self.stage()
        self.store.post_status = 503
        with self.assertRaises(ConnectionError):
            self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual(self.ledger.explain(delivery)["state"], "unknown")

    def test_bad_token_is_a_refusal_and_leaves_the_delivery_unknown(self):
        delivery = self.stage()
        self.gateway.transport.token = "wrong"
        with self.assertRaises(ValueError):
            self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual(self.ledger.explain(delivery)["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
