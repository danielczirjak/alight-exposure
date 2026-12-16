#!/usr/bin/env python3
"""R16: several slots=1000 plans for different days in flight at once, each inside 1 s.

    BASE_URL=http://127.0.0.1:8080 python3 plans_in_flight.py [--waves 5,10,25,50]

Loads the worst legal shape (300 deployments running the same 30 packages, 600 advisories on them,
180,000 open exposures), then for each wave size k sends k plans for k consecutive new days, 2 ms
apart on their own connections, so they are all in flight together and arrive in day order. A plan
overtaken by a later day answers 409 stale_time, which is correct; most must be real 201s or the
wave proves nothing. Run it alone on the machine.
"""
import argparse
import http.client
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import lib
from lib import FEED, OPS, SCAN, dep, newkey, request

ap = argparse.ArgumentParser()
ap.add_argument("--waves", default="5,10,25,50")
ap.add_argument("--deployments", type=int, default=300, help="smaller only for self-testing the script")
a = ap.parse_args()

teams = [f"t{i:02}" for i in range(20)]
deps = [dep(f"d{i:03}", teams[i % 20], 1 + i % 5) for i in range(a.deployments)]
pkgs = [f"lib{i:03}" for i in range(30)]


def send(path, body, token):
    r = request("POST", path, body, token=token, key=newkey(), timeout=120)
    if r.status not in (200, 201):
        sys.exit(f"setup failed: {r.what} -> {r!r}")


lib.want(request("POST", "/_test/reset", lib.fleet(deps, teams), timeout=30), 204)
with ThreadPoolExecutor(20) as ex:
    list(ex.map(lambda b: send("/releases", b, FEED),
                [{"package": p, "version": f"1.0.{v}", "day": 0} for p in pkgs for v in range(30)]))
    list(ex.map(lambda i: send("/advisories", {"advisory_id": f"ADV-{i:04}", "package": pkgs[i % 30],
                "ranges": [{"introduced": "1.0.0", "fixed": "1.0.29"}], "severity": i % 101, "likelihood": 100, "day": 0}, FEED),
                range(600)))
    list(ex.map(lambda d: send(f"/deployments/{d['deployment_id']}/scans",
                {"day": 0, "packages": [{"package": p, "version": "1.0.0"} for p in pkgs]}, SCAN), deps))
s = request("GET", "/summary", token=OPS).json
want_open = a.deployments * 600
if s["open_exposures"] != want_open:
    sys.exit(f"expected {want_open} open exposures, summary says {s}")
print(f"loaded {want_open} open exposures", flush=True)

u = urlsplit(lib.BASE_URL)
bad = []
day = 0
for k in [int(x) for x in a.waves.split(",")]:
    gate = threading.Barrier(k)
    out = [None] * k

    def one(i, first):
        c = http.client.HTTPConnection(u.hostname, u.port, timeout=60)
        c.connect()
        gate.wait()
        time.sleep(0.002 * i)
        t0 = time.monotonic()
        try:
            c.request("POST", "/plans", body=json.dumps({"day": first + i, "slots": 1000}),
                      headers={"Authorization": f"Bearer {OPS}", "Idempotency-Key": newkey(), "Content-Type": "application/json"})
            r = c.getresponse()
            data = r.read()
            out[i] = (time.monotonic() - t0, r.status, json.loads(data))
        except Exception as e:  # noqa: BLE001
            out[i] = (time.monotonic() - t0, 0, repr(e))
        finally:
            c.close()

    threads = [threading.Thread(target=one, args=(i, day + 1)) for i in range(k)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    day += k
    secs = sorted(x[0] for x in out)
    made = [x for x in out if x[1] == 201]
    stale = sum(1 for x in out if x[1] == 409 and x[2].get("error", {}).get("code") == "stale_time")
    other = [x for x in out if x[1] != 201 and not (x[1] == 409 and isinstance(x[2], dict) and x[2].get("error", {}).get("code") == "stale_time")]
    over = sum(x > 1 for x in secs)
    print(f"{k:3} in flight: {len(made):2} x 201, {stale:2} x stale_time   p50 {secs[k // 2]:.3f}s  max {secs[-1]:.3f}s  over 1s: {over}", flush=True)
    if over:
        bad.append(f"{k} in flight: {over} plans over 1 s, slowest {secs[-1]:.3f}s")
    if other:
        bad.append(f"{k} in flight: unexpected answers {other[:3]}")
    if len(made) * 2 < k:
        bad.append(f"{k} in flight: only {len(made)} of {k} were computed; inconclusive")

for line in bad:
    print("PROBLEM", line)
print(f"\n{'FAIL' if bad else 'PASS'} [R16] plans in flight, against {lib.BASE_URL}")
sys.exit(1 if bad else 0)
