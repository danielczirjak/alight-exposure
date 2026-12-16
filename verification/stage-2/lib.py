"""HTTP client, fixture and assertion helpers for the black-box checks. Standard library only."""
from __future__ import annotations

import http.client
import itertools
import json
import os
import threading
import time
from urllib.parse import urlsplit

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8080")

CHECKS = []          # (name, ledger tags, function)


PRODUCT_ONLY = set()


def product_only(fn):
    """Marks a check that needs the product's own export format or import rules; skipped when SELFTEST is set."""
    PRODUCT_ONLY.add(f"{fn.__module__}.{fn.__name__}")
    return fn


def check(*tags):
    def deco(fn):
        CHECKS.append((f"{fn.__module__}.{fn.__name__}", tags, fn))
        return fn
    return deco


class Failure(AssertionError):
    pass


def expect(cond, message):
    if not cond:
        raise Failure(message)


def eq(got, want, what):
    if got != want:
        raise Failure(f"{what}\n      expected: {json.dumps(want)[:700]}\n      got:      {json.dumps(got)[:700]}")


class Resp:
    def __init__(self, status, raw, seconds, what):
        self.status, self.raw, self.seconds, self.what = status, raw, seconds, what
        try:
            self.json = json.loads(raw) if raw else None
        except ValueError:
            self.json = None

    @property
    def code(self):
        try:
            return self.json["error"]["code"]
        except (TypeError, KeyError):
            return None

    def __repr__(self):
        return f"{self.status} {self.raw[:400].decode('utf-8', 'replace')}"


_local = threading.local()


def request(method, path, body=None, token=None, key=None, raw=None, headers=None, base=None,
            timeout=15.0):
    """One request on a fresh-or-kept connection. `raw` overrides `body` (bytes sent as is)."""
    u = urlsplit(base or BASE_URL)
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = {}
    h = {}
    if token is not None:
        h["Authorization"] = f"Bearer {token}"
    if key is not None:
        h["Idempotency-Key"] = key
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    if data is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    what = f"{method} {path} key={key!r} body={(data or b'')[:300].decode('utf-8', 'replace')}"
    for attempt in (0, 1):
        c = conns.get(u.netloc)
        reused = c is not None
        if c is None:
            c = conns[u.netloc] = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
        else:                                   # a kept connection keeps its old timeout unless told otherwise
            c.timeout = timeout
            if c.sock is not None:
                c.sock.settimeout(timeout)
        t0 = time.monotonic()
        try:
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            payload = r.read()
            if r.will_close:
                c.close()
                conns.pop(u.netloc, None)
            return Resp(r.status, payload, time.monotonic() - t0, what)
        except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError,
                http.client.CannotSendRequest):
            c.close()
            conns.pop(u.netloc, None)
            if not (reused and attempt == 0):
                raise
        except Exception:
            c.close()
            conns.pop(u.netloc, None)
            raise


def want(resp, status, code=None, note=""):
    if resp.status != status or (code is not None and resp.code != code):
        raise Failure(f"{note}\n      request:  {resp.what}\n      expected: {status} {code or ''}\n      got:      {resp!r}")
    if status >= 400:
        e = (resp.json or {}).get("error") if isinstance(resp.json, dict) else None
        if not (isinstance(e, dict) and isinstance(e.get("code"), str) and isinstance(e.get("message"), str)):
            raise Failure(f"R31 error body is not {{'error':{{'code','message'}}}}\n      request: {resp.what}\n      got: {resp!r}")
    return resp


_keys = itertools.count(1)
_run = f"{os.getpid()}-{int(time.time() * 1000)}"


def newkey():
    return f"k-{_run}-{next(_keys)}"


def dep(did, team="t1", crit=3, windows=(0, 1, 2, 3, 4, 5, 6)):
    return {"deployment_id": did, "team_id": team, "criticality": crit, "windows": list(windows)}


