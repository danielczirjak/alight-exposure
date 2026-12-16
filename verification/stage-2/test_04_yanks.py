"""T21, T22, T39: POST /yanks."""
from lib import *


def ups(day, slots=50):
    return want(plan(day, slots), 201).json["plan"]["upgrades"]


@check("T21")
def the_specs_example():
    releases("libz", "2.0", eco="heron")
    eq(want(yank("libz", "2.0.0", day=9, eco="heron"), 200).json, {"yank": {"ecosystem": "heron", "package": "libz", "version": "2.0", "day": 9}}, "§ Yanked releases")


@check("T21")
def unknown_release_and_already_yanked():
    releases("libz", "1.0.0")
    want(yank("libz", "1.0.1"), 409, "unknown_release", "a version that was never released")
    want(yank("ghost", "1.0.0"), 409, "unknown_release", "a package with no release")
    want(yank("libz", "1.0.0", eco="wren"), 409, "unknown_release", "released, but in another ecosystem")
    want(yank("libz", "1.0.0"), 200)
    want(yank("libz", "1.0.0"), 409, "already_yanked")
    want(yank("libz", "1.0.0", day=40), 409, "already_yanked")


@check("T21")
def a_yanked_release_is_still_released():
    releases("libz", "1.0.0")
    want(yank("libz", "1.0.0"), 200)
    want(release("libz", "1.0.0"), 409, "already_released")


@check("T21", "R40")
def only_the_feed_may_yank():
    releases("libz", "1.0.0")
    for tok in [SCAN, OPS, T1, T2]:
        want(yank("libz", "1.0.0", token=tok), 403, "forbidden", f"as {tok}")
    want(yank("libz", "1.0.0", token="nobody"), 401, "unauthenticated")
    want(yank("libz", "1.0.0"), 200, note="none of the refused calls yanked it")


