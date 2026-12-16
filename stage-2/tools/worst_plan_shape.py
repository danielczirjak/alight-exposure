"""Plan timing where no newer release is outside every advisory (reviewer's T38 shape).

    python3 tools/worst_plan_shape.py [--days 20]

In-process: 300 deployments x 30 heron packages, 40 releases each (1.0 .. 1.39); per package
19 advisories A1..A19 (introduced 1.0, fixed 1.k: each closed by a different release) and one
more advisory holding every release from 1.19 on (introduced 1.19, fixed null), so no newer
release is clean. Every deployment runs 1.0: 171,000 open exposures. Times a plan on each of
--days days with the default planner and with the starting policy, in wall-clock and CPU
seconds (CPU time is steadier on a shared machine). With --mix (the reviewer's variant) each
deployment runs one of 1.0.0 .. 1.0.4 and is frozen from day 2 until one of 60 days, so no two
of the 9,000 groups are alike. Not part of the image.
"""
import argparse
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.set_int_max_str_digits(0)
from exposure.api import Service  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=20)
    ap.add_argument("--mix", action="store_true",
                    help="five running versions and freezes ending on different days, so no "
                         "two groups are alike (reviewer's variant)")
    a = ap.parse_args()
    svc = Service(os.path.join(tempfile.mkdtemp(), "state.db"))
    count = [0]

    def post(path, body, token):
        count[0] += 1
        status, data = svc.handle("POST", path, "", {"authorization": "Bearer " + token,
                                                      "idempotency-key": f"k{count[0]}"},
                                  json.dumps(body).encode())
        assert status in (200, 201), (status, data[:200])
        return data

    teams = [f"t{i:02}" for i in range(20)]
    svc.handle("POST", "/_test/reset", "", {}, json.dumps({
        "teams": [{"team_id": t, "token": "tok-" + t} for t in teams],
        "deployments": [{"deployment_id": f"d{i:03}", "team_id": teams[i % 20],
                         "criticality": 1 + i % 5, "windows": list(range(7))} for i in range(300)],
        "feed_token": "F", "scanner_token": "S", "ops_token": "O"}).encode())
    packages = [f"lib{i:03}" for i in range(30)]
    for p in packages:
        for n in range(40):
            post("/releases", {"ecosystem": "heron", "package": p, "version": f"1.{n}", "day": 0}, "F")
        if a.mix:
            for n in range(1, 5):
                post("/releases", {"ecosystem": "heron", "package": p, "version": f"1.0.{n}",
                                   "day": 0}, "F")
        for k in range(1, 20):
            post("/advisories", {"advisory_id": f"{p}-A{k}", "ecosystem": "heron", "package": p,
                                 "ranges": [{"introduced": "1.0", "fixed": f"1.{k}"}],
                                 "severity": 5 * k, "likelihood": 10, "day": 0}, "F")
        post("/advisories", {"advisory_id": f"{p}-B", "ecosystem": "heron", "package": p,
                             "ranges": [{"introduced": "1.19", "fixed": None}],
                             "severity": 50, "likelihood": 10, "day": 0}, "F")
    for i in range(300):
        running = f"1.0.{i % 5}" if a.mix else "1.0"
        post(f"/deployments/d{i:03}/scans", {"day": 0, "packages": [
            {"ecosystem": "heron", "package": p, "version": running} for p in packages]}, "S")
        if a.mix:   # frozen from day 2 until a day that differs between deployments
            post("/freezes", {"deployment_id": f"d{i:03}", "from": 2,
                              "until": 2 + ((i // 5) % 60), "day": 0}, "O")
    print("open exposures:", json.loads(svc.handle("GET", "/summary", "", {"authorization": "Bearer O"}, b"")[1])["open_exposures"])
    for policy in ("shared", "starting"):
        svc.policy = policy
        times, cpu, ups = [], [], 0
        for day in range(1, a.days + 1):
            started, started_cpu = time.perf_counter(), time.process_time()
            data = post("/plans", {"day": day + (0 if policy == "shared" else 1000), "slots": 30}, "O")
            times.append(time.perf_counter() - started)
            cpu.append(time.process_time() - started_cpu)
            ups = len(json.loads(data)["plan"]["upgrades"])
        rest = times[1:] or [0.0]
        print(f"{policy}: {ups} upgrades/plan; wall first {times[0]:.3f}s, max of the rest "
              f"{max(rest):.3f}s, p50 {sorted(times)[len(times) // 2]:.3f}s; cpu first "
              f"{cpu[0]:.3f}s, max {max(cpu):.3f}s")


if __name__ == "__main__":
    main()
