"""Ledger rev 2: auditor traps, the GET /exposures 422-before-404 ruling, and restated lines."""
import json

from lib import *


def keys(r):
    return [(e["deployment_id"], e["advisory_id"]) for e in r.json["exposures"]]


@check("R23", "R32")
def trailing_newline_and_non_ascii_digits_are_not_versions():
    releases("libz", "1.0.0")
    wrong = []
    for v in ["1.2.0\n", "١.2.0", "1.٢.0", "1.2.٠", "1.2.0\r", "1.2.0\r\n", "１.２.０", "১.2.0"]:
        for where, r in [("release", release("libz", v)),
                         ("introduced", advisory("A1", ranges=[rng(v, None)])),
                         ("fixed", advisory("A1", ranges=[rng(None, v)])),
                         ("scan", scan("d1", {"libz": v}))]:
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{v!r} as {where}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R27", "R28", "R70", "R71")
def trailing_newline_and_non_ascii_digits_elsewhere():
    wrong = []
    cases = [("package", release("libz\n", "1.0.0")), ("advisory_id", advisory("A1\n")),
             ("team_id", rotate("n1", team_id="t1\n")),
             ("after %0A on advisory", get("/exposures?after=d1/A1%0A")),
             ("after %0A on deployment", get("/exposures?after=d1%0A/A1")),
             ("limit 10%0A", get("/exposures?limit=10%0A")),
             ("limit Arabic-Indic 1", get("/exposures?limit=%D9%A1")),
             ("limit fullwidth 5", get("/exposures?limit=%EF%BC%95"))]
    for label, r in cases:
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{label}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R28", "R34", "R55", "R54")
def dot_and_dotdot_are_advisory_ids():
    for aid in [".", "..", "..."]:
        want(advisory(aid, day=2), 201, note=f"advisory id {aid!r}")
        eq(want(get(f"/advisories/{aid}"), 200).json["advisory"]["advisory_id"], aid, f"GET /advisories/{aid}")
        eq(want(exploited(aid, day=3), 200).json["advisory"]["advisory_id"], aid, f"POST /advisories/{aid}/exploited")
        reset()


@check("R28", "R34", "R56", "R60", "R61", "R69", "R71")
def dot_and_dotdot_are_deployment_and_team_ids():
    reset(fleet([dep(".", ".."), dep("..", "..")], teams=["..", "t1"]))
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    for did in [".", ".."]:
        eq(want(scan(did, {"libz": "1.0.0"}), 200).json["deployment"]["deployment_id"], did, f"scan {did!r}")
        eq(want(change(did, criticality=4), 200).json["deployment"]["deployment_id"], did, f"change {did!r}")
        eq(want(get(f"/deployments/{did}"), 200).json["deployment"]["team_id"], "..", f"GET {did!r}")
        eq(keys(want(get(f"/exposures?deployment_id={did}"), 200)), [(did, "A1")], f"filter {did!r}")
    eq(keys(want(get("/exposures?after=./A1"), 200)), [("..", "A1")], "after=./A1")
    eq(want(rotate("n1", team_id=".."), 200).json, {"token": {"team_id": "..", "day": 0}}, "team '..'")


@check("R59", "R67")
def close_and_reopen_by_two_scans_on_one_day_is_a_new_exposure():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1", day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    want(scan("d1", {"libz": "1.2.0"}, day=9), 200)
    want(scan("d1", {"libz": "1.0.0"}, day=9), 200)
    e = all_exposures()
    eq([(x["opened_day"], x["fix_by"]) for x in e], [(9, 39)], "closed and reopened on day 9: opened per accepted request")


