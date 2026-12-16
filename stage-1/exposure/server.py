"""HTTP front end: stdlib threading server, HTTP/1.1 keep-alive, JSON errors only."""
import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .api import Service

INTERNAL = json.dumps({"error": {"code": "internal", "message": "internal error"}}).encode()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256
    allow_reuse_address = True


def make_handler(service: Service):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "exposure"
        sys_version = ""
        disable_nagle_algorithm = True   # no 40 ms delayed-ACK stall per response

        def log_message(self, fmt, *args):  # quiet: one line per request is too much at volume
            pass

        def _read_body(self) -> bytes:
            if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
                chunks = []
                while True:
                    size = int(self.rfile.readline().split(b";")[0].strip(), 16)
                    if size == 0:
                        while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                            pass
                        return b"".join(chunks)
                    chunks.append(self.rfile.read(size))
                    self.rfile.readline()
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(length) if length > 0 else b""

        def _serve(self, method):
            try:
                body = self._read_body()
            except (ValueError, OSError):
                self._send(422, json.dumps({"error": {"code": "validation_failed",
                                                      "message": "unreadable body"}}).encode())
                self.close_connection = True
                return
            path, _, query = self.path.partition("?")
            headers = {k.lower(): val for k, val in self.headers.items()}
            try:
                status, data = service.handle(method, path, query, headers, body)
            except Exception:  # pylint: disable=broad-except
                traceback.print_exc(file=sys.stderr)
                status, data = 500, INTERNAL
            self._send(status, data)

        def _send(self, status, data):
            self.send_response(status)
            if data is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data) if data else 0))
            self._headers_buffer.append(b"\r\n")
            if data:
                self._headers_buffer.append(data)   # headers and body in one write
            self.flush_headers()

        def do_GET(self):  # noqa: N802
            self._serve("GET")

        def do_POST(self):  # noqa: N802
            self._serve("POST")

        def do_PUT(self):  # noqa: N802
            self._serve("PUT")

        def do_DELETE(self):  # noqa: N802
            self._serve("DELETE")

        def do_PATCH(self):  # noqa: N802
            self._serve("PATCH")

    return Handler


def main():
    sys.set_int_max_str_digits(0)   # days have no upper bound (spec §3)
    port = int(os.environ.get("PORT", "8080"))
    data = os.environ.get("EXPOSURE_DATA", "/var/lib/exposure/state.db")
    service = Service(data)          # load state before listening: /health means ready
    server = Server(("0.0.0.0", port), make_handler(service))
    print(f"exposure listening on {port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
