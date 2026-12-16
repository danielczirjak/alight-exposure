#!/usr/bin/env python3
"""R99: the worst plan search inside the stated data volume, every request under 1 s.

    BASE_URL=http://127.0.0.1:8080 python3 plan_search.py

30 packages that all 300 deployments run, 3,000 releases on them (100 each), 600 advisories of 10 ranges each
that together contain every release (with boundaries that differ from advisory to advisory), deployments on
different versions. So 180,000 exposures are open, no release closes any of them, and a plan must find that
out: it is empty. Run it alone on the machine.
"""
import argparse
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import lib
from lib import FEED, OPS, SCAN, dep, newkey, request, rng

ap = argparse.ArgumentParser()
ap.add_argument("--deployments", type=int, default=300, help="smaller only for self-testing the script")
ap.add_argument("--advisories", type=int, default=600, help="smaller only for self-testing the script")
a = ap.parse_args()

times = defaultdict(list)
problems = []


def call(kind, method, path, body=None, token=OPS, ok=(200, 201), limit=1.0):
    key = newkey() if method == "POST" and not path.startswith("/_test/") else None
    t0 = time.monotonic()
    try:
        r = request(method, path, body, token=token, key=key, timeout=120)
    except Exception as e:  # noqa: BLE001
        problems.append(f"{kind}: {type(e).__name__}: {e} after {time.monotonic() - t0:.2f}s")
        return None
    times[kind].append((r.seconds, limit))
    if r.status not in ok:
        problems.append(f"{kind}: {r!r} for {r.what}")
    return r


teams = [f"t{i:02}" for i in range(20)]
deps = [dep(f"d{i:03}", teams[i % 20], 1 + i % 5) for i in range(a.deployments)]
pkgs = [f"lib{i:03}" for i in range(30)]
call("reset", "POST", "/_test/reset", lib.fleet(deps, teams), ok=(204,), limit=10)


def advisory(i):
    cuts = sorted({k * 10 + (i + k) % 9 + 1 for k in range(9)})          # nine cuts inside 0..99: ten ranges
    edges = [None, *[f"1.0.{c}" for c in cuts], None]
    ranges = [rng(lo, hi) for lo, hi in zip(edges, edges[1:])]
    if i % 2:
        ranges.reverse()
    return {"advisory_id": f"ADV-{i:04}", "package": pkgs[i % 30], "ranges": ranges, "severity": i % 101, "likelihood": 100, "day": 0}


with ThreadPoolExecutor(10) as ex:
    list(ex.map(lambda b: call("release", "POST", "/releases", b, FEED),
                [{"package": p, "version": f"1.0.{v}", "day": 0} for p in pkgs for v in range(100)]))
    early = a.advisories - a.advisories // 30
    list(ex.map(lambda i: call("advisory", "POST", "/advisories", advisory(i), FEED), range(early)))
    list(ex.map(lambda i: call("scan", "POST", f"/deployments/{deps[i]['deployment_id']}/scans",
                {"day": 0, "packages": [{"package": p, "version": f"1.0.{(i + n) % 100}"} for n, p in enumerate(pkgs)]}, SCAN), range(len(deps))))
for i in range(early, a.advisories):
    call("advisory on the full fleet", "POST", "/advisories", advisory(i), FEED)

s = call("summary", "GET", "/summary")
if s is not None and s.status == 200 and s.json["open_exposures"] != a.deployments * a.advisories:
    problems.append(f"expected {a.deployments * a.advisories} open exposures, summary says {s!r}")


def plan(kind, day):
    r = call(kind, "POST", "/plans", {"day": day, "slots": 1000}, ok=(201, 409))
    if r is not None and r.status == 201 and r.json["plan"]["upgrades"]:
        problems.append(f"day {day}: no release closes anything, yet the plan holds {r.json['plan']['upgrades'][:2]}")


plan("first plan", 1)
for d in range(2, 15):
    plan("plan", d)
for d in range(15, 25):                               # a write before each plan: nothing can be served from a cache
    v = f"1.0.{(d * 7) % 100}"
    call("scan between plans", "POST", "/deployments/d000/scans", {"day": d, "packages": [{"package": p, "version": v} for p in pkgs]}, SCAN)
    plan("plan after a scan", d)
with ThreadPoolExecutor(10) as ex:
    list(ex.map(lambda d: plan("plan, 10 in flight", d), range(25, 35)))
for _ in range(5):
    call("summary", "GET", "/summary")
    call("exposures page 500", "GET", "/exposures?limit=500")
ex_ = call("export", "GET", "/_test/export")
if ex_ is not None and ex_.status == 200:
    t0 = time.monotonic()
    try:
        r = request("POST", "/_test/import", raw=ex_.raw, timeout=120)
        times["import"].append((r.seconds, 10))
        if r.status != 204:
            problems.append(f"import: {r!r}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"import: {type(e).__name__}: {e} after {time.monotonic() - t0:.1f}s")

print(f"{'request':28} {'n':>5} {'p50':>7} {'max':>7}  limit  over")
over_total = 0
for kind, rows in times.items():
    v = sorted(x for x, _ in rows)
    limit = rows[0][1]
    over = sum(x > limit for x in v)
    over_total += over
    print(f"{kind:28} {len(v):5} {v[len(v) // 2]:7.3f} {v[-1]:7.3f}  {limit:>4.0f}s {over:5}")
for p in problems[:15]:
    print("PROBLEM", p)
ok = not problems and not over_total
print(f"\n{'PASS' if ok else 'FAIL'} [R99] {over_total} requests over their limit, {len(problems)} other problems, against {lib.BASE_URL}")
sys.exit(0 if ok else 1)
