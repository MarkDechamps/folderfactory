"""Model gateway: holds the real API key and injects it, so agent containers only see a dummy.

Reverse proxy to the provider base URL. Streaming responses are forwarded as they arrive.
Counts requests per ``x-factory-run`` header (full token metering for ticket 10 is a follow-up).
"""

from __future__ import annotations

import http.client
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length"}


class Gateway:
    def __init__(self, upstream: str, api_key: str, host: str = "0.0.0.0", port: int = 8080):
        self.upstream = urlsplit(upstream)
        self.api_key = api_key
        self.requests: dict[str, int] = {}
        gw = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                gw._forward(self)

            do_GET = do_POST

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_port
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _forward(self, h: BaseHTTPRequestHandler) -> None:
        run = h.headers.get("x-factory-run", "-")
        self.requests[run] = self.requests.get(run, 0) + 1
        body = h.rfile.read(int(h.headers.get("content-length", 0) or 0))
        headers = {k: v for k, v in h.headers.items()
                   if k.lower() not in HOP and k.lower() not in ("x-api-key", "authorization", "x-factory-run")}
        headers["x-api-key"] = self.api_key
        up = self.upstream
        conn_cls = http.client.HTTPSConnection if up.scheme == "https" else http.client.HTTPConnection
        try:
            conn = conn_cls(up.hostname, up.port or (443 if up.scheme == "https" else 80), timeout=600)
            conn.request(h.command, h.path, body=body or None, headers=headers)
            resp = conn.getresponse()
        except OSError as e:
            msg = f'{{"error":"gateway could not reach the provider: {type(e).__name__}"}}'.encode()
            h.send_response(502)
            h.send_header("content-type", "application/json")
            h.send_header("content-length", str(len(msg)))
            h.send_header("connection", "close")
            h.end_headers()
            h.wfile.write(msg)
            h.close_connection = True
            return
        h.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() not in HOP:
                h.send_header(k, v)
        h.send_header("connection", "close")  # body is delimited by closing: simple and streams as it comes
        h.end_headers()
        try:
            while chunk := resp.read1(8192):
                h.wfile.write(chunk)
                h.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            conn.close()
            h.close_connection = True


if __name__ == "__main__":  # container entrypoint: UPSTREAM, GATEWAY_API_KEY, PORT
    import os
    import time

    gw = Gateway(os.environ["UPSTREAM"], os.environ["GATEWAY_API_KEY"], host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
    gw.start()
    print("gateway listening", gw.port, flush=True)
    while True:
        time.sleep(3600)
