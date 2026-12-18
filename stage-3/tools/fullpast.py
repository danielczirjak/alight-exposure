"""Past-read timing at full volume (D3), in-process: 300 deployments x 30 packages (wren and
heron, none crane), 600 advisories each holding every release of its package, so 180,000
exposures open; rescans on six days, criticality changes, an exploit flag, days up to 180.
Then, after one write on the last day, 50 reads in flight at once of each kind:
/summary?as_of for 50 different days, /exposures?as_of=d&ecosystem=crane (lists nothing),
/exposures?as_of=d and /deployments/{id}?as_of=d. Prints the slowest of each.

    python3 tools/fullpast.py           (not part of the image)
"""
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from exposure.api import Service  # noqa: E402


def main():
    svc = Service(os.path.join(tempfile.mkdtemp(), "state.db"))
    count = [0]

    def post(path, body, token):
        count[0] += 1
        status, data = svc.handle("POST", path, "", {"authorization": "Bearer " + token,
                                                      "idempotency-key": f"k{count[0]}"},
                                  json.dumps(body).encode())
        assert status in (200, 201), (path, status, data[:200])

    svc.handle("POST", "/_test/reset", "", {}, json.dumps({
        "teams": [{"team_id": f"t{i:02}", "token": f"tok-t{i:02}"} for i in range(20)],
        "deployments": [{"deployment_id": f"d{i:03}", "team_id": f"t{i % 20:02}",
                         "criticality": 1 + i % 5, "windows": [0, 3]} for i in range(300)],
        "feed_token": "F", "scanner_token": "S", "ops_token": "O"}).encode())
    packages = [("wren" if i % 2 else "heron", f"lib{i:02}") for i in range(30)]
    for eco, name in packages:
        for n in range(6):
            post("/releases", {"ecosystem": eco, "package": name, "day": 0,
                               "version": f"1.{n}.0" if eco == "wren" else f"1.{n}"}, "F")
        for k in range(20):
            post("/advisories", {"advisory_id": f"{name}-A{k:02}", "ecosystem": eco,
                                 "package": name, "ranges": [{"introduced": None, "fixed": None}],
                                 "severity": 5 * (k % 20) + 4, "likelihood": 10, "day": 0}, "F")
    started = time.perf_counter()
    for scan_day, n in zip((0, 30, 60, 90, 120, 150), range(6)):
        for i in range(300):
            post(f"/deployments/d{i:03}/scans", {"day": scan_day, "packages": [
                {"ecosystem": eco, "package": name,
                 "version": f"1.{n}.0" if eco == "wren" else f"1.{n}"}
                for eco, name in packages]}, "S")
        for i in range(0, 300, 7):
            post(f"/deployments/d{i:03}/changes", {"day": scan_day + 1,
                                                    "criticality": 1 + (i + n) % 5}, "O")
    post("/advisories/lib00-A00/exploited", {"day": 170}, "F")
    post("/deployments/d000/changes", {"day": 180, "criticality": 3}, "O")
    print(f"built in {time.perf_counter() - started:.0f}s; open:",
          json.loads(svc.handle("GET", "/summary", "", {"authorization": "Bearer O"}, b"")[1])
          ["open_exposures"])

    def burst(label, queries, path_of):
        post("/deployments/d001/changes", {"day": 180, "criticality": 2}, "O")   # one write
        times = []
        gate = threading.Barrier(len(queries))

        def one(query):
            gate.wait()
            begun = time.perf_counter()
            status, _data = svc.handle("GET", path_of(query), query,
                                       {"authorization": "Bearer O"}, b"")
            times.append(time.perf_counter() - begun)
            assert status == 200, status

        threads = [threading.Thread(target=one, args=(q,)) for q in queries]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        print(f"{label}: 50 in flight, slowest {max(times):.3f}s")

    days = [3 * i for i in range(50)]
    burst("summary?as_of (50 days)", [f"as_of={d}" for d in days], lambda q: "/summary")
    burst("summary?as_of (again)", [f"as_of={d + 1}" for d in days], lambda q: "/summary")
    burst("exposures?as_of&ecosystem=crane", [f"as_of={d}&ecosystem=crane" for d in days],
          lambda q: "/exposures")
    burst("exposures?as_of (limit 500)", [f"as_of={d}&limit=500" for d in days],
          lambda q: "/exposures")
    burst("deployments/{id}?as_of", [f"as_of={d}" for d in days],
          lambda q: f"/deployments/d{int(q.split('=')[1]) % 300:03}")


if __name__ == "__main__":
    main()
