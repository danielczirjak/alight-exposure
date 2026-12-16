"""§3/§4 validation edges on every body and value, each with a valid twin next to it."""
import json

from lib import *

GOOD_VERSIONS = ["0.0.0", "1.2.3", "0.1.0", "10.20.30", "999999999.999999999.999999999", "1.0.999999999"]
BAD_VERSIONS = ["", "1", "1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03", "00.0.0", "1.2.3 ", " 1.2.3", "1.2.3\n",
                "\n1.2.3", "v1.2.3", "1.2.3-rc1", "1.2.3+b", "-1.2.3", "+1.2.3", "1.-2.3", "1..3", "1.2.x",
                "1000000000.0.0", "0.1000000000.0", "0.0.1000000000", "１.2.3", "1.2.٣", "1,2,3",
                "1.2.3\x00", "1e1.0.0", "0x1.0.0"]
BAD_VERSION_TYPES = [1, 1.2, True, ["1.2.3"], {"v": "1.2.3"}]
GOOD_NAMES = ["a", "0", "libz", "a-b-c", "9lives", "a-", "x" * 64]
BAD_NAMES = ["", "-a", "A", "Libz", "lib_z", "lib.z", "lib z", "libz\n", " libz", "x" * 65, "líbz", "lib/z", 5, None,
             True, ["libz"]]
GOOD_IDS = ["A", "a1", "CVE-2026:1.2_x", "_", "Z" * 64]
BAD_IDS = ["", "a b", "a/b", "a\n", "Z" * 65, "é", "a,b", 7, None, True, ["A1"]]
BAD_DAYS = [-1, -10, 1.5, 3.0, "3", None, True, False, [3], {"d": 3}]


def _sweep(cases, send, ok_status=None):
    wrong = []
    for label, value in cases:
        r = send(value)
        if ok_status is None:
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{label}: expected 422 validation_failed, got {r!r}")
        elif r.status != ok_status:
            wrong.append(f"{label}: expected {ok_status}, got {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R23", "R47")
def valid_versions_are_released():
    _sweep([(v, v) for v in GOOD_VERSIONS], lambda v: release("libz", v), 201)


@check("R23", "R32")
def invalid_versions_in_releases():
    _sweep([(repr(v), v) for v in BAD_VERSIONS + BAD_VERSION_TYPES + [None]], lambda v: release("libz", v))


@check("R23", "R49")
def invalid_versions_in_range_bounds():
    _sweep([(f"introduced {v!r}", [rng(v, None)]) for v in BAD_VERSIONS + BAD_VERSION_TYPES]
           + [(f"fixed {v!r}", [rng(None, v)]) for v in BAD_VERSIONS + BAD_VERSION_TYPES],
           lambda r: advisory("A1", ranges=r))
    want(get("/advisories/A1"), 404, "not_found", "nothing was stored")


@check("R23", "R32")
def invalid_versions_in_scans():
    releases("libz", "1.0.0")
    _sweep([(repr(v), v) for v in BAD_VERSIONS + BAD_VERSION_TYPES + [None]], lambda v: scan("d1", {"libz": v}))
    eq(deployment("d1")["last_scan_day"], None, "no scan was stored")


@check("R26", "R49")
def range_bounds_order():
    bad = [rng("1.2.0", "1.2.0"), rng("1.2.0", "1.1.9"), rng("1.10.0", "1.9.0"), rng("2.0.0", "1.999.999"),
           rng("0.0.0", "0.0.0"), rng("0.0.10", "0.0.9")]
    _sweep([(json.dumps(r), [r]) for r in bad], lambda r: advisory("A1", ranges=r))
    _sweep([("second range inverted", [rng("1.0.0", "2.0.0"), rng("3.0.0", "3.0.0")])], lambda r: advisory("A1", ranges=r))
    good = [rng("1.9.0", "1.10.0"), rng("0.0.9", "0.0.10"), rng(None, "0.0.0"), rng(None, None),
            rng("999999999.999999999.999999999", None), rng("1.999999999.999999999", "2.0.0")]
    for i, r in enumerate(good):
        want(advisory(f"G{i}", ranges=[r]), 201, note=json.dumps(r))


