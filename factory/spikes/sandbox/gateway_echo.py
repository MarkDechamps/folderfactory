"""Fake model gateway (spike): logs requests, replies with a canned Messages API error-free response."""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        print("POST", self.path, "x-api-key=", self.headers.get("x-api-key"), "len", len(body), flush=True)
        out = json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": "spike gateway reached"}}).encode()
        self.send_response(400); self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out))); self.end_headers(); self.wfile.write(out)
    do_GET = do_POST
    def log_message(self, *a): pass

HTTPServer(("0.0.0.0", 8080), H).serve_forever()
