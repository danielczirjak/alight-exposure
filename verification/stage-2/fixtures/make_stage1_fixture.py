#!/usr/bin/env python3
"""Record a stage-1 export with every request that built it and the exact answer each got.

    python3 -B fixtures/make_stage1_fixture.py ../../stage-1 fixtures/stage1.json

Starts stage-1's own service (frozen at 46d5a61) as a local process, drives it over HTTP, exports it, stops it.
"""
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent))
import lib  # noqa: E402

stage1 = pathlib.Path(sys.argv[1]).resolve()
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
lib.BASE_URL = f"http://127.0.0.1:{port}"
with tempfile.TemporaryDirectory(prefix="verifier-fixture-") as tmp:
    proc = subprocess.Popen([sys.executable, "-B", "-m", "exposure"], cwd=stage1, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env={**os.environ, "PORT": str(port), "EXPOSURE_DATA": f"{tmp}/state.db"})
    try:
        for _ in range(60):
            try:
                if lib.request("GET", "/health").status == 200:
                    break
            except OSError:
                time.sleep(0.2)
        deps = [lib.dep("d1", "t1", 3), lib.dep("d2", "t1", 2, [0, 3]), lib.dep("d3", "t2", 5)]
        lib.reset(lib.fleet(deps))
        sent = []
        tok = {"feed": lib.FEED, "scanner": lib.SCAN, "ops": lib.OPS}

        def do(label, who, path, body, status):
            r = lib.request("POST", path, body, token=tok[who], key=f"s1-{label}")
            assert r.status == status, (label, r)
            sent.append({"label": label, "caller": who, "path": path, "body": body, "key": f"s1-{label}", "status": status, "response": r.json})

        do("rel-libz-100", "feed", "/releases", {"package": "libz", "version": "1.0.0", "day": 1}, 201)
        do("rel-libz-120", "feed", "/releases", {"package": "libz", "version": "1.2.0", "day": 1}, 201)
        do("rel-libz-130", "feed", "/releases", {"package": "libz", "version": "1.3.0", "day": 1}, 201)
        do("rel-liby-100", "feed", "/releases", {"package": "liby", "version": "1.0.0", "day": 1}, 201)
        do("rel-liby-200", "feed", "/releases", {"package": "liby", "version": "2.0.0", "day": 1}, 201)
        do("rel-again", "feed", "/releases", {"package": "libz", "version": "1.0.0", "day": 1}, 409)
        do("adv-A1", "feed", "/advisories", {"advisory_id": "A1", "package": "libz", "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}], "severity": 75, "likelihood": 120, "day": 2}, 201)
        do("adv-A2", "feed", "/advisories", {"advisory_id": "A2", "package": "liby", "ranges": [{"introduced": None, "fixed": "2.0.0"}], "severity": 95, "likelihood": 40, "day": 2}, 201)
        do("scan-d1", "scanner", "/deployments/d1/scans", {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"}, {"package": "liby", "version": "1.0.0"}]}, 200)
        do("scan-d3", "scanner", "/deployments/d3/scans", {"day": 4, "packages": [{"package": "liby", "version": "2.0.0"}]}, 200)
        do("scan-unknown", "scanner", "/deployments/d2/scans", {"day": 4, "packages": [{"package": "libz", "version": "9.9.9"}]}, 409)
        do("flag-A1", "feed", "/advisories/A1/exploited", {"day": 6}, 200)
        do("flag-again", "feed", "/advisories/A1/exploited", {"day": 6}, 409)
        do("change-d2", "ops", "/deployments/d2/changes", {"day": 7, "criticality": 4}, 200)
        do("ghost-team", "ops", "/tokens", {"team_id": "ghost", "token": "nobody-gets-this", "day": 7}, 404)
        do("taken", "ops", "/tokens", {"role": "scanner", "token": "tok-ops", "day": 7}, 409)
        do("rotate-feed", "ops", "/tokens", {"role": "feed", "token": "feed-two", "day": 8}, 200)
        tok["feed"] = "feed-two"
        do("rotate-t1", "ops", "/tokens", {"team_id": "t1", "token": "team-one-two", "day": 8}, 200)
        do("plan-9", "ops", "/plans", {"day": 9, "slots": 5}, 201)
        do("plan-again", "ops", "/plans", {"day": 9, "slots": 5}, 409)
        do("stale", "ops", "/plans", {"day": 3, "slots": 5}, 409)
        reads = {}
        for path in ["/summary", "/exposures?limit=500", "/deployments/d1", "/deployments/d2", "/deployments/d3", "/advisories/A1", "/advisories/A2"]:
            r = lib.get(path)
            assert r.status == 200, (path, r)
            reads[path] = r.json
        r = lib.request("GET", "/_test/export")
        assert r.status == 200
        out = {"made_by": "stage-1 as signed off at 46d5a61", "tokens": {**tok, "t1": "team-one-two", "t2": lib.T2},
               "retired_tokens": [lib.FEED, lib.T1], "highest_day": 9, "requests": sent, "reads": reads, "export": r.json}
    finally:
        proc.kill()
        proc.wait()
pathlib.Path(sys.argv[2]).write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print(f"{len(sent)} requests recorded, export keys {sorted(out['export'])}")