@check("R49", "R32", "R33")
def range_count_and_shape():
    ten = [rng(f"{i}.0.0", f"{i}.5.0") for i in range(10)]
    _sweep([("no ranges", []), ("11 ranges", ten + [rng("20.0.0", None)]), ("ranges null", None),
            ("ranges object", rng(None, None)), ("range null", [None]), ("range list", [["1.0.0", "2.0.0"]]),
            ("range missing fixed", [{"introduced": "1.0.0"}]), ("range missing introduced", [{"fixed": "1.0.0"}]),
            ("range empty object", [{}]), ("range extra field", [{**rng(None, "2.0.0"), "last": "1.0.0"}])],
           lambda r: post("/advisories", {**adv_body("A1"), "ranges": r}, FEED))
    want(advisory("A10", ranges=ten), 201, note="10 ranges are allowed")
    want(advisory("A11", ranges=ten[:1]), 201, note="1 range is allowed")


@check("R49", "R32")
def severity_and_likelihood_bounds():
    for f, bads in [("severity", [-1, 101, 50.5, 50.0, "50", None, True, False]),
                    ("likelihood", [-1, 1001, 1.5, 5.0, "5", None, True, False])]:
        _sweep([(f"{f}={v!r}", v) for v in bads], lambda v, f=f: post("/advisories", {**adv_body("A1"), f: v}, FEED))
    for i, (s, l) in enumerate([(0, 0), (100, 1000), (0, 1000), (100, 0)]):
        want(advisory(f"B{i}", severity=s, likelihood=l), 201)


@check("R27", "R47")
def valid_names():
    _sweep([(n, n) for n in GOOD_NAMES], lambda n: release(n, "1.0.0"), 201)


@check("R27", "R32")
def invalid_names_in_release_advisory_scan():
    releases("libz", "1.0.0")
    c = [(repr(n), n) for n in BAD_NAMES]
    _sweep(c, lambda n: release(n, "1.0.0"))
    _sweep(c, lambda n: post("/advisories", {**adv_body("A1"), "package": n}, FEED))
    _sweep(c, lambda n: post("/deployments/d1/scans", {"day": 0, "packages": [{"package": n, "version": "1.0.0"}]}, SCAN))


@check("R28", "R49")
def advisory_ids():
    _sweep([(i, i) for i in GOOD_IDS], lambda i: advisory(i), 201)
    _sweep([(repr(i), i) for i in BAD_IDS], lambda i: post("/advisories", {**adv_body("A1"), "advisory_id": i}, FEED))


@check("R28", "R43")
def team_id_in_token_body():
    _sweep([(repr(i), i) for i in BAD_IDS], lambda i: post("/tokens", {"team_id": i, "token": "n1", "day": 0}))


@check("R18", "R32")
def day_is_validated_on_every_state_changing_request():
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    bodies = [("/releases", {"package": "libz", "version": "3.0.0"}, FEED),
              ("/advisories", {k: v for k, v in adv_body("A2").items() if k != "day"}, FEED),
              ("/advisories/A1/exploited", {}, FEED),
              ("/deployments/d1/scans", {"packages": []}, SCAN),
              ("/deployments/d1/changes", {"criticality": 1}, OPS),
              ("/tokens", {"role": "feed", "token": "n1"}, OPS),
              ("/plans", {"slots": 1}, OPS)]
    wrong = []
    for path, b, tok in bodies:
        for label, body in [("missing", b)] + [(repr(v), {**b, "day": v}) for v in BAD_DAYS]:
            r = post(path, body, tok)
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{path} day {label}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))
    eq(summary()["day"], 0, "no refused request raised the day")


@check("R33")
def unnamed_fields_everywhere():
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    cases = [("/releases", {"package": "libz", "version": "3.0.0", "day": 0, "x": 1}, FEED),
             ("/advisories", {**adv_body("A2"), "x": 1}, FEED),
             ("/advisories", {**adv_body("A2"), "published_day": 0}, FEED),
             ("/advisories", {**adv_body("A2"), "exploited_day": None}, FEED),
             ("/advisories", {**adv_body("A2"), "ranges": [{**rng(None, "2.0.0"), "x": None}]}, FEED),
             ("/advisories/A1/exploited", {"day": 0, "x": 1}, FEED),
             ("/deployments/d1/scans", {"day": 0, "packages": [], "x": 1}, SCAN),
             ("/deployments/d1/scans", {"day": 0, "packages": [{"package": "libz", "version": "1.0.0", "x": 1}]}, SCAN),
             ("/deployments/d1/changes", {"day": 0, "criticality": 2, "team_id": "t2"}, OPS),
             ("/deployments/d1/changes", {"day": 0, "criticality": 2, "x": None}, OPS),
             ("/plans", {"day": 0, "slots": 1, "x": 1}, OPS)]
    wrong = []
    for path, b, tok in cases:
        r = post(path, b, tok)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{path} {b}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R32")
