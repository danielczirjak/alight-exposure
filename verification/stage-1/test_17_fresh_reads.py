"""A summary or an export answered just before a write must not be answered again after it."""
import json

from lib import *


@check("R66", "R78", "R21")
def summary_is_recounted_when_any_kind_of_write_raises_the_day():
    """§9 "overdue is true when the highest accepted day is greater than fix_by." """
    writes = [("release", lambda d: release("tick", "0.0.1", day=d)),
              ("advisory for a package nobody runs", lambda d: advisory("Z9", "nobody", day=d)),
              ("exploited flag on another advisory", lambda d: exploited("Z0", day=d)),
              ("scan of another deployment", lambda d: scan("d3", {}, day=d)),
              ("change of another deployment", lambda d: change("d3", day=d, windows=[2])),
              ("token rotation", lambda d: rotate("n1", day=d, team_id="t2")),
              ("plan", lambda d: plan(d, 0))]
    for label, write in writes:
        reset()
        releases("libz", "1.0.0")
        want(advisory("A1", severity=95), 201)
        want(advisory("Z0", "nobody"), 201)
        want(scan("d1", {"libz": "1.0.0"}), 200)                 # opened day 0, fix_by 7
        for _ in range(2):
            eq(summary(), {"day": 0, "open_exposures": 1, "overdue": 0, "exploited_open": 0, "risk": 285}, f"before the {label}")
        r = write(8)
        expect(r.status in (200, 201), f"{label}: {r!r}")
        eq(summary(), {"day": 8, "open_exposures": 1, "overdue": 1, "exploited_open": 0, "risk": 1425}, f"after a {label} on day 8, one past fix_by")


@check("R86", "R87", "R95", "R81")
def an_export_holds_the_write_that_was_answered_just_before_it():
    """§13 "... and the completed responses of §12. A successful import returns 204. After an import, the service behaves as the exporting one would have." """
    releases("libz", "1.0.0", day=5)
    writes = [("a release", "/releases", {"package": "libz", "version": "2.0.0", "day": 5}, FEED, 201),
              ("a refused re-release", "/releases", {"package": "libz", "version": "1.0.0", "day": 5}, FEED, 409),
              ("a stale_time refusal", "/plans", {"day": 1, "slots": 1}, OPS, 409),
              ("an unknown_release refusal", "/deployments/d1/scans", {"day": 5, "packages": [{"package": "libz", "version": "9.9.9"}]}, SCAN, 409),
              ("an unknown-team 404", "/tokens", {"team_id": "ghost", "token": "n9", "day": 5}, OPS, 404),
              ("a scan", "/deployments/d1/scans", {"day": 5, "packages": [{"package": "libz", "version": "1.0.0"}]}, SCAN, 200),
              ("a change", "/deployments/d1/changes", {"day": 5, "criticality": 1}, OPS, 200),
              ("a plan", "/plans", {"day": 6, "slots": 2}, OPS, 201)]
    for i, (label, path, body, token, status) in enumerate(writes):
        for _ in range(2):
            want(request("GET", "/_test/export"), 200)
        first = request("POST", path, body, token=token, key=f"fresh-{i}")
        expect(first.status == status, f"{label}: {first!r}")
        raw = want(request("GET", "/_test/export"), 200).raw
        reset()
        want(request("POST", "/_test/import", raw=raw), 204, note=f"export taken right after {label}")
        again = request("POST", path, body, token=token, key=f"fresh-{i}")
        eq((again.status, again.json), (first.status, first.json), f"{label}: its remembered response, after importing the export taken right after it")
