import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from factory.gateway import Gateway


class Upstream(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        Upstream.seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        if self.path.startswith("/v1/stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("transfer-encoding", "chunked")
            self.end_headers()
            for i in range(3):
                chunk = f"data: {i}\n\n".encode()
                self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                self.wfile.flush()
                time.sleep(0.4)
            self.wfile.write(b"0\r\n\r\n")
            return
        if self.path.startswith("/v1/fail"):
            out = b'{"error":"overloaded"}'
            self.send_response(529)
        else:
            out = json.dumps({"ok": True, "len": len(body)}).encode()
            self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


@pytest.fixture
def stack():
    Upstream.seen = []
    up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    gw = Gateway(f"http://127.0.0.1:{up.server_port}", api_key="sk-REAL", host="127.0.0.1", port=0)
    gw.start()
    yield gw, up
    gw.stop()
    up.shutdown()


def post(gw, path, body=b"{}", headers=None):
    c = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=10)
    c.request("POST", path, body=body, headers={"x-api-key": "dummy", "content-type": "application/json", **(headers or {})})
    return c, c.getresponse()


def test_injects_real_key_and_drops_the_dummy(stack):
    gw, _ = stack
    c, r = post(gw, "/v1/messages?beta=true", b'{"a":1}', {"authorization": "Bearer dummy", "anthropic-version": "2023-06-01"})
    assert r.status == 200 and json.loads(r.read()) == {"ok": True, "len": 7}
    h = Upstream.seen[0]["headers"]
    assert h["x-api-key"] == "sk-REAL" and "authorization" not in h
    assert h["anthropic-version"] == "2023-06-01"
    assert Upstream.seen[0]["path"] == "/v1/messages?beta=true"
    assert Upstream.seen[0]["body"] == b'{"a":1}'


def test_upstream_errors_pass_through(stack):
    gw, _ = stack
    c, r = post(gw, "/v1/fail")
    assert r.status == 529 and b"overloaded" in r.read()


def test_streaming_is_forwarded_incrementally(stack):
    gw, _ = stack
    t = time.time()
    c, r = post(gw, "/v1/stream")
    first = r.fp.readline() if False else r.read(8)
    assert time.time() - t < 1.0  # first bytes arrive before the stream ends (~1.2 s)
    rest = r.read()
    assert b"data: 0" in first + rest and b"data: 2" in rest


def test_large_body(stack):
    gw, _ = stack
    c, r = post(gw, "/v1/messages", b"x" * 2_000_000)
    assert json.loads(r.read())["len"] == 2_000_000


def test_upstream_down_gives_502(stack):
    gw, up = stack
    up.shutdown(); up.server_close()
    c, r = post(gw, "/v1/messages")
    assert r.status == 502


def test_usage_is_metered_per_request(stack):
    gw, _ = stack
    post(gw, "/v1/messages", b"{}", {"x-factory-run": "r1"})[1].read()
    post(gw, "/v1/messages", b"{}", {"x-factory-run": "r1"})[1].read()
    assert gw.requests == {"r1": 2}
