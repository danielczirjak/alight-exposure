"""§9 GET /exposures: ordering, team scope, filter, limit, after, has_more."""
from urllib.parse import quote

from lib import *

DEPS = ["d1", "d1-a", "d1.a", "d1:a", "d10", "d2", "D1", "d_1"]
ADVS = ["A1", "A10", "A2", "a1", "A1-x", "A1.x", "_z"]


def build():
    reset(fleet([dep(d, "t1" if i % 2 == 0 else "t2") for i, d in enumerate(DEPS)]))
    releases("libz", "1.0.0")
    for a in ADVS:
        want(advisory(a), 201)
    for d in reversed(DEPS):
        want(scan(d, {"libz": "1.0.0"}), 200)
    return sorted((d, a) for d in DEPS for a in ADVS)


def keys(r):
    return [(e["deployment_id"], e["advisory_id"]) for e in r.json["exposures"]]


@check("R68", "R29")
def order_is_deployment_then_advisory_by_characters():
    wanted = build()
    r = want(get("/exposures?limit=500"), 200)
    eq(keys(r), wanted, "deployment_id order, then advisory_id (a tuple order: 'd1' sorts before 'd1-a')")


@check("R68", "R41")
def team_sees_only_its_own():
    wanted = build()
    for i, tok in enumerate([T1, T2]):
        mine = {d for j, d in enumerate(DEPS) if j % 2 == i}
        eq(keys(want(get("/exposures?limit=500", tok), 200)), [k for k in wanted if k[0] in mine], f"view of {tok}")


@check("R68", "R59")
def closed_exposures_are_not_listed():
    build()
    want(scan("d2", {}), 200)
    expect(all(k[0] != "d2" for k in keys(want(get("/exposures?limit=500"), 200))), "d2's exposures closed but still listed")


@check("R70", "R72")
def every_limit_boundary():
    wanted = build()
    n = len(wanted)
    for limit in [1, 2, n - 1, n, n + 1, 499, 500]:
        r = want(get(f"/exposures?limit={limit}"), 200)
        eq(keys(r), wanted[:limit], f"limit={limit}")
        eq(r.json["has_more"], limit < n, f"has_more with limit={limit}, {n} open")


@check("R70")
def invalid_limits():
    wrong = []
    for v in ["0", "501", "-1", "abc", "1.5", "", "1e2", "99999999999999999999"]:
        r = get(f"/exposures?limit={v}")
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"limit={v!r}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R70", "R72")
def default_limit_is_100():
    releases("libz", "1.0.0")
    want(scan("d1", {"libz": "1.0.0"}), 200)
    for i in range(100):
        want(advisory(f"A{i:03}"), 201)
    r = want(get("/exposures"), 200)
    eq((len(r.json["exposures"]), r.json["has_more"]), (100, False), "exactly 100 open")
    want(advisory("A100"), 201)
    r = want(get("/exposures"), 200)
    eq((len(r.json["exposures"]), r.json["has_more"]), (100, True), "101 open")
    r = want(get("/exposures?after=d1/A099"), 200)
    eq((keys(r), r.json["has_more"]), ([("d1", "A100")], False), "last page")


@check("R71", "R72")
def walking_with_after_visits_each_once():
    wanted = build()
    for limit in [1, 3, 7]:
        got = [(e["deployment_id"], e["advisory_id"]) for e in all_exposures(limit=limit)]
        eq(got, wanted, f"walk with limit={limit}")


@check("R71")
def after_a_key_that_does_not_exist():
    wanted = build()
    for after in [("A", "A"), ("d1", "A15"), ("d1", "zzz"), ("d1-", "A1"), ("d15", "A1"), ("zzz", "A1"), ("D1", "_z"), ("0", "0")]:
        r = want(get(f"/exposures?limit=500&after={after[0]}/{after[1]}"), 200)
        eq(keys(r), [k for k in wanted if k > after], f"after={after[0]}/{after[1]}")


@check("R71")
def after_percent_encoded():
    wanted = build()
    r = want(get("/exposures?limit=500&after=" + quote("d1:a/A2", safe="")), 200)
    eq(keys(r), [k for k in wanted if k > ("d1:a", "A2")], "after sent percent-encoded")


@check("R71")
def after_survives_the_closing_of_its_own_exposure():
    build()
    want(scan("d10", {}), 200)
    r = want(get("/exposures?limit=500&after=d10/A2"), 200)
    eq(keys(r), sorted((d, a) for d in DEPS for a in ADVS if d != "d10" and (d, a) > ("d10", "A2")), "cursor on a closed exposure")


@check("R71")
def invalid_after():
    wrong = []
    for v in ["d1", "d1/", "/A1", "/", "", "d1/A1/x", "d1//A1", "d%201/A1", "d1/" + "A" * 65, "d1,A1"]:
        r = get(f"/exposures?after={v}")
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"after={v!r}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R69", "R72")
def deployment_filter_with_paging():
    wanted = build()
    mine = [k for k in wanted if k[0] == "d1"]
    r = want(get("/exposures?deployment_id=d1&limit=500"), 200)
    eq((keys(r), r.json["has_more"]), (mine, False), "filter")
    r = want(get(f"/exposures?deployment_id=d1&limit={len(mine)}"), 200)
    eq(r.json["has_more"], False, "has_more counts only the filtered list")
    r = want(get("/exposures?deployment_id=d1&limit=2&after=d1/A1"), 200)
    eq((keys(r), r.json["has_more"]), ([k for k in mine if k > ("d1", "A1")][:2], True), "filter + after + limit")


@check("R69")
def deployment_filter_unknown_or_foreign():
    build()
    want(get("/exposures?deployment_id=nope"), 404, "not_found")
    want(get("/exposures?deployment_id=d1-a", T1), 404, "not_found", "d1-a belongs to t2")
    want(get("/exposures?deployment_id=d1-a", T2), 200)
    want(scan("d2", {}), 200)
    r = want(get("/exposures?deployment_id=d2"), 200, note="a known deployment with nothing open")
    eq(r.json, {"exposures": [], "has_more": False}, "empty list, not 404")
