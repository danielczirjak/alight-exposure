"""T23, T24, T39: POST /freezes."""
import json

from lib import *


def ups(day, slots=50):
    return want(plan(day, slots), 201).json["plan"]["upgrades"]


def closable(deployments=None):
    reset(fleet(deployments) if deployments else None)
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    for d in (deployments or fleet()["deployments"]):
        want(scan(d["deployment_id"], {"libz": "1.0.0"}), 200)


@check("T23")
def the_specs_example():
    eq(want(freeze("d1", 12, 15, day=10), 201).json, {"freeze": {"deployment_id": "d1", "from": 12, "until": 15, "day": 10}}, "§ Freezes")


@check("T23")
def a_team_may_freeze_its_own_and_ops_any():
    eq(want(freeze("d1", 3, 4, day=1, token=T1), 201).json, {"freeze": {"deployment_id": "d1", "from": 3, "until": 4, "day": 1}}, "t1 on d1")
    want(freeze("d3", 3, 4, day=1, token=T2), 201, note="t2 on d3")
    want(freeze("d3", 6, 6, day=1, token=OPS), 201, note="ops on d3")


@check("T23")
def another_teams_or_an_unknown_deployment_is_404():
    want(freeze("d3", 3, 4, token=T1), 404, "not_found", "another team's")
    want(freeze("d1", 3, 4, token=T2), 404, "not_found", "another team's")
    want(freeze("ghost", 3, 4, token=T1), 404, "not_found", "unknown, to a team")
    want(freeze("ghost", 3, 4, token=OPS), 404, "not_found", "unknown, to ops")


@check("T23", "R40")
def feed_and_scanner_may_not_freeze():
    want(freeze("d1", 3, 4, token=FEED), 403, "forbidden")
    want(freeze("d1", 3, 4, token=SCAN), 403, "forbidden")
    want(freeze("d1", 3, 4, token="nobody"), 401, "unauthenticated")


@check("T23", "R32", "R33")
def freeze_body_validation():
    ok = {"deployment_id": "d1", "from": 12, "until": 15, "day": 10}
    bodies = [{k: v for k, v in ok.items() if k != f} for f in ok]
    bodies += [{**ok, "from": 9}, {**ok, "until": 11}, {**ok, "from": 16}, {**ok, "from": "12"}, {**ok, "from": 12.0}, {**ok, "from": None}, {**ok, "from": True},
               {**ok, "until": "15"}, {**ok, "until": 15.5}, {**ok, "until": None}, {**ok, "day": -1}, {**ok, "day": None}, {**ok, "day": "10"},
               {**ok, "deployment_id": "a b"}, {**ok, "deployment_id": ""}, {**ok, "deployment_id": 1}, {**ok, "deployment_id": "d1\n"}, {**ok, "extra": 1}]
    wrong = []
    for b in bodies:
        r = post("/freezes", b)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{b}: {r!r}")
    r = request("POST", "/freezes", raw=b"[]", token=OPS, key=newkey())
    if (r.status, r.code) != (422, "validation_failed"):
        wrong.append(f"non-object: {r!r}")
    expect(not wrong, "\n      ".join(wrong))
    eq(summary()["day"], 0, "no refused freeze raised the day")


@check("T23")
def boundary_values_are_accepted():
    want(freeze("d1", 10, 10, day=10), 201, note="from = day, until = from")
    want(freeze("d1", 10, 10 ** 30, day=10), 201, note="until has no upper bound")
    big = 2 ** 70 + 1
    eq(want(freeze("d2", big, big + 2, day=10), 201).json, {"freeze": {"deployment_id": "d2", "from": big, "until": big + 2, "day": 10}}, "days beyond 2^64, exact")


@check("T23", "T39", "R79")
def freeze_needs_an_idempotency_key():
    for label, k in [("missing", None), ("empty", ""), ("201 chars", "k" * 201)]:
        want(request("POST", "/freezes", {"deployment_id": "d1", "from": 1, "until": 2, "day": 0}, token=OPS, key=k), 422, "validation_failed", label)


@check("T23", "R35")
def check_order():
    releases("libz", "1.0.0", day=10)
    want(freeze("d1", 12, 15, day=10, key="done"), 201)
    want(request("POST", "/freezes", raw=b"{", token=FEED), 403, "forbidden", "permission before body and key")
    want(freeze("ghost", 9, 8, day=10), 422, "validation_failed", "body before the 404: the deployment is named in the body")
    want(freeze("ghost", 12, 15, day=3, key="done"), 409, "idempotency_key_reuse", "key before stale_time and before the 404")
    want(freeze("ghost", 12, 15, day=3), 409, "stale_time", "stale_time before the 404 (J1)")
    want(freeze("d3", 12, 15, day=3, token=T1), 409, "stale_time", "stale_time before another team's 404 (J1)")
    want(freeze("ghost", 12, 15, day=10), 404, "not_found", "the state step")


