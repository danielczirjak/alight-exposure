"""A throwaway HTTP front for model.py, used only to prove the checks themselves run and
pass against something that follows the spec. Not product code, not a reference design.

usage: python3 stub.py PORT [HOST [STATE_FILE]]   (STATE_FILE: persist after every POST,
so container_checks.py can be self-tested with kills)
"""
import copy
import hashlib
import json
import os
import pathlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from model2 import Model, key  # noqa: E402

model, lock = Model(), threading.Lock()
FIELDS = ["teams", "deps", "tokens", "held", "releases", "advisories", "open", "plans", "day", "memory"]


def encode():
    s = {
        "deps": {i: {**d, "packages": sorted([e, p, v] for (e, p), v in d["packages"].items()), "freezes": [list(f) for f in d["freezes"]]} for i, d in model.deps.items()}, "tokens": model.tokens, "held": sorted(model.held),
        "teams": sorted(model.teams), "advisories": model.advisories, "day": model.day,
        "releases": [[e, p, sorted([r["text"], r["yanked"]] for r in v.values())] for (e, p), v in sorted(model.releases.items())],
        "open": [[d, a, e] for (d, a), e in model.open.items()],
        "plans": [[d, p] for d, p in model.plans.items()],
        "memory": [[c, k, list(v)] for (c, k), v in model.memory.items()],
    }
    text = json.dumps(s, sort_keys=True)
    return {"state": s, "digest": hashlib.sha256(text.encode()).hexdigest()}


def decode_stage1(doc):
    s = doc["state"]
    if hashlib.sha256(json.dumps(s, sort_keys=True, separators=(",", ":")).encode()).hexdigest() != doc["digest"]:
        raise ValueError
    model.load_reset(s["_reset"])
    for caller, k, path, body, status, text in s["_log"]:
        if status in (200, 201):
            parts = path.strip("/").split("/")
            name = parts[0] if len(parts) == 1 else parts[2]
            ups = [{"ecosystem": "plain", **u} for u in json.loads(text).get("plan", {}).get("upgrades", [])]
            model.apply(name, parts, body, None, lambda d, n, u=ups: u)
            model.day = max(model.day, body["day"])
        model.memory[caller, k] = (path, body, status, text)


def decode(doc):
    if isinstance(doc, dict) and doc.get("format") == "exposure-state":
        return decode_stage1(doc)
    if not isinstance(doc, dict) or set(doc) != {"state", "digest"}:
        raise ValueError
    if hashlib.sha256(json.dumps(doc["state"], sort_keys=True).encode()).hexdigest() != doc["digest"]:
        raise ValueError
    s = copy.deepcopy(doc["state"])
    model.deps, model.tokens, model.held = s["deps"], s["tokens"], set(s["held"])
    model.teams, model.advisories, model.day = set(s["teams"]), s["advisories"], s["day"]
    model.releases = {(e, p): {key(e, t): {"text": t, "yanked": y} for t, y in rows} for e, p, rows in s["releases"]}
    for d in model.deps.values():
        d["packages"] = {(e, p): v for e, p, v in d["packages"]}
        d["freezes"] = [tuple(f) for f in d["freezes"]]
    model.open = {(d, a): e for d, a, e in s["open"]}
    model.plans = {d: p for d, p in s["plans"]}
    model.memory = {(c, k): tuple(v) for c, k, v in s["memory"]}


HOST = sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1"
STATE = sys.argv[3] if len(sys.argv) > 3 else None


def persist():
    with open(STATE + ".tmp", "w") as f:
        json.dump(encode(), f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(STATE + ".tmp", STATE)


if STATE and os.path.exists(STATE):
    with open(STATE) as f:
        decode(json.load(f))


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *a):
        pass

    def answer(self, status, obj):
        data = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.go("GET")

    def do_POST(self):
        self.go("POST")

    def do_PUT(self):
        self.go("PUT")

    def do_PATCH(self):
        self.go("PATCH")

    def do_DELETE(self):
        self.go("DELETE")

    def go(self, method):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        auth = self.headers.get("Authorization") or ""
        token = auth[7:] if auth.startswith("Bearer ") else None
        if token is not None:
            try:
                token = token.encode("latin-1").decode("utf-8")
            except UnicodeError:
                pass
        if self.path == "/dashboard":
            page = (pathlib.Path(__file__).resolve().parent / "dashboard.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        with lock:
            if self.path == "/_test/export":
                out = 200, encode()
            elif self.path == "/_test/import":
                try:
                    decode(json.loads(raw))
                    out = 204, None
                except (ValueError, KeyError, TypeError, AssertionError):
                    out = 422, {"error": {"code": "validation_failed", "message": "bad document"}}
            else:
                out = model.handle(method, self.path, token, self.headers.get("Idempotency-Key"), raw)
            out = out[0], copy.deepcopy(out[1])
            if STATE and method == "POST":
                persist()
        self.answer(*out)


class S(ThreadingHTTPServer):
    request_queue_size = 256


S((HOST, int(sys.argv[1])), H).serve_forever()
