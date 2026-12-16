#!/usr/bin/env python3
"""R16: every request inside 1 s (10 s for reset and import) at the full data volume of §2,
with 50 requests in flight.

    BASE_URL=http://127.0.0.1:8080 python3 scale.py [--days 180] [--worst]

--worst puts all 600 advisories on the same 30 packages and installs those 30 on every
deployment: 180,000 open exposures, the most the stated volume allows.

Loads 20 teams, 300 deployments x 30 packages, 100 packages, 3,000 releases and 600 advisories
(54,000 open exposures by default), times each kind of request alone and then 50 at once, plays --days
days of plans so remembered responses grow, and times export and import of the result.
Run it alone on the machine.
"""
import argparse
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import lib
from lib import FEED, OPS, SCAN, dep, request, newkey

ap = argparse.ArgumentParser()
ap.add_argument("--days", type=int, default=180)
ap.add_argument("--worst", action="store_true")
a = ap.parse_args()
SPREAD = 30 if a.worst else 100
EXPECTED_OPEN = 180000 if a.worst else 54000

times = defaultdict(list)
problems = []


def call(kind, method, path, body=None, token=OPS, ok=(200, 201), limit=1.0):
    key = newkey() if method == "POST" and not path.startswith("/_test/") else None
    t0 = time.monotonic()
    try:
        r = request(method, path, body, token=token, key=key, timeout=60)
    except Exception as e:  # noqa: BLE001
        problems.append(f"{kind}: {type(e).__name__}: {e} after {time.monotonic() - t0:.2f}s ({method} {path})")
        return None
    times[kind].append((r.seconds, limit))
    if r.status not in ok:
        problems.append(f"{kind}: {r!r} for {r.what}")
    return r


def many(jobs, width=50):
    with ThreadPoolExecutor(width) as ex:
        return list(ex.map(lambda j: call(*j[0], **j[1]), jobs))


def job(*p, **kw):
    return (p, kw)


teams = [f"t{i:02}" for i in range(20)]
deps = [dep(f"d{i:03}", teams[i % 20], 1 + i % 5) for i in range(300)]
pkgs = [f"lib{i:03}" for i in range(100)]
call("reset", "POST", "/_test/reset", lib.fleet(deps, teams), ok=(204,), limit=10)
t0 = time.monotonic()
many([job("release", "POST", "/releases", {"package": p, "version": f"1.0.{v}", "day": 0}, FEED)
      for p in pkgs for v in range(30)], width=20)


def adv(i):
    # fixed at 1.0.29: every deployment on 1.0.0..1.0.2 is exposed and one release closes it
    return {"advisory_id": f"ADV-{i:04}", "package": pkgs[i % SPREAD], "ranges": [{"introduced": "1.0.0", "fixed": "1.0.29"}],
            "severity": i % 101, "likelihood": 100, "day": 0}


def scan_job(i, patch, day, kind="scan"):
    packs = [{"package": pkgs[k if a.worst else (i + k) % 100], "version": f"1.0.{patch}"} for k in range(30)]
    return job(kind, "POST", f"/deployments/d{i:03}/scans", {"day": day, "packages": packs}, SCAN)


many([job("advisory", "POST", "/advisories", adv(i), FEED) for i in range(540)], width=20)
many([scan_job(i, 0, 0) for i in range(300)], width=20)
for i in range(540, 560):
    call("advisory, full fleet, alone", "POST", "/advisories", adv(i), FEED)
many([job("advisory, full fleet, 40 at once", "POST", "/advisories", adv(i), FEED) for i in range(560, 600)])
print(f"loaded in {time.monotonic() - t0:.0f}s", flush=True)

s = call("summary, alone", "GET", "/summary")
open_now = s.json["open_exposures"] if s and s.status == 200 else None
if open_now != EXPECTED_OPEN:
    problems.append(f"expected {EXPECTED_OPEN} open exposures after loading, summary says {s!r}")

