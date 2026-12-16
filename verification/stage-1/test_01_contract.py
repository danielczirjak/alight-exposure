"""§4 runtime contract: health, reset, reset validation, state after a reset."""
import copy

from lib import *


@check("R30")
def health_needs_no_token():
    r = want(request("GET", "/health"), 200)
    # §4 fixes the 200; the body is what harness/docker_driver.py wait_healthy requires before it counts as healthy
    expect(isinstance(r.json, dict) and r.json.get("status") == "ok", f'/health body must be JSON with "status": "ok", got {r!r}')


@check("R31")
def error_shape_on_each_status():
    want(request("GET", "/summary"), 401, "unauthenticated")
    want(get("/summary", FEED), 403, "forbidden")
    want(get("/deployments/nope"), 404, "not_found")
    want(post("/releases", {}, FEED), 422, "validation_failed")
    releases("libz", "1.0.0")
    want(release("libz", "1.0.0"), 409, "already_released")


@check("R36", "R39")
def reset_replaces_everything_and_needs_no_token():
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    body = {"teams": [{"team_id": "z9", "token": "zz"}], "deployments": [dep("q1", "z9", 1, [2])],
            "feed_token": "f2", "scanner_token": "s2", "ops_token": "o2"}
    reset(body)
    want(get("/summary", OPS), 401, "unauthenticated", "old ops token must be unknown after reset")
    want(get("/deployments/d1", "o2"), 404, "not_found", "old deployment must be gone")
    want(get("/advisories/A1", "o2"), 404, "not_found", "old advisory must be gone")
    eq(want(get("/deployments/q1", "zz"), 200).json,
       {"deployment": {"deployment_id": "q1", "team_id": "z9", "criticality": 1, "windows": [2],
                       "packages": [], "last_scan_day": None}}, "new fleet as given")


@check("R38", "R21")
def after_reset_day_is_zero():
    releases("libz", "1.0.0", day=50)
    reset()
    eq(summary(), {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0, "risk": 0}, "empty summary")
    want(release("libz", "1.0.0", day=0), 201, note="day 0 accepted again and the release is new")


@check("R38")
def after_reset_no_releases_advisories_scans_plans():
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    want(plan(0, 3), 201)
    reset()
    want(scan("d1", {"libz": "1.0.0"}), 409, "unknown_release")
    want(get("/advisories/A1"), 404, "not_found")
    eq(deployment("d1")["last_scan_day"], None, "no scans")
    eq(all_exposures(), [], "no exposures")
    want(plan(0, 3), 201, note="no plan for day 0 after reset")


@check("R38", "R45")
def after_reset_token_history_is_gone():
    want(rotate("fresh-1", role="feed"), 200)
    reset()
    want(release("libz", "1.0.0", token="fresh-1"), 401, "unauthenticated")
    want(release("libz", "1.0.0", token=FEED), 201)
    want(rotate("fresh-1", role="feed"), 200, note="history of the previous world is gone")


@check("R38", "R81")
def after_reset_remembered_retries_are_gone():
    want(release("libz", "1.0.0", key="same"), 201)
    reset()
    want(release("other", "2.0.0", key="same"), 201, note="key from before the reset is free")


@check("R36", "R37")
def empty_fleet_is_valid():
    body = {"teams": [], "deployments": [], "feed_token": "a", "scanner_token": "b", "ops_token": "c"}
    reset(body)
    eq(want(get("/exposures", "c"), 200).json, {"exposures": [], "has_more": False}, "empty fleet")


@check("R36")
def reset_takes_the_full_fleet_size_within_10s():
    deps = [dep(f"d{i:03}", f"t{i % 20:02}", 1 + i % 5) for i in range(300)]
    body = fleet(deps, teams=[f"t{i:02}" for i in range(20)])
    r = want(request("POST", "/_test/reset", body), 204)
    expect(r.seconds < 10, f"reset of 300 deployments took {r.seconds:.2f}s")