def fleet(deployments=None, teams=("t1", "t2")):
    return {
        "teams": [{"team_id": t, "token": f"tok-{t}"} for t in teams],
        "deployments": deployments if deployments is not None else
        [dep("d1", "t1", 3), dep("d2", "t1", 2), dep("d3", "t2", 5)],
        "feed_token": "tok-feed", "scanner_token": "tok-scanner", "ops_token": "tok-ops",
    }


FEED, SCAN, OPS, T1, T2 = "tok-feed", "tok-scanner", "tok-ops", "tok-t1", "tok-t2"


def reset(body=None):
    return want(request("POST", "/_test/reset", body if body is not None else fleet()), 204, note="reset")


def get(path, token=OPS):
    return request("GET", path, token=token)


def post(path, body, token=OPS, key=None):
    return request("POST", path, body, token=token, key=key if key is not None else newkey())


def _eco(ecosystem):
    return {} if ecosystem is None else {"ecosystem": ecosystem}


def release(package, version, day=0, token=FEED, key=None, eco=None):
    return post("/releases", {**_eco(eco), "package": package, "version": version, "day": day}, token, key)


def releases(package, *versions, day=0, eco=None):
    for v in versions:
        want(release(package, v, day, eco=eco), 201, note="setup release")


def yank(package, version, day=0, token=FEED, key=None, eco=None):
    return post("/yanks", {**_eco(eco), "package": package, "version": version, "day": day}, token, key)


def freeze(did, first, until, day=0, token=OPS, key=None):
    return post("/freezes", {"deployment_id": did, "from": first, "until": until, "day": day}, token, key)


def rng(introduced, fixed):
    return {"introduced": introduced, "fixed": fixed}


def adv_body(aid, package="libz", ranges=None, severity=75, likelihood=120, day=0, eco=None):
    return {"advisory_id": aid, **_eco(eco), "package": package,
            "ranges": ranges if ranges is not None else [rng("1.0.0", "1.2.0")],
            "severity": severity, "likelihood": likelihood, "day": day}


def advisory(aid, package="libz", ranges=None, severity=75, likelihood=120, day=0, token=FEED, key=None, eco=None):
    return post("/advisories", adv_body(aid, package, ranges, severity, likelihood, day, eco), token, key)


def exploited(aid, day=0, token=FEED, key=None):
    return post(f"/advisories/{aid}/exploited", {"day": day}, token, key)


def entry(spec, version):
    """'heron/libz' -> a scan entry in heron; a bare name is sent without an ecosystem."""
    if "/" in spec:
        eco, package = spec.split("/")
        return {"ecosystem": eco, "package": package, "version": version}
    return {"package": spec, "version": version}


def scan(did, packages, day=0, token=SCAN, key=None):
    return post(f"/deployments/{did}/scans", {"day": day, "packages": [entry(p, v) for p, v in packages.items()]}, token, key)


def change(did, day=0, token=OPS, key=None, **fields):
    return post(f"/deployments/{did}/changes", {"day": day, **fields}, token, key)


def plan(day, slots, token=OPS, key=None):
    return post("/plans", {"day": day, "slots": slots}, token, key)


def rotate(new, day=0, token=OPS, key=None, **who):
    return post("/tokens", {**who, "token": new, "day": day}, token, key)


def all_exposures(token=OPS, limit=500):
    out, after = [], None
    while True:
        path = f"/exposures?limit={limit}" + (f"&after={after}" if after else "")
        r = want(get(path, token), 200)
        page = r.json["exposures"]
        out += page
        if not r.json["has_more"]:
            return out
        expect(page, f"has_more true on an empty page: {path}")
        nxt = f"{page[-1]['deployment_id']}/{page[-1]['advisory_id']}"
        expect(nxt != after, f"pagination does not advance at {path}")
        after = nxt


def summary():
    return want(get("/summary"), 200).json


def deployment(did, token=OPS):
    return want(get(f"/deployments/{did}", token), 200).json["deployment"]
