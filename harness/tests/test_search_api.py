import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from harness.search_api import HttpRequest, send


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.server.connections += 1

    def _reply(self, body: bytes):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self._reply(b"{}")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._reply(json.dumps({"results": []}).encode())

    def log_message(self, *args):
        pass


def test_searches_to_one_host_share_one_connection_opened_before_timing():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.connections = 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/search"
        calls = [send(HttpRequest("POST", url, headers={}, body={"q": str(i)})) for i in range(3)]
    finally:
        server.shutdown()
        server.server_close()
    assert [call.status for call in calls] == ["ok", "ok", "ok"]
    assert server.connections == 1