def _mutations():
    def m(fn):
        b = fleet()
        fn(b)
        return b

    def setv(path, value):
        def fn(b):
            o = b
            for p in path[:-1]:
                o = o[p]
            o[path[-1]] = copy.deepcopy(value)
        return m(fn)

    def drop(path):
        def fn(b):
            o = b
            for p in path[:-1]:
                o = o[p]
            del o[path[-1]]
        return m(fn)

    for f in ["teams", "deployments", "feed_token", "scanner_token", "ops_token"]:
        yield f"missing {f}", drop([f])
        yield f"null {f}", setv([f], None)
    for f in ["team_id", "token"]:
        yield f"missing teams[0].{f}", drop(["teams", 0, f])
    for f in ["deployment_id", "team_id", "criticality", "windows"]:
        yield f"missing deployments[0].{f}", drop(["deployments", 0, f])
    yield "unnamed top-level field", setv(["extra"], 1)
    yield "unnamed team field", setv(["teams", 0, "extra"], 1)
    yield "unnamed deployment field", setv(["deployments", 0, "extra"], 1)
    yield "duplicate team_id", setv(["teams", 1, "team_id"], "t1")
    yield "duplicate deployment_id", setv(["deployments", 1, "deployment_id"], "d1")
    yield "duplicate team tokens", setv(["teams", 1, "token"], "tok-t1")
    yield "feed token = scanner token", setv(["feed_token"], "tok-scanner")
    yield "ops token = team token", setv(["ops_token"], "tok-t2")
    yield "scanner token = ops token", setv(["scanner_token"], "tok-ops")
    for f in ["feed_token", "scanner_token", "ops_token"]:
        yield f"empty {f}", setv([f], "")
        yield f"numeric {f}", setv([f], 7)
    yield "empty team token", setv(["teams", 0, "token"], "")
    yield "empty team_id", setv(["teams", 1, "team_id"], "")
    yield "empty deployment_id", setv(["deployments", 0, "deployment_id"], "")
    yield "deployment_id with slash", setv(["deployments", 0, "deployment_id"], "a/b")
    yield "deployment_id with space", setv(["deployments", 0, "deployment_id"], "a b")
    yield "deployment_id 65 chars", setv(["deployments", 0, "deployment_id"], "d" * 65)
    yield "deployment_id trailing newline", setv(["deployments", 0, "deployment_id"], "d1x\n")
    yield "unlisted team_id", setv(["deployments", 0, "team_id"], "ghost")
    for bad in [0, 6, -1, True, "3", 3.5, None, [3]]:
        yield f"criticality {bad!r}", setv(["deployments", 0, "criticality"], bad)
    for bad in [[], [7], [-1], [0, 0], [True], ["0"], [1.5], 3, "0", None, [0, 1, 2, 3, 4, 5, 6, 0]]:
        yield f"windows {bad!r}", setv(["deployments", 0, "windows"], bad)
    yield "teams is an object", setv(["teams"], {})
    yield "deployments is an object", setv(["deployments"], {})
    yield "team is a string", setv(["teams", 0], "t1")
    yield "deployment is null", setv(["deployments", 0], None)
    yield "last deployment invalid", setv(["deployments", 2, "criticality"], 9)


@check("R37", "R32", "R33")
def invalid_resets_are_422_and_change_nothing():
    releases("libz", "1.0.0", day=4)
    want(advisory("A1", day=4), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    before = (summary(), all_exposures(), deployment("d1"))
    wrong = []
    for label, body in _mutations():
        r = request("POST", "/_test/reset", body)
        if r.status != 422 or r.code != "validation_failed":
            wrong.append(f"{label}: {r!r}")
            reset()
            releases("libz", "1.0.0", day=4)
            want(advisory("A1", day=4), 201)
            want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
        else:
            after = (summary(), all_exposures(), deployment("d1"))
            if after != before:
                wrong.append(f"{label}: answered 422 but state changed")
    expect(not wrong, "invalid reset bodies not refused cleanly:\n      " + "\n      ".join(wrong))


@check("R37", "R32")
def malformed_reset_bodies():
    for raw in [b"", b"{", b"[]", b"null", b"42", b'"x"', b"\xff\xfe", b"{}"]:
        want(request("POST", "/_test/reset", raw=raw), 422, "validation_failed", f"raw {raw!r}")
    want(get("/deployments/d1"), 200, note="state unchanged")


@check("R11", "R34", "R44")
def teams_and_deployments_exist_only_from_the_reset():
    want(scan("d99", {}), 404, "not_found")
    want(change("d99", criticality=2), 404, "not_found")
    want(get("/deployments/d99"), 404, "not_found", "neither request created it")
    want(rotate("n1", team_id="t99"), 404, "not_found")
    want(get("/exposures", "n1"), 401, "unauthenticated", "no team t99 and no token n1 came into being")
