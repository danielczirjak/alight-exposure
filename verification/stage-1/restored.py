"""R92: new work on restored state. Shared by the BASE_URL suite and by kill_checks.py."""
import json

from lib import *
from model import Model


def exporter():
    """Build a world on the running service. Returns (export bytes, the exporter's own plan for day 10, a model of it)."""
    deps = [dep(f"d{i}", "t1" if i % 2 else "t2", 1 + i % 5) for i in range(8)]
    m = Model()
    m.load_reset(fleet(deps))
    reset(fleet(deps))

    def both(path, body, token, status):
        key = newkey()
        r = request("POST", path, body, token=token, key=key)
        expect(r.status == status, f"setup {path}: {r!r}")
        m.handle("POST", path, token, key, json.dumps(body).encode(), lambda d, s: [])

    for p in ["libz", "liby", "libx"]:
        for v in ["1.0.0", "1.2.0", "2.0.0"]:
            both("/releases", {"package": p, "version": v, "day": 1}, FEED, 201)
    both("/advisories", adv_body("A1", "libz", severity=75, day=2), FEED, 201)
    both("/advisories", adv_body("A2", "liby", [rng(None, "2.0.0")], severity=95, day=2), FEED, 201)
    for i in range(7):                      # d7 has never been scanned
        both(f"/deployments/d{i}/scans", {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"},
             {"package": "liby", "version": "1.0.0"}, {"package": "libx", "version": "1.0.0"}]}, SCAN, 200)
    both("/deployments/d1/changes", {"day": 5, "criticality": 5}, OPS, 200)
    both("/advisories/A1/exploited", {"day": 6}, FEED, 200)
    raw = want(request("GET", "/_test/export"), 200).raw
    theirs = want(plan(10, 3), 201).json
    return raw, theirs, m


def use(raw, theirs, m, when):
    """The service now holds the import of `raw`. Do new work on it and hold it to the exporter's behaviour."""
    got = want(plan(10, 3), 201, note=f"{when}: a plan for a new day").json
    problems = m.plan_problems(10, 3, got["plan"]["upgrades"])
    expect(not problems, f"{when}: the plan on restored state breaks: {problems[:4]}")
    eq(got, theirs, f"{when}: the plan for day 10, against the exporter's own plan for day 10")

    def of(aid):
        return [(e["deployment_id"], e["opened_day"], e["fix_by"], e["version"]) for e in all_exposures() if e["advisory_id"] == aid]

    want(advisory("A3", "libx", severity=40, day=11), 201)
    eq(of("A3"), [(f"d{i}", 11, 101, "1.0.0") for i in range(7)], f"{when}: a publication opens on every restored scan")
    want(scan("d7", {"libz": "1.0.0"}, day=12), 200)
    eq([x for x in of("A1") if x[0] == "d7"], [("d7", 12, 42, "1.0.0")], f"{when}: a scan opens an exposure on a restored advisory")
    eq([x[:3] for x in of("A1") if x[0] != "d7"], [(f"d{i}", 4, 34) for i in range(7)], f"{when}: restored exposures keep opened_day and fix_by")
    want(scan("d7", {"libz": "1.2.0"}, day=13), 200)
    eq([x for x in of("A1") if x[0] == "d7"], [], f"{when}: a scan closes an exposure on a restored advisory")
    want(scan("d2", {"liby": "2.0.0"}, day=14), 200)
    eq([x for x in of("A2") if x[0] == "d2"], [], f"{when}: a scan closes a restored exposure")
