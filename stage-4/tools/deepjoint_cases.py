"""The reviewer's deep joint-set cases (D24, D46, D3), in-process, under both planners.

    python3 tools/deepjoint_cases.py        (not part of the image)
"""
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from exposure.api import Service  # noqa: E402


def plan(policy, releases, runs, advisories, slots, deployments=1):
    """releases: [(package, version, [(required, low, high)])]; runs: {package: version}."""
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
        "deployments": [{"deployment_id": f"d{i:03}", "team_id": "t", "criticality": 1,
                         "windows": list(range(7))} for i in range(deployments)],
        "feed_token": "F", "scanner_token": "S", "ops_token": "O"}).encode())
    for name, version, needs in releases:
        post("/releases", {"ecosystem": "wren", "package": name, "version": version, "day": 0,
                           "requires": [{"package": p, "range": {"introduced": lo, "fixed": hi}}
                                        for p, lo, hi in needs]}, "F")
    for k in range(advisories):
        post("/advisories", {"advisory_id": f"A{k:02}", "ecosystem": "wren", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": "2.0.0"}],
                             "severity": 50 + k, "likelihood": 100, "day": 0}, "F")
    for i in range(deployments):
        post(f"/deployments/d{i:03}/scans", {"day": 0, "packages": [
            {"ecosystem": "wren", "package": p, "version": v} for p, v in sorted(runs.items())]},
             "S")
    begun = time.perf_counter()
    upgrades = post("/plans", {"day": 0, "slots": slots}, "O")["plan"]["upgrades"]
    return time.perf_counter() - begun, sorted({(u["package"], u["version"]) for u in upgrades}), \
        len({u["deployment_id"] for u in upgrades})


def clients(n, versions, extra=()):
    rows = [("libz", "1.0.0", []), ("libz", "2.0.0", [])]
    for c in range(n):
        rows.append((f"c{c}", "1.0.0", [("libz", None, "2.0.0")]))
        rows += [(f"c{c}", f"1.{k}.0", [("libz", "2.0.0", None)]) for k in range(1, versions + 1)]
    return rows + list(extra)


def main():
    cases = []
    runs5 = {"libz": "1.0.0", **{f"c{c}": "1.0.0" for c in range(5)}}
    cases.append(("5x30, 1,000 slots", clients(5, 30), runs5, 1, 1000, 1))
    runs8 = {"libz": "1.0.0", **{f"c{c}": "1.0.0" for c in range(8)}}
    cases.append(("8x30, 1,000 slots", clients(8, 30), runs8, 1, 1000, 1))
    cases.append(("5x30, one slot short (5)", clients(5, 30), runs5, 1, 5, 1))
    runs25 = {"libz": "1.0.0", **{f"c{c}": "1.0.0" for c in range(25)}}
    cases.append(("25x30, 1,000 slots", clients(25, 30), runs25, 1, 1000, 1))
    # 1: the oldest version of each client is a dead end (needs x 5.0.0, never released)
    memo = [("libz", "1.0.0", []), ("libz", "2.0.0", []), ("x", "1.0.0", [])]
    for c in ("c0", "c1"):
        memo += [(c, "1.0.0", [("libz", None, "2.0.0")]),
                 (c, "1.1.0", [("libz", "2.0.0", None), ("x", "5.0.0", None)]),
                 (c, "1.2.0", [("libz", "2.0.0", None)])]
    cases.append(("memo: oldest dead, 1.2.0 works", memo,
                  {"libz": "1.0.0", "c0": "1.0.0", "c1": "1.0.0", "x": "1.0.0"}, 1, 1000, 1))
    # 2: fewest upgrades: api 3.0.0 needs only libz; api 2.0.0 needs base 2.0.0 as well
    few = [("libz", "1.0.0", []), ("libz", "2.0.0", []), ("base", "1.0.0", []),
           ("base", "2.0.0", []), ("api", "1.0.0", [("libz", None, "2.0.0")]),
           ("api", "2.0.0", [("libz", "2.0.0", None), ("base", "2.0.0", None)]),
           ("api", "3.0.0", [("libz", "2.0.0", None)])]
    runs_few = {"libz": "1.0.0", "base": "1.0.0", "api": "1.0.0"}
    cases.append(("fewest, 1,000 slots", few, runs_few, 1, 1000, 1))
    cases.append(("fewest, 2 slots", few, runs_few, 1, 2, 1))
    # 3: no set: a ninth client never accepts libz 2.0.0
    none = clients(8, 30, [("c8", "1.0.0", [("libz", None, "2.0.0")])])
    cases.append(("8x30 + a ninth that never accepts: no set", none,
                  {**runs8, "c8": "1.0.0"}, 1, 1000, 1))
    # 4: size: 300 deployments, five clients, 20 advisories on libz
    cases.append(("300 deployments x 5 clients x 30, 20 advisories", clients(5, 30), runs5, 20,
                  1000, 300))
    runs6 = {"libz": "1.0.0", **{f"c{c}": "1.0.0" for c in range(6)}}
    cases.append(("300 deployments x 6 clients x 30, 20 advisories", clients(6, 30), runs6, 20,
                  1000, 300))
    for label, releases, runs, advisories, slots, deployments in cases:
        for policy in ("shared", "starting"):
            spent, moved, deps = plan(policy, releases, runs, advisories, slots, deployments)
            shown = moved if len(moved) <= 4 else f"{len(moved)} (package, version) pairs"
            print(f"{label} [{policy}]: {spent:.3f}s, {deps} deployment(s) moved, {shown}")




def no_set_distinct(n, versions=30):
    """The reviewer's deepjoint4 shape: libz + n clients x `versions` releases, each also
    requiring y below its own bound, plus a client z (scanned last) that never accepts libz
    2.0.0: no closing set exists, and the answer must come fast."""
    rows = [("libz", "1.0.0", []), ("libz", "2.0.0", []), ("y", "1.0.0", [])]
    for c in range(n):
        rows.append((f"c{c}", "1.0.0", [("libz", None, "2.0.0")]))
        rows += [(f"c{c}", f"1.{k}.0", [("libz", "2.0.0", None), ("y", None, f"{10 + k}.0.0")])
                 for k in range(1, versions + 1)]
    rows.append(("z", "1.0.0", [("libz", None, "2.0.0")]))
    rows += [("z", f"1.{k}.0", [("libz", None, "2.0.0")]) for k in range(1, versions + 1)]
    runs = {"libz": "1.0.0", "y": "1.0.0", "z": "1.0.0", **{f"c{c}": "1.0.0" for c in range(n)}}
    return rows, runs


if __name__ == "__main__" and "--no-set" in sys.argv:
    for n in (3, 4, 5, 8):
        rows, runs = no_set_distinct(n)
        for policy in ("shared", "starting"):
            spent, moved, deps = plan(policy, rows, runs, 1, 1000)
            print(f"no set, {n} distinct clients x 30 [{policy}]: {spent:.3f}s, {moved}")


if __name__ == "__main__" and "--no-set" not in sys.argv:
    main()
