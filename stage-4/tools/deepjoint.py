"""Deep joint sets (D24, D46), in-process: a deployment runs wren libz 1.0.0 and N clients at
1.0.0 that require libz below 2.0.0; each client has M newer releases that all require libz
from 2.0.0 (with --distinct, each with its own upper bound, so no two are alike); an advisory
covers libz below 2.0.0. With 1,000 slots the plan must move libz and all N clients. Times a
plan for one such deployment and for two, under both planners.

    python3 tools/deepjoint.py 5 30 [--distinct]        (not part of the image)
"""
import argparse
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from exposure.api import Service  # noqa: E402


def run(clients, releases, deployments, policy, distinct):
    svc = Service(os.path.join(tempfile.mkdtemp(), "state.db"))
    svc.policy = policy
    count = [0]

    def post(path, body, token):
        count[0] += 1
        status, data = svc.handle("POST", path, "", {"authorization": "Bearer " + token,
                                                      "idempotency-key": f"k{count[0]}"},
                                  json.dumps(body).encode())
        assert status in (200, 201), (path, status, data[:300])
        return json.loads(data)

    svc.handle("POST", "/_test/reset", "", {}, json.dumps({
        "teams": [{"team_id": "t", "token": "T"}],
        "deployments": [{"deployment_id": f"d{i}", "team_id": "t", "criticality": 1,
                         "windows": list(range(7))} for i in range(deployments)],
        "feed_token": "F", "scanner_token": "S", "ops_token": "O"}).encode())

    def release(name, version, low, high):
        post("/releases", {"ecosystem": "wren", "package": name, "version": version, "day": 0,
                           "requires": [] if name == "libz" else
                           [{"package": "libz", "range": {"introduced": low, "fixed": high}}]},
             "F")

    for version in ("1.0.0", "2.0.0"):
        release("libz", version, None, None)
    names = [f"client{c}" for c in range(clients)]
    for name in names:
        release(name, "1.0.0", None, "2.0.0")
        for n in range(1, releases + 1):
            release(name, f"1.{n}.0", "2.0.0", f"{3 + n}.0.0" if distinct else None)
    post("/advisories", {"advisory_id": "A", "ecosystem": "wren", "package": "libz",
                         "ranges": [{"introduced": None, "fixed": "2.0.0"}], "severity": 90,
                         "likelihood": 100, "day": 0}, "F")
    for i in range(deployments):
        post(f"/deployments/d{i}/scans", {"day": 0, "packages": [
            {"ecosystem": "wren", "package": p, "version": "1.0.0"} for p in ["libz"] + names]},
             "S")
    begun = time.perf_counter()
    plan = post("/plans", {"day": 0, "slots": 1000}, "O")["plan"]["upgrades"]
    spent = time.perf_counter() - begun
    moved = sorted({(u["deployment_id"], u["package"]) for u in plan})
    want = sorted((f"d{i}", p) for i in range(deployments) for p in ["libz"] + names)
    return spent, moved == want, len(plan)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clients", type=int)
    ap.add_argument("releases", type=int)
    ap.add_argument("--distinct", action="store_true")
    a = ap.parse_args()
    for policy in ("shared", "starting"):
        for deployments in (1, 2):
            spent, ok, count = run(a.clients, a.releases, deployments, policy, a.distinct)
            print(f"{policy}: {deployments} deployment(s): {count} upgrades, "
                  f"{'closes' if ok else 'MISSING'}, plan {spent:.3f}s")


if __name__ == "__main__":
    main()
