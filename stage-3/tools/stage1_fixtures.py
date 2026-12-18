"""Make stage-1 export fixtures for stage-2's T25 (import of a stage-1 export).

    <harness venv python> -B tools/stage1_fixtures.py --url http://127.0.0.1:18750 --out DIR

Run against a container of the frozen stage-1 image (stage-1/ at 46d5a61). Writes, for each
state, `<name>.json` (the stage-1 export, unchanged) and `<name>.requests.json`: the current
tokens and some requests made before the export, each with the key, body and the exact answer
stage 1 gave, so a stage-2 service that imported the export can be asked to repeat them.
States: `empty` (reset only), `mid` (30 days of a world_1 quarter plus remembered refusals and
rotations) and `largest` (a full largest quarter). Not part of the image.
"""
import argparse
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.environ.get("WORLD_DIR", os.path.join(
    HERE, "../../../../starfield-buildathon-2026/challenges/exposure/test"))
sys.path.insert(0, os.path.abspath(WORLD_DIR))
import world_1 as world  # noqa: E402


def raw(url, method, path, body=None, token=None, key=None):
    req = urllib.request.Request(url + path, method=method,
                                 data=None if body is None else json.dumps(body).encode())
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    if key:
        req.add_header("Idempotency-Key", key)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def tokens_of(played):
    return {"feed": played.feed, "scanner": played.scanner, "ops": played.ops,
            "teams": dict(played.team_tokens)}


def save(out, name, url, tokens, requests):
    status, doc = raw(url, "GET", "/_test/export")
    assert status == 200, status
    with open(os.path.join(out, name + ".json"), "wb") as fh:
        fh.write(doc)
    with open(os.path.join(out, name + ".requests.json"), "w") as fh:
        json.dump({"tokens": tokens, "requests": requests}, fh, indent=1)
    print(f"{name}: export {len(doc) / 1e6:.1f} MB, {len(requests)} recorded requests")


def recorded(url, caller, token, path, body, key):
    status, answer = raw(url, "POST", path, body, token, key)
    return {"caller": caller, "path": path, "body": body, "key": key, "status": status,
            "answer": answer.decode("utf-8")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    # empty: a reset and nothing else
    quarter = world.make_quarter(11, deployments=20, teams=3, packages=10, advisories=20, days=5)
    service = world.Http(a.url, limit=60)
    played = world.World(quarter, service, 1)
    save(a.out, "empty", a.url, tokens_of(played), [])

    # mid: 30 days, then refusals and rotations that stay remembered
    quarter = world.make_quarter(3)
    played = world.World(quarter, service, 1)
    for _ in range(30):
        played.step()
    world.audit(played)
    day = played.accepted
    requests = []
    path, token, body, key = played.last
    requests.append({"caller": "last-world-request", "path": path, "body": body, "key": key,
                     "status": played.last_answer[0],
                     "answer": json.dumps(played.last_answer[1], separators=(",", ":"))})
    release = quarter["days"][0]["releases"][0]
    requests.append(recorded(a.url, "feed", played.feed, "/releases",
                             {**release, "day": day}, "fx-already-released"))
    requests.append(recorded(a.url, "ops", played.ops, "/plans", {"day": 0, "slots": 3},
                             "fx-stale"))
    requests.append(recorded(a.url, "ops", played.ops, "/tokens",
                             {"team_id": "ghost", "token": "fx-ghost-token", "day": day},
                             "fx-unknown-team"))
    requests.append(recorded(a.url, "ops", played.ops, "/tokens",
                             {"role": "scanner", "token": "fx-scanner-2", "day": day},
                             "fx-rotate-scanner"))
    played.scanner = "fx-scanner-2"
    requests.append(recorded(a.url, "ops", played.ops, "/plans", {"day": day, "slots": 5},
                             "fx-plan-again"))
    save(a.out, "mid", a.url, tokens_of(played), requests)

    # largest: a full largest quarter
    big = world.largest()
    quarter = world.make_quarter(7, deployments=big["deployments"], teams=big["teams"],
                                 packages=big["packages"], advisories=big["advisories"],
                                 days=big["days"])
    played = world.World(quarter, service, 1)
    played.play()
    world.audit(played)
    path, token, body, key = played.last
    save(a.out, "largest", a.url, tokens_of(played), [{
        "caller": "last-world-request", "path": path, "body": body, "key": key,
        "status": played.last_answer[0],
        "answer": json.dumps(played.last_answer[1], separators=(",", ":"))}])


if __name__ == "__main__":
    main()
