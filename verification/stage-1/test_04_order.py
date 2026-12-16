"""§4 check order: token, permission, path ids, body, repeated key, stale_time, state."""
from lib import *


@check("R35")
def token_before_everything():
    want(request("POST", "/deployments/ghost/scans", raw=b"{", token="nobody"), 401, "unauthenticated")
    want(request("POST", "/plans", {"day": -1}, token="nobody"), 401, "unauthenticated")
    want(request("GET", "/exposures?limit=0", token="nobody"), 401, "unauthenticated")


@check("R35")
def permission_before_path_body_and_key():
    want(request("POST", "/deployments/ghost/scans", raw=b"{", token=FEED), 403, "forbidden")
    want(request("POST", "/advisories/ghost/exploited", raw=b"{", token=OPS), 403, "forbidden")
    want(request("GET", "/advisories/ghost", token=T1), 403, "forbidden")
    want(request("GET", "/deployments/ghost", token=FEED), 403, "forbidden")
    want(request("POST", "/deployments/ghost/changes", {"day": -1}, token=SCAN, key=newkey()), 403, "forbidden")


@check("R35", "R34")
def path_ids_before_body_and_key():
    want(request("POST", "/deployments/ghost/scans", raw=b"{", token=SCAN), 404, "not_found")
    want(request("POST", "/deployments/ghost/changes", {"day": -1}, token=OPS), 404, "not_found")
    want(request("POST", "/advisories/ghost/exploited", {"day": "x"}, token=FEED), 404, "not_found")
    want(get("/deployments/ghost"), 404, "not_found")
    want(get("/deployments/ghost", T1), 404, "not_found")
    want(get("/advisories/ghost"), 404, "not_found")
    want(get("/exposures?deployment_id=ghost"), 404, "not_found")


@check("R35", "R34")
def path_ids_before_a_remembered_key():
    want(scan("d1", {}, key="seen"), 200)
    want(scan("ghost", {}, key="seen"), 404, "not_found", "unknown path id is found before the key is looked at")


@check("R35")
def body_before_repeated_key():
    want(release("libz", "1.0.0", key="seen"), 201)
    want(release("libz", "not-a-version", key="seen"), 422, "validation_failed", "invalid body with a used key")
    want(post("/releases", {"package": "libz", "version": "1.0.0", "day": 0, "x": 1}, FEED, "seen"), 422, "validation_failed")


@check("R35", "R20")
def body_before_stale_time():
    releases("libz", "1.0.0", day=10)
    want(release("BAD NAME", "1.0.0", day=3), 422, "validation_failed")
    want(plan(3, -1), 422, "validation_failed")
    want(request("POST", "/plans", {"day": 3, "slots": 1}, token=OPS), 422, "validation_failed",
         "missing Idempotency-Key is a body-stage 422 (interpretation I1)")


@check("R35", "R83", "R82")
def key_reuse_before_stale_time():
    want(release("libz", "1.0.0", day=5, key="seen"), 201)
    releases("libz", "2.0.0", day=10)
    want(release("libz", "3.0.0", day=3, key="seen"), 409, "idempotency_key_reuse")


@check("R35", "R83", "R81")
def replay_before_stale_time():
    first = want(release("libz", "1.0.0", day=5, key="seen"), 201)
    releases("libz", "2.0.0", day=10)
    again = want(release("libz", "1.0.0", day=5, key="seen"), 201, note="retry of an earlier request")
    eq(again.json, first.json, "replayed body")


@check("R35", "R20")
def stale_time_before_every_state_refusal():
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    want(exploited("A1"), 200)
    want(plan(0, 1), 201)
    releases("libz", "9.0.0", day=10)
    want(release("libz", "1.0.0", day=9), 409, "stale_time", "before already_released")
    want(advisory("A1", day=9), 409, "stale_time", "before already_exists")
    want(exploited("A1", day=9), 409, "stale_time", "before already_exploited")
    want(scan("d1", {"libz": "7.7.7"}, day=9), 409, "stale_time", "before unknown_release")
    want(plan(0, 1, ), 409, "stale_time", "before already_planned")
    want(rotate(FEED, day=9, role="feed"), 409, "stale_time", "before token_taken")
    want(rotate("n1", day=9, team_id="ghost"), 409, "stale_time", "before unknown team 404")


@check("R35")
def state_refusals_at_an_acceptable_day():
    releases("libz", "1.0.0", day=10)
    want(release("libz", "1.0.0", day=10), 409, "already_released")
    want(rotate("n1", day=10, team_id="ghost"), 404, "not_found")
    want(scan("d1", {"libz": "7.7.7"}, day=10), 409, "unknown_release")
