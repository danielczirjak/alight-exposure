"""§12 retries: replay, refusal replay, key reuse, caller scope, rotation."""
from lib import *


def twice(label, send):
    a = send()
    b = send()
    eq((b.status, b.json), (a.status, a.json), f"{label}: the repeat must return the first status and body")
    return a


@check("R81", "R47")
def replay_release():
    a = twice("release", lambda: release("libz", "1.0.0", key="r1"))
    want(a, 201)
    want(release("libz", "1.0.0"), 409, "already_released", "it was released once")


@check("R81", "R52")
def replay_advisory():
    want(twice("advisory", lambda: advisory("A1", day=3, key="a1")), 201)


@check("R81", "R54")
def replay_exploited():
    want(advisory("A1"), 201)
    want(twice("exploited", lambda: exploited("A1", day=9, key="x1")), 200)


@check("R81", "R56", "R1")
def replay_scan_does_not_scan_again():
    releases("libz", "1.0.0", "2.0.0")
    first = want(scan("d1", {"libz": "1.0.0"}, day=4, key="s1"), 200)
    want(scan("d1", {"libz": "2.0.0"}, day=4), 200)
    again = want(scan("d1", {"libz": "1.0.0"}, day=4, key="s1"), 200)
    eq(again.json, first.json, "replay returns the first body, not current state")
    eq(deployment("d1")["packages"], [{"package": "libz", "version": "2.0.0"}], "replay must not scan again")


@check("R81", "R61")
def replay_change_does_not_change_again():
    first = want(change("d1", day=4, key="c1", criticality=5), 200)
    want(change("d1", day=4, criticality=1), 200)
    eq(want(change("d1", day=4, key="c1", criticality=5), 200).json, first.json, "replayed body")
    eq(deployment("d1")["criticality"], 1, "replay must not apply again")


@check("R81", "R46")
def replay_token_does_not_rotate_again():
    first = want(rotate("feed-2", day=1, key="t1", role="feed"), 200)
    want(rotate("feed-3", day=1, role="feed"), 200)
    eq(want(rotate("feed-2", day=1, key="t1", role="feed"), 200).json, first.json, "replay, not token_taken")
    want(release("libz", "1.0.0", day=1, token="feed-3"), 201, note="feed-3 still current")
    want(release("libz", "1.0.1", day=1, token="feed-2"), 401, "unauthenticated")


@check("R81", "R73", "R74")
def replay_plan():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    first = want(plan(7, 12, key="p1"), 201)
    want(scan("d1", {"libz": "1.2.0"}, day=7), 200)
    eq(want(plan(7, 12, key="p1"), 201).json, first.json, "same plan, not already_planned and not recomputed")
    want(plan(7, 12), 409, "already_planned")


@check("R81")
def refusal_unknown_release_is_replayed_even_after_it_would_succeed():
    a = want(scan("d1", {"libz": "1.0.0"}, key="s1"), 409, "unknown_release")
    releases("libz", "1.0.0")
    b = want(scan("d1", {"libz": "1.0.0"}, key="s1"), 409, "unknown_release", "first response was a refusal")
    eq(b.json, a.json, "identical body")
    eq(deployment("d1")["last_scan_day"], None, "and it changed nothing")


@check("R81", "R83")
def refusal_stale_time_is_replayed():
    releases("libz", "1.0.0", day=10)
    want(release("libz", "2.0.0", day=3, key="r1"), 409, "stale_time")
    want(release("libz", "2.0.0", day=3, key="r1"), 409, "stale_time")
    want(release("libz", "2.0.0", day=10), 201, note="the refused release never happened")


@check("R81")
def refusal_already_released_is_replayed():
    releases("libz", "1.0.0")
    twice("already_released", lambda: release("libz", "1.0.0", key="r1"))


@check("R81", "R44", "R35")
def refusal_token_taken_is_replayed():
    want(rotate(SCAN, key="t1", role="feed"), 409, "token_taken")
    want(rotate(SCAN, key="t1", role="feed"), 409, "token_taken")


@check("R81")
def refusal_already_exists_exploited_planned():
    want(advisory("A1"), 201)
    twice("already_exists", lambda: advisory("A1", key="a2"))
    want(exploited("A1"), 200)
    twice("already_exploited", lambda: exploited("A1", key="x2"))
    want(plan(3, 1), 201)
    twice("already_planned", lambda: plan(3, 1, key="p2"))