def malformed_and_non_object_bodies():
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    paths = [("/releases", FEED), ("/advisories", FEED), ("/advisories/A1/exploited", FEED),
             ("/deployments/d1/scans", SCAN), ("/deployments/d1/changes", OPS), ("/tokens", OPS), ("/plans", OPS)]
    wrong = []
    for path, tok in paths:
        for raw in [b"", b"{", b"not json", b"[]", b"null", b"12", b'"s"', b"{'day': 0}", b"\xc3\x28"]:
            r = request("POST", path, raw=raw, token=tok, key=newkey())
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{path} {raw!r}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R32")
def missing_fields():
    releases("libz", "1.0.0")
    cases = []
    for path, full, tok in [("/releases", {"package": "libz", "version": "3.0.0", "day": 0}, FEED),
                            ("/advisories", adv_body("A2"), FEED),
                            ("/deployments/d1/scans", {"day": 0, "packages": []}, SCAN),
                            ("/plans", {"day": 0, "slots": 1}, OPS)]:
        for f in full:
            cases.append((f"{path} without {f}", (path, {k: v for k, v in full.items() if k != f}, tok)))
    cases.append(("scan entry without version", ("/deployments/d1/scans", {"day": 0, "packages": [{"package": "libz"}]}, SCAN)))
    cases.append(("scan entry without package", ("/deployments/d1/scans", {"day": 0, "packages": [{"version": "1.0.0"}]}, SCAN)))
    _sweep(cases, lambda c: post(*c))


@check("R57")
def package_twice_in_a_scan():
    releases("libz", "1.0.0", "1.1.0")
    for second in ["1.0.0", "1.1.0", "7.7.7"]:
        r = post("/deployments/d1/scans", {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"},
                                                                  {"package": "libz", "version": second}]}, SCAN)
        want(r, 422, "validation_failed", f"libz twice ({second}); body stage, before unknown_release")
    eq(deployment("d1")["last_scan_day"], None, "nothing stored")


@check("R32")
def scan_packages_types():
    _sweep([(repr(v), v) for v in [None, {}, "libz", [None], ["libz"], 3]],
           lambda v: post("/deployments/d1/scans", {"day": 0, "packages": v}, SCAN))


@check("R73", "R32")
def slots_bounds():
    _sweep([(repr(v), v) for v in [-1, 1001, 2.5, 2.0, "2", None, True, False, [2]]],
           lambda v: post("/plans", {"day": 0, "slots": v}))
    want(plan(0, 0), 201)
    want(plan(1, 1000), 201)


@check("R61", "R32")
def change_bodies():
    bads = [{"day": 0}, {"day": 0, "criticality": 0}, {"day": 0, "criticality": 6}, {"day": 0, "criticality": None},
            {"day": 0, "criticality": True}, {"day": 0, "criticality": 2.0}, {"day": 0, "windows": []},
            {"day": 0, "windows": [7]}, {"day": 0, "windows": [1, 1]}, {"day": 0, "windows": None},
            {"day": 0, "windows": [True]}, {"day": 0, "windows": "1"},
            {"day": 0, "criticality": 4, "windows": [9]}, {"day": 0, "criticality": 9, "windows": [1]}]
    before = deployment("d1")
    _sweep([(json.dumps(b), b) for b in bads], lambda b: post("/deployments/d1/changes", b))
    eq(deployment("d1"), before, "no refused change was half applied")


@check("R79", "R32")
def idempotency_key_is_required_on_all_seven():
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    cases = [("/releases", {"package": "libz", "version": "3.0.0", "day": 0}, FEED), ("/advisories", adv_body("A2"), FEED),
             ("/advisories/A1/exploited", {"day": 0}, FEED), ("/deployments/d1/scans", {"day": 0, "packages": []}, SCAN),
             ("/deployments/d1/changes", {"day": 0, "criticality": 1}, OPS),
             ("/tokens", {"role": "feed", "token": "n1", "day": 0}, OPS), ("/plans", {"day": 0, "slots": 1}, OPS)]
    wrong = []
    for path, b, tok in cases:
        for label, key in [("missing", None), ("empty", ""), ("201 chars", "k" * 201)]:
            r = request("POST", path, b, token=tok, key=key)
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{path} key {label}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))
    eq(summary()["day"], 0, "day untouched")
    eq(deployment("d1")["last_scan_day"], None, "scan without a key was not applied")


@check("R79")
def idempotency_key_length_limits_inclusive():
    want(release("libz", "1.0.0", key="k"), 201, note="1 character")
    want(release("libz", "1.0.1", key="k" * 200), 201, note="200 characters")
    want(release("libz", "1.0.2", key="with spaces and ~!@#$%^&*()"), 201, note="printable characters")