@check("T23", "R20", "R21")
def the_day():
    want(freeze("d1", 30, 31, day=20), 201)
    eq(summary()["day"], 20, "an accepted freeze raises the highest day to its day, not to from or until")
    want(freeze("d1", 30, 31, day=19), 409, "stale_time")
    want(freeze("ghost", 999, 999, day=900), 404, "not_found")
    eq(summary()["day"], 20, "a refused freeze does not raise it")


@check("T39", "T23", "R81")
def replay_of_a_freeze_and_of_its_404():
    first = want(freeze("d1", 12, 15, day=10, key="f1"), 201)
    eq(want(freeze("d1", 12, 15, day=10, key="f1"), 201).json, first.json, "replay")
    a = want(freeze("ghost", 12, 15, day=10, key="g1"), 404, "not_found")
    b = want(freeze("ghost", 12, 15, day=10, key="g1"), 404, "not_found")
    eq(b.json, a.json, "the 404 is replayed")
    want(freeze("d1", 12, 15, day=10, key="g1"), 409, "idempotency_key_reuse", "the key holds the remembered 404 (J1)")


@check("T39", "R82", "R83")
def key_reuse_and_replay_before_stale_time():
    first = want(freeze("d1", 12, 15, day=10, key="f1"), 201)
    releases("libz", "1.0.0", day=40)
    eq(want(freeze("d1", 12, 15, day=10, key="f1"), 201).json, first.json, "replay although day 10 is now stale")
    want(freeze("d1", 12, 16, day=10, key="f1"), 409, "idempotency_key_reuse", "another body")
    want(change("d1", day=40, key="f1", criticality=2), 409, "idempotency_key_reuse", "another path, same caller")


@check("T39", "R80")
def keys_are_per_caller_and_survive_rotation():
    mine = want(freeze("d1", 12, 15, day=10, token=T1, key="k"), 201)
    want(freeze("d3", 12, 15, day=10, token=T2, key="k"), 201, note="t2's key k is its own")
    want(freeze("d2", 12, 15, day=10, token=OPS, key="k"), 201, note="ops' key k is its own")
    want(rotate("team1-2", day=10, team_id="t1"), 200)
    eq(want(freeze("d1", 12, 15, day=10, token="team1-2", key="k"), 201).json, mine.json, "t1 replays with its new token")


@check("T24")
def frozen_on_every_day_from_from_to_until_inclusive():
    closable([dep("d1")])
    want(freeze("d1", 5, 9, day=1), 201)
    for day in range(1, 14):
        eq(len(ups(day)), 0 if 5 <= day <= 9 else 1, f"freeze 5..9, plan for day {day}")


@check("T24")
def several_freezes_add_up():
    closable([dep("d1")])
    want(freeze("d1", 3, 4, day=1), 201)
    want(freeze("d1", 8, 8, day=1), 201)
    want(freeze("d1", 4, 6, day=1), 201)
    for day in range(1, 11):
        eq(len(ups(day)), 0 if day in (3, 4, 5, 6, 8) else 1, f"freezes 3-4, 8, 4-6: day {day}")


@check("T24", "R22")
def a_freeze_holds_whatever_the_windows():
    closable([dep("d1", windows=[0, 1, 2, 3, 4, 5, 6])])
    want(freeze("d1", 7, 13, day=1), 201)
    want(change("d1", day=8, windows=[2]), 200)
    eq(len(ups(9)), 0, "day 9 is in the windows (weekday 2) and inside the freeze")
    eq(len(ups(16)), 1, "day 16 is in the windows and after the freeze")


@check("T24")
def a_freeze_touches_only_its_deployment():
    closable()
    want(freeze("d1", 2, 2, day=1), 201)
    eq(sorted(u["deployment_id"] for u in ups(2)), ["d2", "d3"], "d1 is frozen, the others are not")


@check("T24", "R1", "R2")
def a_freeze_changes_nothing_that_runs_or_is_exposed():
    closable()
    before = ([deployment(d) for d in ["d1", "d2", "d3"]], all_exposures(), summary())
    want(freeze("d1", 0, 99), 201)
    eq(([deployment(d) for d in ["d1", "d2", "d3"]], all_exposures(), summary()), before, "reads after the freeze")


@check("T24", "R10")
def freezes_on_huge_days_are_exact():
    closable([dep("d1")])
    base = 2 ** 53
    want(freeze("d1", base + 1, base + 1), 201)
    eq(len(ups(base)), 1, "2^53 is not frozen")
    eq(len(ups(base + 1)), 0, "2^53 + 1 is frozen; a double cannot tell it from 2^53")
    eq(len(ups(base + 2)), 1, "2^53 + 2 is not frozen")


@check("T24", "T20")
def a_plan_scheduled_before_the_freeze_was_made_is_not_rewritten():
    closable([dep("d1")])
    first = want(plan(5, 3, key="p5"), 201).json
    want(freeze("d1", 5, 9, day=5), 201)
    eq(want(plan(5, 3, key="p5"), 201).json, first, "the day-5 plan is replayed as it was")
