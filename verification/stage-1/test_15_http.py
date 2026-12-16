"""R31 below the router: methods, request lines and headers that an HTTP library may answer by itself."""
import json
import socket
from urllib.parse import urlsplit

from lib import *


def exchange(data):
    u = urlsplit(BASE_URL)
    out = b""
    with socket.create_connection((u.hostname, u.port), timeout=5) as s:
        try:
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        try:
            while chunk := s.recv(65536):
                out += chunk
        except OSError:
            pass
    return out


def problem(label, data):
    out = exchange(data)
    if not out:
        return f"{label}: the connection was closed with no answer"
    head, sep, body = out.partition(b"\r\n\r\n")
    if not out.startswith(b"HTTP/"):
        head, body = b"(no status line)", out
    try:
        e = json.loads(body)["error"]
        if isinstance(e["code"], str) and isinstance(e["message"], str):
            return None
    except (ValueError, KeyError, TypeError):
        pass
    first = head.split(b"\r\n")[0].decode("latin-1")
    return f"{label}: {first} | body {' '.join(body[:160].decode('latin-1').split())!r}"


def req(line, extra=b""):
    return line + b"\r\nHost: x\r\nConnection: close\r\nContent-Length: 0\r\n" + extra + b"\r\n"


@check("R31")
def methods_the_api_does_not_have():
    wrong = [p for m in ["OPTIONS", "TRACE", "PUT", "DELETE", "PATCH", "FROB"]
             if (p := problem(f"{m} /plans", req(f"{m} /plans HTTP/1.1".encode())))]
    expect(not wrong, "not answered with the JSON error shape:\n      " + "\n      ".join(wrong))


@check("R31")
def head_is_not_answered_with_an_html_page():
    out = exchange(req(b"HEAD /nope HTTP/1.1"))
    head = out.split(b"\r\n\r\n")[0].lower()
    expect(out.startswith(b"HTTP/"), f"no HTTP answer to HEAD: {out[:200]!r}")
    expect(b"text/html" not in head, f"HEAD /nope is answered as an HTML error page: {head[:300].decode('latin-1')!r}")


@check("R31")
def broken_request_lines():
    cases = [("one word", b"GARBAGE\r\n\r\n"), ("four words", b"GET /a b HTTP/1.1\r\n\r\n"),
             ("bad version", b"GET /health HTTP/abc\r\n\r\n"), ("HTTP/9.9", b"GET /health HTTP/9.9\r\n\r\n")]
    wrong = [p for label, d in cases if (p := problem(label, d))]
    expect(not wrong, "not answered with the JSON error shape:\n      " + "\n      ".join(wrong))


@check("R31")
def oversized_request_line_and_headers():
    cases = [("70 kB header line", req(b"GET /summary HTTP/1.1", b"X-Big: " + b"a" * 70_000 + b"\r\n")),
             ("200 headers", req(b"GET /summary HTTP/1.1", b"".join(b"X-%d: a\r\n" % i for i in range(200)))),
             ("70 kB request line", req(b"GET /" + b"a" * 70_000 + b" HTTP/1.1"))]
    wrong = []
    for label, d in cases:
        out = exchange(d)
        # a service may accept a large request; what it may not do is refuse it in another shape
        if out.startswith(b"HTTP/") and out.split(b" ", 2)[1][:1] == b"2":
            continue
        if (p := problem(label, d)):
            wrong.append(p)
    expect(not wrong, "not answered with the JSON error shape:\n      " + "\n      ".join(wrong))
    want(request("GET", "/health"), 200, note="still serving")


@check("R31")
def a_request_line_without_a_version():
    # Lead's ruling: an HTTP/1.1 status line with the JSON envelope (400 validation_failed), or the normal routed answer.
    data = b"GET /summary\r\n\r\n"
    out = exchange(data)
    expect(out, "GET /summary with no version: the connection was closed with no answer")
    expect(out.startswith(b"HTTP/1.1 "), f"no HTTP/1.1 status line: {out[:200]!r}")
    p = problem("no version", data)
    expect(p is None, p)


@check("R31")
def other_request_lines_without_a_version():
    wrong = []
    for label, data in [("GET /health", b"GET /health\r\n\r\n"), ("GET /nope", b"GET /nope\r\n\r\n"), ("POST /plans", b"POST /plans\r\n\r\n")]:
        out = exchange(data)
        if not out.startswith(b"HTTP/1.1 "):
            wrong.append(f"{label}: no HTTP/1.1 status line: {out[:200]!r}")
        elif out.split(b" ", 2)[1][:1] != b"2" and (p := problem(label, data)):
            wrong.append(p)
    expect(not wrong, "\n      ".join(wrong))
    want(request("GET", "/health"), 200, note="still serving")