@check("R46", "R80", "R81")
def rotation_retry_after_a_later_rotation_leaves_the_later_token_current():
    cases = [({"role": "scanner"}, lambda t: scan("d1", {}, token=t), 200),
             ({"team_id": "t1"}, lambda t: get("/deployments/d1", t), 200),
             ({"role": "feed"}, lambda t: advisory(f"A-{t}", token=t), 201)]
    for who, use, ok in cases:
        b, c = f"B-{list(who.values())[0]}", f"C-{list(who.values())[0]}"
        first = want(rotate(b, key=f"ab-{b}", **who), 200)
        want(rotate(c, **who), 200)
        again = want(rotate(b, key=f"ab-{b}", **who), 200, note=f"retry of A->B after B->C, {who}")
        eq(again.json, first.json, "replayed body")
        want(use(c), ok, note=f"C is still current for {who}")
        r = use(b)
        expect((r.status, r.code) == (401, "unauthenticated"), f"B must stay unknown for {who}, got {r!r}")


@check("R31")
def unknown_routes_and_methods_answer_in_the_error_shape():
    wrong = []
    for method, path in [("GET", "/nope"), ("GET", "/"), ("POST", "/nope"), ("GET", "/releases"), ("DELETE", "/plans"),
                         ("PUT", "/deployments/d1"), ("POST", "/summary"), ("GET", "/deployments/d1/extra/more"),
                         ("PATCH", "/advisories/A1"), ("POST", "/exposures")]:
        r = request(method, path, {} if method != "GET" else None, token=OPS, key=newkey())
        e = r.json.get("error") if isinstance(r.json, dict) else None
        if not (400 <= r.status < 500 and isinstance(e, dict) and isinstance(e.get("code"), str) and isinstance(e.get("message"), str)):
            wrong.append(f"{method} {path}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R32", "R36")
def bad_json_is_422_not_400():
    want(request("POST", "/releases", raw=b'{"package": "libz",', token=FEED, key=newkey()), 422, "validation_failed")
    want(request("POST", "/_test/reset", raw=b'{"teams": ['), 422, "validation_failed")
    want(request("POST", "/_test/import", raw=b'{"teams": ['), 422, "validation_failed")


@check("R36", "R87")
def no_body_size_cap_on_reset_or_import():
    teams = [{"team_id": f"t{i:02}", "token": f"big{i:02}-" + "x" * 200_000} for i in range(20)]
    body = {"teams": teams, "deployments": [dep("d1", "t00")], "feed_token": FEED, "scanner_token": SCAN, "ops_token": OPS}
    r = want(request("POST", "/_test/reset", body), 204, note="a 4 MB reset body")
    expect(r.seconds < 10, f"took {r.seconds:.2f}s")
    doc = want(request("GET", "/_test/export"), 200).json
    reset()
    want(request("POST", "/_test/import", doc), 204, note="import of the export of that world")
    want(get("/deployments/d1"), 200)


@check("R68", "R71", "R29")
def after_compares_the_pair_at_limit_1():
    ids = ["d", "d-1", "d.1", "d:1"]
    reset(fleet([dep(d) for d in ids]))
    releases("libz", "1.0.0")
    for a in ["A1", "z"]:
        want(advisory(a), 201)
    for d in ids:
        want(scan(d, {"libz": "1.0.0"}), 200)
    wanted = sorted((d, a) for d in ids for a in ["A1", "z"])
    got, after = [], None
    for _ in range(len(wanted) + 2):
        r = want(get("/exposures?limit=1" + (f"&after={after[0]}/{after[1]}" if after else "")), 200)
        got += keys(r)
        if not r.json["has_more"] or not keys(r):
            break
        after = keys(r)[-1]
    eq(got, wanted, "d, d-1, d.1, d:1 at limit=1")


