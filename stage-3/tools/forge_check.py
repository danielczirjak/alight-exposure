"""Single-field forgeries of an export, digest recomputed: every one must be refused with 422.

    BASE_URL=http://127.0.0.1:8080 python3 tools/forge_check.py

Builds a small history (reset, releases, advisory, scan, change, flag, token, plan, refusals),
exports it, then edits each scalar of the document's state one at a time, recomputes the digest
and imports. Prints every edit the service accepted. Not part of the image.
"""
import copy
import hashlib
import json
import os
import urllib.request

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8080")
TOKENS = {"feed": "f-tok", "scanner": "s-tok", "ops": "o-tok"}


def call(method, path, body=None, token=None, key=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    if key:
        req.add_header("Idempotency-Key", key)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def digest(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


def leaves(node, path=()):
    if isinstance(node, dict):
        for k, val in node.items():
            yield from leaves(val, path + (k,))
    elif isinstance(node, list):
        for i, val in enumerate(node):
            yield from leaves(val, path + (i,))
    else:
        yield path, node


def mutated(value):
    if isinstance(value, bool):
        return [not value]
    if isinstance(value, int):
        return [value + 1] + ([value - 1] if value > 0 else [])
    if isinstance(value, str):
        out = [value + "x"]
        try:
            inner = json.loads(value)           # a response text: edit inside it too
        except ValueError:
            return out
        for path, leaf in leaves(inner):
            for other in mutated(leaf):
                edited = copy.deepcopy(inner)
                set_at(edited, path, other)
                out.append(json.dumps(edited, separators=(",", ":"), ensure_ascii=False))
        return out
    if value is None:
        return [0]
    return []


def set_at(node, path, value):
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = value


def main():
    reset = {"teams": [{"team_id": "t1", "token": "t1-tok"}],
             "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                              "windows": [0, 3]},
                             {"deployment_id": "d2", "team_id": "t1", "criticality": 2,
                              "windows": [0]}],
             "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"],
             "ops_token": TOKENS["ops"]}
    assert call("POST", "/_test/reset", reset)[0] == 204
    n = 0

    def post(path, body, who):
        nonlocal n
        n += 1
        return call("POST", path, body, TOKENS[who], f"k{n}")[0]

    for v in ("1.0.0", "1.1.0", "1.2.0"):
        post("/releases", {"package": "libz", "version": v, "day": 1}, "feed")
    post("/advisories", {"advisory_id": "A1", "package": "libz", "ranges": [
        {"introduced": "1.0.0", "fixed": "1.2.0"}], "severity": 75, "likelihood": 120,
        "day": 2}, "feed")
    post("/deployments/d1/scans", {"day": 4, "packages": [
        {"package": "libz", "version": "1.0.0"}]}, "scanner")
    post("/deployments/d1/changes", {"day": 5, "criticality": 5, "windows": [1, 4]}, "ops")
    post("/advisories/A1/exploited", {"day": 6}, "feed")
    post("/tokens", {"role": "feed", "token": "f-tok-2", "day": 6}, "ops")
    TOKENS["feed"] = "f-tok-2"
    post("/plans", {"day": 7, "slots": 3}, "ops")
    post("/releases", {"package": "libz", "version": "1.0.0", "day": 7}, "feed")  # refusal
    post("/plans", {"day": 3, "slots": 1}, "ops")                                 # stale
    status, raw = call("GET", "/_test/export")
    assert status == 200
    doc = json.loads(raw)
    assert digest(doc["state"]) == doc["digest"], "digest scheme changed"
    accepted, tried = [], 0
    for path, leaf in list(leaves(doc["state"])):
        for other in mutated(leaf):
            bad = copy.deepcopy(doc)
            set_at(bad["state"], path, other)
            bad["digest"] = digest(bad["state"])
            tried += 1
            status, body = call("POST", "/_test/import", bad)
            if status != 422:
                accepted.append(f"{path}: {leaf!r} -> {other!r} answered {status}")
                assert call("POST", "/_test/import", raw=None) if False else True
                call("POST", "/_test/import", json.loads(raw))
    status, _ = call("POST", "/_test/import", json.loads(raw))
    print(f"{tried} single-field forgeries, {len(accepted)} accepted; control import {status}")
    for line in accepted:
        print("  accepted:", line)


if __name__ == "__main__":
    main()
