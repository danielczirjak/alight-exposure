"""HTTP front end: stdlib threading server, HTTP/1.1 keep-alive, JSON errors only."""
import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .api import Service

SMALL = 64 * 1024     # bodies up to this size go out in the same write as their headers
INTERNAL = json.dumps({"error": {"code": "internal", "message": "internal error"}}).encode()


class UnreadableBody(Exception):
    pass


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

        def _body_line(self):
            line = self.rfile.readline(SMALL + 1)
            if len(line) > SMALL or not line.endswith(b"\n"):
                raise UnreadableBody
            return line

        def _blocks(self, remaining):
            if remaining < 0:
                raise UnreadableBody
            while remaining:
                block = self.rfile.read(min(remaining, 256 * 1024))
                if not block:
                    raise UnreadableBody
                remaining -= len(block)
                yield block

        def _read_body(self):
            try:
                if "chunked" not in self.headers.get("Transfer-Encoding", "").lower():
                    yield from self._blocks(int(self.headers.get("Content-Length") or 0))
                    return
                while True:
                    size = int(self._body_line().split(b";", 1)[0].strip(), 16)
                    if size == 0:
                        while self._body_line() not in (b"\r\n", b"\n"):
                            pass
                        return
                    yield from self._blocks(size)
                    if self._body_line() not in (b"\r\n", b"\n"):
                        raise UnreadableBody
            except (ValueError, OSError) as exc:
                raise UnreadableBody from exc

        def _serve(self, method):
            path, _, query = self.path.partition("?")
            headers = {k.lower(): val for k, val in self.headers.items()}
            content_type = "application/json"
            try:
                answer = service.handle(method, path, query, headers, self._read_body())
                status, data = answer[0], answer[1]
                if len(answer) > 2:              # the dashboard's page and assets
                    content_type = answer[2]
            except UnreadableBody:
                self.close_connection = True
                status, data = 422, json.dumps({"error": {"code": "validation_failed",
                                                         "message": "unreadable body"}}).encode()
            except Exception:  # pylint: disable=broad-except
                self.close_connection = True
                traceback.print_exc(file=sys.stderr)
                status, data = 500, INTERNAL
            self._send(status, data, content_type)

        def _send(self, status, data, content_type="application/json"):
            if self.request_version not in ("HTTP/1.0", "HTTP/1.1"):
                # A request line without a version is read as HTTP/0.9, for which the stdlib
                # writes no status line or headers: answer as HTTP/1.1 and close.
                self.request_version = "HTTP/1.1"
                self.close_connection = True
            self.send_response(status)
            if data is not None:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data) if data else 0))
            self._headers_buffer.append(b"\r\n")
            body = data if data and self.command != "HEAD" else b""
            if len(body) <= SMALL:
                self._headers_buffer.append(body)   # headers and body in one write
                self.flush_headers()
            else:
                self.flush_headers()                # a large body (an export) is sent from
                self.wfile.write(memoryview(body))  # the cached bytes, never copied

        def __getattr__(self, name):
            # Every method (HEAD, OPTIONS, TRACE, any token) goes through the router, so an
            # unrouted one answers 404 not_found in the error envelope.
            if name.startswith("do_"):
                return lambda: self._serve(name[3:])
            raise AttributeError(name)

        def send_error(self, code, message=None, explain=None):
            """The standard library's protocol errors (bad request line, oversized header,
            unsupported version, ...) in the JSON error envelope, never HTML."""
            name = "not_found" if code == 404 else "validation_failed" if code < 500 \
                else "unsupported"
            body = json.dumps({"error": {"code": name,
                                         "message": message or explain or "bad request"}})
            data = body.encode("utf-8", "replace")
            self.close_connection = True
            # An unparseable request line leaves the stdlib's HTTP/0.9 default, under which it
            # writes no status line or headers: answer as HTTP/1.1 instead.
            if getattr(self, "request_version", "HTTP/0.9") not in ("HTTP/1.0", "HTTP/1.1"):
                self.request_version = "HTTP/1.1"
            try:
                self.send_response(code, message)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self._headers_buffer.append(b"\r\n")
                if self.command != "HEAD" and code >= 200 and code not in (204, 304):
                    self._headers_buffer.append(data)
                self.flush_headers()
            except OSError:
                pass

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