@check("R35", "R69", "R70", "R71")
def bad_query_is_422_before_unknown_or_foreign_deployment_is_404():
    wrong = []
    for tok, did in [(OPS, "ghost"), (T1, "ghost"), (T1, "d3"), (T2, "d1")]:
        for q in ["limit=0", "limit=501", "limit=abc", "after=nope", "after=d1/", "after=a/b/c"]:
            for path in [f"/exposures?deployment_id={did}&{q}", f"/exposures?{q}&deployment_id={did}"]:
                r = get(path, tok)
                if (r.status, r.code) != (422, "validation_failed"):
                    wrong.append(f"{path} as {tok}: expected 422, got {r!r}")
        r = get(f"/exposures?deployment_id={did}&limit=5&after=d1/A1", tok)
        if (r.status, r.code) != (404, "not_found"):
            wrong.append(f"valid query, deployment {did} as {tok}: expected 404, got {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R35", "R44")
def unknown_team_404_comes_after_the_key_step_and_stale_time():
    releases("libz", "1.0.0", day=10)
    want(rotate("n1", day=3, key="stale-ghost", team_id="ghost"), 409, "stale_time")
    first = want(rotate("n1", day=10, key="ghost", team_id="ghost"), 404, "not_found")
    releases("libz", "2.0.0", day=20)
    again = want(rotate("n1", day=10, key="ghost", team_id="ghost"), 404, "not_found", "replayed although day 10 is now stale")
    eq(again.json, first.json, "replayed body")
    want(rotate("n2", day=10, key="ghost", team_id="ghost"), 409, "idempotency_key_reuse")


@check("R10", "R64", "R66")
def fix_by_plus_180_on_huge_days():
    for d in [2 ** 53 + 1, 2 ** 63 - 1, 2 ** 63, 2 ** 70 + 1]:
        reset()
        releases("libz", "1.0.0")
        want(scan("d1", {"libz": "1.0.0"}), 200)
        want(advisory("A1", severity=10, day=d), 201)
        e = all_exposures()
        eq([(x["opened_day"], x["fix_by"], x["overdue"]) for x in e], [(d, d + 180, False)], f"opened on {d}")
        releases("tick", "0.0.1", day=d + 180)
        eq(all_exposures()[0]["overdue"], False, f"day {d}+180 is not overdue")
        releases("tick", "0.0.2", day=d + 181)
        eq(summary(), {"day": d + 181, "open_exposures": 1, "overdue": 1, "exploited_open": 0, "risk": 3 * 10 * 5}, f"day {d}+181")


@check("R87")
def import_removes_what_the_document_does_not_hold():
    releases("libz", "1.0.0", "1.2.0")
    doc = want(request("GET", "/_test/export"), 200).json
    want(advisory("A1", day=5, key="later-adv"), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=5), 200)
    want(plan(5, 3), 201)
    want(rotate("later-token", day=5, role="feed"), 200)
    want(request("POST", "/_test/import", doc), 204)
    eq(summary(), {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0, "risk": 0}, "exposures and day of the importer are gone")
    want(get("/advisories/A1"), 404, "not_found", "advisory is gone")
    eq(deployment("d1")["last_scan_day"], None, "scan is gone")
    want(release("q", "1.0.0", day=0, token="later-token"), 401, "unauthenticated", "the importer's token is gone")
    want(release("q", "1.0.0", day=0, token=FEED, key="later-adv"), 201, note="the importer's remembered key is gone")
    want(plan(5, 3), 201, note="the importer's plan for day 5 is gone")
    want(rotate("later-token", day=5, role="feed"), 200, note="the importer's token history is gone")


@check("R87", "R88")
def a_reserialised_export_still_imports():
    releases("libz", "1.0.0", day=3)
    want(advisory("A1", day=3), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=3), 200)
    before = (summary(), all_exposures())
    raw = want(request("GET", "/_test/export"), 200).raw
    doc = json.loads(raw)
    for label, data in [("as received", raw), ("indented", json.dumps(doc, indent=3).encode()),
                        ("keys sorted, compact", json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()),
                        ("raw UTF-8", json.dumps(doc, ensure_ascii=False).encode())]:
        reset()
        want(request("POST", "/_test/import", raw=data), 204, note=label)
        eq((summary(), all_exposures()), before, f"state after importing the export {label}")
