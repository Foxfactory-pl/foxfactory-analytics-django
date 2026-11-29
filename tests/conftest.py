"""A fake analytics server on localhost, so tests go through the real urllib code path."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from foxfactory_analytics.transports import reset_transport


class FakeServer:
    def __init__(self):
        self.requests: list[dict] = []
        # Queue of (status, body, headers) to answer with; empty -> 202 accepted.
        self.responses: list[tuple[int, dict, dict]] = []
        self.lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                with server.lock:
                    server.requests.append(
                        {"path": self.path, "headers": dict(self.headers), "body": body}
                    )
                    if server.responses:
                        status, payload, headers = server.responses.pop(0)
                    else:
                        n = len(body["events"]) if "events" in body else 1
                        status, payload, headers = 202, {"accepted": n, "duplicates": 0}, {}
                raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def reply(self, status: int, payload: dict | None = None, headers: dict | None = None):
        self.responses.append((status, payload or {}, headers or {}))

    @property
    def events(self) -> list[dict]:
        out = []
        for r in self.requests:
            body = r["body"]
            out.extend(body.get("events", [body]))
        return out

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    s = FakeServer()
    yield s
    s.close()


@pytest.fixture
def analytics(settings, server):
    """Analytics enabled against the fake server; returns a function to tweak settings."""

    def configure(**overrides):
        settings.FOXFACTORY_ANALYTICS = {
            "API_KEY": "fa_sk_test",
            "API_URL": server.url,
            "TRANSPORT": "sync",
            "MAX_RETRIES": 2,
            **overrides,
        }

    configure()
    yield configure
    reset_transport()


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """Retries back off with time.sleep in the client; make that instant."""
    import foxfactory_analytics.client as client

    monkeypatch.setattr(client.time, "sleep", lambda s: None)
