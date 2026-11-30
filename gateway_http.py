"""HTTP gateway adapter: sends a delivery to a clearinghouse and confirms it by digest.

HttpClearinghouse implements the gateway contract the ledger uses:

- send(delivery_id, body) returns when the gateway has stored the payload, and raises
  otherwise. Every failure raises, so the ledger marks the delivery unknown and reconciles
  it instead of resending. A timeout or 5xx may mean the payload was stored, so it is
  treated as unknown. A 4xx means the gateway refused the payload.
- status(delivery_id) returns the SHA-256 of the payload the gateway stored under that key,
  or None if it has none. The ledger confirms the send when this equals the digest of the
  body it sent.

Contract the clearinghouse must meet (not vendor-specific; confirm with the vendor):

  POST {submit_path}  body: {"idempotency_key", "payload", "payload_sha256"}
      2xx: stored.  409: already stored; accepted only when its payload_sha256 matches.
      4xx otherwise: refused.  5xx, timeout or network error: outcome unknown.
  GET  {status_path}  404: nothing stored.  200: {"payload_sha256": "<hex>"}.

A clearinghouse that does not return a digest of what it stored cannot be used with this
adapter, because the ledger could never confirm a send.

Transport is injected. UrllibTransport is the real one; tests use a fake or a local server.
"""
import json
import urllib.error
import urllib.request

from claims import digest

SUBMIT_PATH = "/submissions"
STATUS_PATH = "/submissions/{key}"


class HttpClearinghouse:
    def __init__(self, transport, *, submit_path=SUBMIT_PATH, status_path=STATUS_PATH):
        self.transport = transport
        self.submit_path = submit_path
        self.status_path = status_path

    def send(self, delivery_id, body, *, lose_receipt=False):
        if lose_receipt:
            raise ValueError("lose_receipt is a simulator option, not a gateway option")
        status, reply = self.transport.post(self.submit_path, {
            "idempotency_key": str(delivery_id),
            "payload": body,
            "payload_sha256": digest(body),
        })
        if status in (200, 201, 202):
            return
        if status == 409:
            if reply.get("payload_sha256") == digest(body):
                return
            raise ValueError("Gateway holds a different payload under this key")
        if 400 <= status < 500:
            raise ValueError(f"Gateway refused the payload: HTTP {status}")
        raise ConnectionError(f"Gateway error, outcome unknown: HTTP {status}")

    def status(self, delivery_id):
        status, reply = self.transport.get(self.status_path.format(key=delivery_id))
        if status == 404:
            return None
        if status != 200:
            raise ConnectionError(f"Gateway status error: HTTP {status}")
        return reply.get("payload_sha256")


class UrllibTransport:
    """JSON over HTTPS with a bearer token. Returns (status, dict). Network errors raise."""

    def __init__(self, base_url, token, *, timeout=30):
        if not base_url.startswith("https://") and not base_url.startswith("http://localhost"):
            raise ValueError("base_url must use https (plain http is allowed only for localhost tests)")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _request(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, _json_or_empty(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, _json_or_empty(exc.read())

    def post(self, path, payload):
        return self._request("POST", path, payload)

    def get(self, path):
        return self._request("GET", path)


def _json_or_empty(raw):
    try:
        value = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}
