"""Groq's edge answers HTTP 403 (error 1010) to Python's default User-Agent."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import provider_registry as pr


class _Edge(BaseHTTPRequestHandler):
    def do_GET(self):
        if "python-urllib" in (self.headers.get("User-Agent") or "").lower():
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b"error code: 1010")
            return
        body = json.dumps({"data": [{"id": "llama-test"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_discovery_request_is_not_refused_by_an_edge_that_blocks_python_urllib():
    srv = HTTPServer(("127.0.0.1", 0), _Edge)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        status, body, err = pr._http_json(
            f"http://127.0.0.1:{srv.server_port}/models", "k" * 20
        )
    finally:
        srv.shutdown()
    assert status == 200, (status, err)
    assert body["data"][0]["id"] == "llama-test"