for _ in range(10):
    call("summary, alone", "GET", "/summary")
    call("exposures page 500, alone", "GET", "/exposures?limit=500")
    call("exposures deep page, alone", "GET", "/exposures?limit=500&after=d280/ADV-0000")
    call("team exposures, alone", "GET", "/exposures?limit=500", token="tok-t19")
    call("deployment, alone", "GET", "/deployments/d150")
for d in range(1, 6):
    call("plan slots=1000, alone", "POST", "/plans", {"day": d, "slots": 1000})
for i in range(10):
    jb = scan_job(i, 29, 5, "scan closing 180, alone")
    call(*jb[0], **jb[1])
    jb = scan_job(i, 1, 5, "scan opening 180, alone")
    call(*jb[0], **jb[1])

jobs = []
for i in range(1000):
    jobs.append([scan_job(i % 300, 2, 5, "scan, 50 in flight"),
                 job("summary, 50 in flight", "GET", "/summary"),
                 job("exposures, 50 in flight", "GET", "/exposures?limit=100"),
                 job("team exposures, 50 in flight", "GET", "/exposures?limit=100", token="tok-t05"),
                 job("deployment, 50 in flight", "GET", "/deployments/d007"),
                 job("change, 50 in flight", "POST", "/deployments/d011/changes", {"day": 5, "criticality": 1 + i % 5}),
                 scan_job(i % 300, i % 3, 5, "scan, 50 in flight"),
                 job("release, 50 in flight", "POST", "/releases", {"package": "extra", "version": f"2.0.{i}", "day": 5}, FEED),
                 job("plan or already_planned, 50 in flight", "POST", "/plans", {"day": 5, "slots": 100}, ok=(201, 409)),
                 job("summary, 50 in flight", "GET", "/summary")][i % 10])
many(jobs)

t0 = time.monotonic()
by_day = []
for d in range(6, a.days + 6):
    r = call("plan slots=1000, over the quarter", "POST", "/plans", {"day": d, "slots": 1000})
    if r is not None:
        by_day.append((r.seconds, d))
    jb = scan_job(d % 300, d % 3, d, "scan, over the quarter")
    call(*jb[0], **jb[1])
print(f"{a.days} days in {time.monotonic() - t0:.0f}s; slowest plans: " + ", ".join(f"day {d} {s:.3f}s" for s, d in sorted(by_day, reverse=True)[:5]), flush=True)

before = call("summary, alone", "GET", "/summary")
ex = call("export", "GET", "/_test/export")
if ex is not None and ex.status == 200:
    print(f"export size {len(ex.raw) / 1e6:.1f} MB")
    t0 = time.monotonic()
    try:
        r = request("POST", "/_test/import", raw=ex.raw, timeout=120)
        times["import"].append((r.seconds, 10))
        if r.status != 204:
            problems.append(f"import of the full export: {r!r}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"import of the full export: {type(e).__name__}: {e} after {time.monotonic() - t0:.1f}s")
    after = call("summary, alone", "GET", "/summary")
    if before and after and before.json != after.json:
        problems.append(f"summary differs after import: {before!r} vs {after!r}")

print(f"\n{'request':42} {'n':>5} {'p50':>7} {'p99':>7} {'max':>7}  limit  over")
over_total = 0
for kind, rows in times.items():
    v = sorted(x for x, _ in rows)
    limit = rows[0][1]
    over = sum(x > limit for x in v)
    over_total += over
    print(f"{kind:42} {len(v):5} {v[len(v) // 2]:7.3f} {v[min(len(v) - 1, int(len(v) * .99))]:7.3f} {v[-1]:7.3f}  {limit:>4.0f}s {over:5}")
for p in problems[:15]:
    print("PROBLEM", p)
ok = not problems and not over_total
print(f"\n{'PASS' if ok else 'FAIL'} [R16] {over_total} requests over their limit, {len(problems)} other problems, against {lib.BASE_URL}")
sys.exit(0 if ok else 1)