@check("T21", "R32", "R33")
def yank_body_validation():
    releases("libz", "1.0.0", day=5)
    ok = {"package": "libz", "version": "1.0.0", "day": 5}
    bodies = [{k: v for k, v in ok.items() if k != f} for f in ok]
    bodies += [{**ok, "extra": 1}, {**ok, "version": "1.0"}, {**ok, "version": None}, {**ok, "package": "Bad Name"}, {**ok, "day": -1}, {**ok, "day": "5"}, {**ok, "day": 5.0}, {**ok, "day": True}, [], None]
    wrong = []
    for b in bodies:
        r = request("POST", "/yanks", raw=json_bytes(b), token=FEED, key=newkey())
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{b}: {r!r}")
    r = request("POST", "/yanks", raw=b"{", token=FEED, key=newkey())
    if (r.status, r.code) != (422, "validation_failed"):
        wrong.append(f"malformed: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("T21", "T39", "R79")
def yank_needs_an_idempotency_key():
    releases("libz", "1.0.0")
    for label, k in [("missing", None), ("empty", ""), ("201 chars", "k" * 201)]:
        want(request("POST", "/yanks", {"package": "libz", "version": "1.0.0", "day": 0}, token=FEED, key=k), 422, "validation_failed", label)
    want(yank("libz", "1.0.0"), 200)


@check("T21", "R35")
def check_order():
    releases("libz", "1.0.0", day=10)
    want(yank("libz", "1.0.0", day=10, key="done"), 200)
    want(request("POST", "/yanks", raw=b"{", token=OPS), 403, "forbidden", "permission before body and key")
    want(yank("libz", "not a version", day=3, key="done"), 422, "validation_failed", "body before the key and before stale_time")
    want(yank("libz", "2.0.0", day=3, key="done"), 409, "idempotency_key_reuse", "key before stale_time and before unknown_release")
    want(yank("libz", "9.9.9", day=3), 409, "stale_time", "stale_time before unknown_release")
    want(yank("libz", "1.0.0", day=3), 409, "stale_time", "stale_time before already_yanked")


@check("T21", "R20", "R21")
def the_day():
    releases("libz", "1.0.0", "2.0.0", day=5)
    want(yank("libz", "1.0.0", day=4), 409, "stale_time")
    want(yank("libz", "9.9.9", day=900), 409, "unknown_release")
    eq(summary()["day"], 5, "a refused yank does not raise the day")
    want(yank("libz", "1.0.0", day=12), 200)
    eq(summary()["day"], 12, "an accepted yank raises it")
    want(yank("libz", "1.0.0", day=900), 409, "already_yanked")
    eq(summary()["day"], 12, "already_yanked does not raise it")


@check("T39", "R81")
def replay_of_a_yank_and_of_its_refusals():
    a = want(yank("libz", "1.0.0", key="early"), 409, "unknown_release")
    releases("libz", "1.0.0")
    b = want(yank("libz", "1.0.0", key="early"), 409, "unknown_release", "the first response was a refusal")
    eq(b.json, a.json, "same body")
    first = want(yank("libz", "1.0.0", key="y1"), 200)
    eq(want(yank("libz", "1.0.0", key="y1"), 200).json, first.json, "replay, not already_yanked")
    want(yank("libz", "1.0.0", key="y2"), 409, "already_yanked")
    want(yank("libz", "1.0.0", key="y2"), 409, "already_yanked")


@check("T39", "R82", "R83")
def key_reuse_and_replay_before_stale_time():
    releases("libz", "1.0.0", "2.0.0", day=5)
    first = want(yank("libz", "1.0.0", day=5, key="y1"), 200)
    want(release("libz", "3.0.0", day=30), 201)
    eq(want(yank("libz", "1.0.0", day=5, key="y1"), 200).json, first.json, "replay although day 5 is now stale")
    want(yank("libz", "2.0.0", day=30, key="y1"), 409, "idempotency_key_reuse", "another body")
    want(release("libz", "1.0.0", day=30, key="y1"), 409, "idempotency_key_reuse", "another path, same caller")
    want(yank("libz", "2.0.0", day=30), 200, note="the reuse refusals yanked nothing")


@check("T39", "R80")
def a_yank_key_survives_a_feed_token_rotation():
    releases("libz", "1.0.0")
    first = want(yank("libz", "1.0.0", key="y1"), 200)
    want(rotate("feed-2", role="feed"), 200)
    eq(want(yank("libz", "1.0.0", token="feed-2", key="y1"), 200).json, first.json, "replay with the new token")


@check("T22", "T20")
def no_plan_moves_to_a_yanked_release():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    eq(ups(1), [{"deployment_id": "d1", "ecosystem": "plain", "package": "libz", "version": "1.2.0"}], "before the yank")
    want(yank("libz", "1.2.0", day=1), 200)
    eq(ups(2), [], "the only closing release is yanked")
    releases("libz", "1.3.0", day=2)
    eq(ups(3), [{"deployment_id": "d1", "ecosystem": "plain", "package": "libz", "version": "1.3.0"}], "a later release closes it again")


@check("T22")
def the_next_closing_release_is_used_in_every_ecosystem():
    for eco, (old, fixed, later) in {"wren": ("1.0.0", "1.2.0", "1.3.0"), "heron": ("1.0", "1.2", "1.3"), "crane": ("1.0", "1.2", "1.3")}.items():
        reset()
        releases("libz", old, fixed, later, eco=eco)
        want(advisory("A1", ranges=[rng(None, fixed)], eco=eco), 201)
        want(scan("d1", {f"{eco}/libz": old}), 200)
        want(yank("libz", fixed, eco=eco), 200)
        eq(ups(1), [{"deployment_id": "d1", "ecosystem": eco, "package": "libz", "version": later}], f"{eco}: {fixed} is yanked, {later} remains")


@check("T22")
def a_scan_may_report_a_yanked_release():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(yank("libz", "1.0.0"), 200)
    r = want(scan("d1", {"libz": "1.0.0"}, day=3), 200)
    eq(r.json["deployment"]["packages"], [{"ecosystem": "plain", "package": "libz", "version": "1.0.0"}], "the scan is taken")
    eq([(e["advisory_id"], e["opened_day"]) for e in all_exposures()], [("A1", 3)], "and it opens the exposure")


@check("T22", "R1", "R2")
def a_yank_changes_nothing_that_runs_or_is_exposed():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    before = (deployment("d1"), all_exposures(), summary())
    want(yank("libz", "1.0.0"), 200)
    eq((deployment("d1"), all_exposures(), summary()), before, "reads after the yank")


def json_bytes(obj):
    import json
    return json.dumps(obj).encode()
