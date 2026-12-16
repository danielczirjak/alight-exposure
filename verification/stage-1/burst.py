#!/usr/bin/env python3
"""R16: 50 GET /summary in flight, 50 GET /_test/export in flight, and 25 exports with 25 accepted writes, each inside 1 s.

    BASE_URL=http://127.0.0.1:8080 python3 burst.py [--days 180]

Loads the worst legal shape (180,000 open exposures), optionally plays --days days of slots=1000
plans so the remembered responses grow to a quarter's worth, then releases 50 identical GETs from
one barrier on 50 open connections and times each to its last byte. Run it alone on the machine.
"""
import argparse
import http.client
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import lib
from lib import FEED, OPS, SCAN, dep, newkey, request

ap = argparse.ArgumentParser()
ap.add_argument("--days", type=int, default=180)
a = ap.parse_args()

teams = [f"t{i:02}" for i in range(20)]
deps = [dep(f"d{i:03}", teams[i % 20], 1 + i % 5) for i in range(300)]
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
for d in range(1, a.days + 1):
    send("/plans", {"day": d, "slots": 1000}, OPS)
print(f"loaded 180,000 open exposures and {a.days} days of plans", flush=True)

u = urlsplit(lib.BASE_URL)
bad = []


def get_once(path, headers, gate=None):
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=120)
    size, t0 = 0, time.monotonic()
    try:
        c.connect()
        if gate:
            gate.wait()
        t0 = time.monotonic()
        c.request("GET", path, headers=headers)
        r = c.getresponse()
        first = time.monotonic() - t0
        while chunk := r.read(1 << 20):
            size += len(chunk)
        return time.monotonic() - t0, first, r.status, size
    except Exception as e:  # noqa: BLE001
        return time.monotonic() - t0, None, repr(e), size
    finally:
        c.close()


for name, path, headers in [("GET /summary", "/summary", {"Authorization": f"Bearer {OPS}"}), ("GET /_test/export", "/_test/export", {})]:
    s, _, status, size = get_once(path, headers)
    print(f"{name:18} alone:        {s:6.3f}s  {status}  {size / 1e6:6.1f} MB", flush=True)
    for rnd in (1, 2):
        gate = threading.Barrier(50)
        out = []
        threads = [threading.Thread(target=lambda: out.append(get_once(path, headers, gate))) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        ok = sorted(x[0] for x in out if x[2] == 200)
        failed = [x for x in out if x[2] != 200]
        over = sum(x > 1 for x in ok)
        line = f"{name:18} 50 in flight #{rnd}: {len(ok)} x 200"
        if ok:
            line += f"  p50 {ok[len(ok) // 2]:6.3f}s  max {ok[-1]:6.3f}s  over 1s: {over}"
        if failed:
            line += f"  FAILED {len(failed)}: {failed[0][2]}"
        print(line, flush=True)
        if over or failed:
            bad.append(line)
        time.sleep(1)


def post_once(version, gate):
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=120)
    t0 = time.monotonic()
    try:
        c.connect()
        gate.wait()
        t0 = time.monotonic()
        c.request("POST", "/releases", body=('{"package":"between","version":"%s","day":%d}' % (version, a.days)).encode(),
                  headers={"Authorization": f"Bearer {FEED}", "Idempotency-Key": newkey(), "Content-Type": "application/json"})
        r = c.getresponse()
        r.read()
        return time.monotonic() - t0, None, r.status, 0
    except Exception as e:  # noqa: BLE001
        return time.monotonic() - t0, None, repr(e), 0
    finally:
        c.close()


for rnd in (1, 2, 3):
    gate = threading.Barrier(50)
    ex_out, wr_out = [], []
    threads = []
    for i in range(25):
        threads.append(threading.Thread(target=lambda: ex_out.append(get_once("/_test/export", {}, gate))))
        threads.append(threading.Thread(target=lambda i=i: wr_out.append(post_once(f"{rnd}.0.{i}", gate))))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    parts, any_bad = [], False
    for label, out, good in [("exports", ex_out, 200), ("writes", wr_out, 201)]:
        ok = sorted(x[0] for x in out if x[2] == good)
        failed = [x for x in out if x[2] != good]
        over = sum(x > 1 for x in ok)
        text = f"{label} {len(ok)} x {good}"
        if ok:
            text += f" max {ok[-1]:6.3f}s, {over} over 1s"
        if label == "exports" and ok:
            firsts = sorted(x[1] for x in out if x[2] == good)
            text += f" (slowest first byte {firsts[-1]:6.3f}s)"
        if failed:
            text += f", FAILED {len(failed)}: {failed[0][2]}"
        any_bad = any_bad or over or failed
        parts.append(text)
    line = f"25 exports + 25 writes #{rnd}: " + "; ".join(parts)
    print(line, flush=True)
    if any_bad:
        bad.append(line)
    time.sleep(1)

print(f"\n{'FAIL' if bad else 'PASS'} [R16] summary and export with 50 in flight, against {lib.BASE_URL}")
sys.exit(1 if bad else 0)