@check("R82")
def same_key_different_body():
    want(release("libz", "1.0.0", key="k1"), 201)
    want(release("libz", "1.0.1", key="k1"), 409, "idempotency_key_reuse")
    want(release("libz", "1.0.0", day=1, key="k1"), 409, "idempotency_key_reuse", "only the day differs")
    want(release("liby", "1.0.0", key="k1"), 409, "idempotency_key_reuse")
    want(release("libz", "1.0.1"), 201, note="the reuse refusals changed nothing")
    want(release("libz", "1.0.0", key="k1"), 201, note="the original is still replayed afterwards")


@check("R82")
def same_key_different_path():
    want(scan("d1", {}, key="k1"), 200)
    want(scan("d2", {}, key="k1"), 409, "idempotency_key_reuse", "same body, another deployment's path")
    eq(deployment("d2")["last_scan_day"], None, "d2 untouched")
    want(change("d1", key="k2", criticality=4), 200)
    want(plan(0, 1, key="k2"), 409, "idempotency_key_reuse", "another endpoint")
    want(change("d2", key="k2", criticality=4), 409, "idempotency_key_reuse")


@check("R82", "R81")
def reuse_after_a_remembered_refusal():
    want(scan("d1", {"libz": "1.0.0"}, key="k1"), 409, "unknown_release")
    want(scan("d1", {}, key="k1"), 409, "idempotency_key_reuse")


@check("R80")
def keys_are_per_caller():
    want(release("libz", "1.0.0", key="shared"), 201)
    want(scan("d1", {"libz": "1.0.0"}, key="shared"), 200, note="scanner's 'shared' is its own")
    want(plan(0, 0, key="shared"), 201, note="ops' 'shared' is its own")


@check("R80", "R46")
def keys_survive_rotation_for_each_role():
    f = want(release("libz", "1.0.0", key="k1"), 201)
    s = want(scan("d1", {"libz": "1.0.0"}, key="k1"), 200)
    want(rotate("feed-2", role="feed"), 200)
    want(rotate("scan-2", role="scanner"), 200)
    eq(want(release("libz", "1.0.0", token="feed-2", key="k1"), 201).json, f.json, "feed replays with its new token")
    eq(want(scan("d1", {"libz": "1.0.0"}, token="scan-2", key="k1"), 200).json, s.json, "scanner replays with its new token")
    want(release("libz", "5.0.0", token="feed-2", key="k1"), 409, "idempotency_key_reuse")
    want(release("libz", "1.0.0", token=FEED, key="k1"), 401, "unauthenticated", "the token check comes before the replay")


@check("R81")
def same_body_means_same_json():
    raw1 = b'{"package":"libz","version":"1.0.0","day":0}'
    raw2 = b'{ "day": 0,\n  "version": "1.0.0", "package": "libz" }'
    a = want(request("POST", "/releases", raw=raw1, token=FEED, key="k1"), 201)
    b = want(request("POST", "/releases", raw=raw2, token=FEED, key="k1"), 201, note="whitespace and key order differ only (I3)")
    eq(b.json, a.json, "replayed body")


@check("R81", "R35")
def a_422_does_not_burn_the_key():
    want(release("libz", "nope", key="k1"), 422, "validation_failed")
    want(release("libz", "1.0.0", key="k1"), 201, note="body-stage refusals come before the key step (I2)")


@check("R81", "R35")
def a_403_does_not_burn_the_key():
    want(plan(0, 1, token=FEED, key="k1"), 403, "forbidden")
    want(release("libz", "1.0.0", key="k1"), 201)


@check("R81", "R44", "R35")
def unknown_team_404_is_a_state_refusal_and_is_remembered():
    # POST /tokens takes team_id in the body, so its 404 comes at the state step, after the key step.
    want(rotate("n1", key="k1", team_id="ghost"), 404, "not_found")
    want(rotate("n1", key="k1", role="feed"), 409, "idempotency_key_reuse", "the key holds the remembered 404")
    want(rotate("n1", key="k1", team_id="ghost"), 404, "not_found")


@check("R81", "R21")
def a_replay_does_not_raise_or_lower_the_day():
    want(release("libz", "1.0.0", day=5, key="k1"), 201)
    releases("libz", "2.0.0", day=30)
    want(release("libz", "1.0.0", day=5, key="k1"), 201)
    eq(summary()["day"], 30, "replay of a day-5 request leaves the highest day alone")


@check("R81", "R9")
def twenty_repeats_one_effect():
    releases("libz", "1.0.0")
    first = want(scan("d1", {"libz": "1.0.0"}, day=2, key="k1"), 200)
    want(scan("d1", {}, day=3), 200)
    for _ in range(20):
        eq(want(scan("d1", {"libz": "1.0.0"}, day=2, key="k1"), 200).json, first.json, "replay")
    eq(deployment("d1")["packages"], [], "still what the latest real scan said")
