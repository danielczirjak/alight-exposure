"""§3, §6-§9, §11: days, releases, advisories, scans, changes, exposures, fix-by, summary."""
from lib import *


def one(did="d1", aid="A1"):
    hits = [e for e in all_exposures() if (e["deployment_id"], e["advisory_id"]) == (did, aid)]
    return hits[0] if hits else None


@check("R47")
def release_shape():
    eq(want(release("libz", "1.2.0", day=0), 201).json,
       {"release": {"package": "libz", "version": "1.2.0", "day": 0}}, "§6 example")
    eq(want(release("other-pkg", "0.0.1", day=17), 201).json,
       {"release": {"package": "other-pkg", "version": "0.0.1", "day": 17}}, "second input")


@check("R48")
def re_release_is_refused_per_package_and_version():
    releases("libz", "1.2.0")
    want(release("libz", "1.2.0"), 409, "already_released")
    want(release("libz", "1.2.0", day=30), 409, "already_released", "a later day does not help")
    want(release("libz", "1.2.1"), 201)
    want(release("liby", "1.2.0"), 201, note="same version of another package")


@check("R20", "R19")
def stale_and_equal_days():
    releases("libz", "1.0.0", day=20)
    want(release("libz", "1.0.1", day=19), 409, "stale_time")
    want(release("libz", "1.0.1", day=0), 409, "stale_time")
    want(release("libz", "1.0.1", day=20), 201, note="an equal day is fine; the stale attempts changed nothing")


@check("R21")
def refused_requests_never_raise_the_day():
    releases("libz", "1.0.0", day=5)
    want(advisory("A1", day=5), 201)
    want(exploited("A1", day=5), 200)
    want(plan(5, 1), 201)
    want(release("libz", "1.0.0", day=900), 409, "already_released")
    want(advisory("A1", day=900), 409, "already_exists")
    want(exploited("A1", day=900), 409, "already_exploited")
    want(scan("d1", {"libz": "6.6.6"}, day=900), 409, "unknown_release")
    want(rotate(FEED, day=900, role="feed"), 409, "token_taken")
    want(rotate("n1", day=900, team_id="ghost"), 404, "not_found")
    want(release("libz", "bad", day=900), 422, "validation_failed")
    want(plan(900, 5000), 422, "validation_failed")
    want(plan(900, 1, token=FEED), 403, "forbidden")
    want(scan("ghost", {}, day=900), 404, "not_found")
    eq(summary()["day"], 5, "highest accepted day")
    want(release("libz", "1.0.1", day=5), 201)


@check("R21", "R78")
def every_accepted_operation_raises_the_day():
    steps = [("release", lambda d: release("libz", "1.0.0", day=d)),
             ("advisory", lambda d: advisory("A1", day=d)),
             ("exploited", lambda d: exploited("A1", day=d)),
             ("scan", lambda d: scan("d1", {"libz": "1.0.0"}, day=d)),
             ("change", lambda d: change("d1", day=d, criticality=4)),
             ("token", lambda d: rotate("n1", day=d, team_id="t2")),
             ("plan", lambda d: plan(d, 0))]
    for i, (name, f) in enumerate(steps):
        d = 10 * (i + 1)
        r = f(d)
        expect(r.status in (200, 201), f"{name} at day {d}: {r!r}")
        eq(summary()["day"], d, f"summary day after accepted {name}")
        want(release("probe", f"0.0.{i}", day=d - 1), 409, "stale_time", f"{d - 1} is stale after {name} at {d}")


@check("R52", "R50", "R55")
def advisory_shape_and_get():
    want_body = {"advisory": {"advisory_id": "A1", "package": "libz", "ranges": [rng("1.0.0", "1.2.0")],
                              "severity": 75, "likelihood": 120, "published_day": 3, "exploited_day": None}}
    eq(want(advisory("A1", day=3), 201).json, want_body, "§7 example, package never released")
    eq(want(get("/advisories/A1"), 200).json, want_body, "GET /advisories/A1")
    r2 = [rng(None, "0.5.0"), rng("3.0.0", None)]
    b2 = {"advisory": {"advisory_id": "B:2", "package": "q", "ranges": r2, "severity": 0, "likelihood": 1000,
                       "published_day": 8, "exploited_day": None}}
    eq(want(advisory("B:2", "q", r2, 0, 1000, 8), 201).json, b2, "open-ended ranges echoed with nulls")


@check("R51")
def known_advisory_id():
    want(advisory("A1"), 201)
    want(advisory("A1"), 409, "already_exists")
    want(advisory("A1", package="other", severity=1, day=4), 409, "already_exists", "different content, same id")
    eq(want(get("/advisories/A1"), 200).json["advisory"]["package"], "libz", "refused publish changed nothing")


@check("R54", "R55")
def exploited_flag():
    want(advisory("A1", day=3), 201)
    body = {"advisory": {"advisory_id": "A1", "package": "libz", "ranges": [rng("1.0.0", "1.2.0")],
                         "severity": 75, "likelihood": 120, "published_day": 3, "exploited_day": 9}}
    eq(want(exploited("A1", day=9), 200).json, body, "flag response")
    eq(want(get("/advisories/A1"), 200).json, body, "flag persisted")
    want(exploited("A1", day=12), 409, "already_exploited")
    eq(want(get("/advisories/A1"), 200).json, body, "second flag changed nothing")
    want(exploited("nope", day=12), 404, "not_found")


@check("R56", "R60", "R1")
def scan_shape_and_replacement():
    releases("libz", "1.0.0", "2.0.0")
    releases("a-lib", "0.1.0")
    releases("0ad", "5.0.0")
    eq(want(get("/deployments/d1"), 200).json,
       {"deployment": {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6],
                       "packages": [], "last_scan_day": None}}, "before the first scan")
    r = want(scan("d1", {"libz": "1.0.0", "a-lib": "0.1.0", "0ad": "5.0.0"}, day=4), 200)
    full = {"deployment": {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6],
                           "packages": [{"package": "0ad", "version": "5.0.0"}, {"package": "a-lib", "version": "0.1.0"},
                                        {"package": "libz", "version": "1.0.0"}], "last_scan_day": 4}}
    eq(r.json, full, "scan response, packages in package order")
    eq(want(get("/deployments/d1", T1), 200).json, full, "team read")
    r = want(scan("d1", {"libz": "2.0.0"}, day=6), 200)
    eq(r.json["deployment"]["packages"], [{"package": "libz", "version": "2.0.0"}], "list replaces everything")
    r = want(scan("d1", {}, day=8), 200)
    eq((r.json["deployment"]["packages"], r.json["deployment"]["last_scan_day"]), ([], 8), "empty list = runs nothing")


@check("R29", "R60")
def packages_in_character_order():
    names = ["lib10", "lib2", "lib-2", "lib", "9z", "a", "a-", "a0", "a-0"]
    for n in names:
        releases(n, "1.0.0")
    r = want(scan("d1", {n: "1.0.0" for n in names}), 200)
    eq([p["package"] for p in r.json["deployment"]["packages"]], sorted(names), "package order")


@check("R58")
def unknown_release_changes_nothing():
    releases("libz", "1.0.0", "1.1.0")
    want(advisory("A1", day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    before = (deployment("d1"), all_exposures(), summary())
    want(scan("d1", {"libz": "1.3.0"}, day=9), 409, "unknown_release", "unreleased version")
    want(scan("d1", {"ghost": "1.0.0"}, day=9), 409, "unknown_release", "unreleased package")
    releases("liby", "1.0.0", day=4)
    want(scan("d1", {"liby": "1.0.0", "libz": "9.9.9"}, day=9), 409, "unknown_release", "one good, one bad entry")
    eq((deployment("d1"), all_exposures(), summary()), before, "nothing changed")


@check("R61", "R62", "R1")
def changes_apply_to_the_record():
    releases("libz", "1.0.0")
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    base = {"deployment_id": "d1", "team_id": "t1", "packages": [{"package": "libz", "version": "1.0.0"}], "last_scan_day": 4}
    eq(want(change("d1", day=20, criticality=5, windows=[1, 4]), 200).json,
       {"deployment": {**base, "criticality": 5, "windows": [1, 4]}}, "both fields")
    eq(want(change("d1", day=21, criticality=2), 200).json,
       {"deployment": {**base, "criticality": 2, "windows": [1, 4]}}, "criticality only keeps windows")
    eq(want(change("d1", day=21, windows=[6]), 200).json,
       {"deployment": {**base, "criticality": 2, "windows": [6]}}, "windows only keeps criticality")
    eq(deployment("d1"), {**base, "criticality": 2, "windows": [6]}, "GET shows the change; last_scan_day untouched")


# ---------------------------------------------------------------- exposures

@check("R2", "R25", "R24", "R53", "R59")
def range_membership_table():
    cases = [  # ranges, running version, exposed?
        ([rng("1.0.0", "1.2.0")], "0.9.9", False), ([rng("1.0.0", "1.2.0")], "1.0.0", True),
        ([rng("1.0.0", "1.2.0")], "1.1.999999999", True), ([rng("1.0.0", "1.2.0")], "1.2.0", False),
        ([rng("1.0.0", "1.2.0")], "1.2.1", False),
        ([rng(None, "1.10.0")], "1.9.0", True), ([rng(None, "1.9.0")], "1.10.0", False),
        ([rng("1.9.0", None)], "1.10.0", True), ([rng("1.10.0", None)], "1.9.0", False),
        ([rng("2.0.0", None)], "10.0.0", True), ([rng(None, "0.0.10")], "0.0.9", True),
        ([rng(None, None)], "0.0.0", True), ([rng(None, "0.0.0")], "0.0.0", False),
        ([rng(None, "1.0.0"), rng("3.0.0", "4.0.0")], "2.0.0", False),
        ([rng(None, "1.0.0"), rng("3.0.0", "4.0.0")], "3.5.0", True),
        ([rng("1.0.0", "3.0.0"), rng("2.0.0", "4.0.0")], "2.5.0", True),
    ]
    wrong = []
    for via in ["scan", "publication"]:
        for ranges, v, exposed in cases:
            reset()
            releases("libz", v)
            if via == "scan":
                want(advisory("A1", ranges=ranges, day=2), 201)
                want(scan("d1", {"libz": v}, day=4), 200)
            else:
                want(scan("d1", {"libz": v}, day=2), 200)
                want(advisory("A1", ranges=ranges, day=4), 201)
            got = one()
            if bool(got) != exposed or (got and got["opened_day"] != 4):
                wrong.append(f"via {via}: {ranges} running {v}: expected {'open since day 4' if exposed else 'not exposed'}, got {got}")
    expect(not wrong, "\n      ".join(wrong))


@check("R53")
def publication_opens_on_every_running_deployment():
    releases("libz", "1.0.0", "1.2.0")
    releases("liby", "1.0.0")
    want(scan("d1", {"libz": "1.0.0"}), 200)
    want(scan("d2", {"libz": "1.2.0", "liby": "1.0.0"}), 200)
    want(scan("d3", {"libz": "1.0.0"}), 200)
    want(advisory("A1", day=11), 201)
    eq([(e["deployment_id"], e["opened_day"]) for e in all_exposures()], [("d1", 11), ("d3", 11)],
       "only deployments running libz inside the range, opened on the publication day")


@check("R63", "R68")
def exposure_shape():
    releases("libz", "1.0.0")
    want(advisory("A1", severity=75, day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    eq(want(get("/exposures"), 200).json,
       {"exposures": [{"deployment_id": "d1", "advisory_id": "A1", "package": "libz", "version": "1.0.0",
                       "opened_day": 4, "fix_by": 34, "exploited": False, "overdue": False}], "has_more": False},
       "§9 example")


@check("R64")
def fix_by_for_every_severity():
    releases("libz", "1.0.0")
    want(scan("d1", {"libz": "1.0.0"}), 200)
    for s in range(101):
        want(advisory(f"S{s:03}", severity=s, day=13), 201)
    got = {e["advisory_id"]: e["fix_by"] for e in all_exposures()}
    wanted = {f"S{s:03}": 13 + (7 if s >= 90 else 30 if s >= 70 else 90 if s >= 40 else 180) for s in range(101)}
    wrong = {k: (got.get(k), v) for k, v in wanted.items() if got.get(k) != v}
    expect(not wrong, f"fix_by (got, expected) wrong for {dict(list(wrong.items())[:10])}")


@check("R66", "R78")
def overdue_boundary():
    releases("libz", "1.0.0")
    want(advisory("A1", severity=95, day=3), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=3), 200)
    releases("tick", "0.0.1", day=10)
    eq((one()["fix_by"], one()["overdue"]), (10, False), "highest day = fix_by is not overdue")
    eq(summary()["overdue"], 0, "summary at fix_by")
    releases("tick", "0.0.2", day=11)
    eq(one()["overdue"], True, "highest day = fix_by + 1 is overdue")
    eq(summary()["overdue"], 1, "summary at fix_by + 1")


@check("R65", "R78")
def exploited_field():
    releases("libz", "1.0.0")
    want(advisory("A1", day=3), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=3), 200)
    eq(one()["exploited"], False, "before the flag")
    want(exploited("A1", day=5), 200)
    eq(one()["exploited"], True, "after the flag")
    eq(summary()["exploited_open"], 1, "summary")
    want(scan("d2", {"libz": "1.0.0"}, day=6), 200)
    eq(one("d2")["exploited"], True, "an exposure opened after the flag is exploited")


@check("R8", "R59")
def rescan_to_another_affected_version_keeps_the_exposure():
    releases("libz", "1.0.0", "1.1.0", "1.0.5")
    want(advisory("A1", day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    want(scan("d1", {"libz": "1.1.0"}, day=40), 200)
    eq((one()["opened_day"], one()["fix_by"], one()["version"], one()["overdue"]), (4, 34, "1.1.0", True),
       "upgrade inside the range: same exposure, new version (I5)")
    want(scan("d1", {"libz": "1.0.5"}, day=41), 200)
    eq((one()["opened_day"], one()["fix_by"], one()["version"]), (4, 34, "1.0.5"), "downgrade inside the range")
    want(scan("d1", {"libz": "1.0.5"}, day=42), 200)
    eq((one()["opened_day"], one()["fix_by"]), (4, 34), "identical rescan")


@check("R8", "R62")
def changes_and_flags_do_not_move_fix_by():
    releases("libz", "1.0.0")
    releases("liby", "1.0.0")
    want(advisory("A1", day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    want(change("d1", day=12, criticality=5, windows=[2]), 200)
    want(exploited("A1", day=15), 200)
    want(advisory("A2", "liby", day=16), 201)
    want(scan("d1", {"libz": "1.0.0", "liby": "1.0.0"}, day=20), 200)
    want(plan(21, 10), 201)
    want(rotate("n1", day=25, role="scanner"), 200)
    eq((one()["opened_day"], one()["fix_by"]), (4, 34), "A1 keeps its fix_by")
    eq((one("d1", "A2")["opened_day"], one("d1", "A2")["fix_by"]), (20, 50), "A2 opened by the day-20 scan")


@check("R67")
def close_then_hold_again_is_a_new_exposure():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1", day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    want(scan("d1", {"libz": "1.2.0"}, day=9), 200)
    eq(one(), None, "closed by the fixed version")
    want(scan("d1", {"libz": "1.0.0"}, day=15), 200)
    eq((one()["opened_day"], one()["fix_by"]), (15, 45), "reopened as new")
    want(scan("d1", {}, day=16), 200)
    eq(one(), None, "closed by removing the package")
    want(scan("d1", {"libz": "1.0.0"}, day=23), 200)
    eq((one()["opened_day"], one()["fix_by"]), (23, 53), "reopened as new again")


@check("R10", "R64", "R78")
def huge_days_stay_exact():
    d = 9007199254740993      # 2**53 + 1: a double cannot hold it
    releases("libz", "1.0.0")
    want(scan("d1", {"libz": "1.0.0"}), 200)
    eq(want(advisory("A1", severity=95, day=d), 201).json["advisory"]["published_day"], d, "published_day")
    eq((one()["opened_day"], one()["fix_by"]), (d, d + 7), "opened_day and fix_by exact")
    eq(summary()["day"], d, "summary day exact")
    want(release("tick", "0.0.1", day=d - 1), 409, "stale_time", "d-1 is stale: days are compared exactly")


@check("R10", "R19")
def days_beyond_64_bits():
    d = 2 ** 70 + 1
    eq(want(release("libz", "1.0.0", day=d), 201).json["release"]["day"], d, "day is any integer >= 0")
    want(release("libz", "1.0.1", day=d - 1), 409, "stale_time")
    eq(summary()["day"], d, "summary day")


# ---------------------------------------------------------------- summary and weights

@check("R77", "R78")
def weights_step_by_step():
    reset(fleet([dep("d1", crit=3)]))
    releases("libz", "1.0.0")
    want(advisory("A1", severity=75, day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    eq(summary(), {"day": 4, "open_exposures": 1, "overdue": 0, "exploited_open": 0, "risk": 225}, "3 x 75")
    want(exploited("A1", day=9), 200)
    eq(summary(), {"day": 9, "open_exposures": 1, "overdue": 0, "exploited_open": 1, "risk": 2250}, "x10 on the flag day itself")
    want(change("d1", day=20, criticality=5), 200)
    eq(summary()["risk"], 3750, "criticality of the day: 5 x 75 x 10")
    releases("tick", "0.0.1", day=34)
    eq(summary()["risk"], 3750, "on fix_by itself: not yet x5")
    releases("tick", "0.0.2", day=35)
    eq(summary(), {"day": 35, "open_exposures": 1, "overdue": 1, "exploited_open": 1, "risk": 18750}, "x5 the day after fix_by")


@check("R77", "R78")
def summary_sums_unlike_exposures():
    releases("libz", "1.0.0")
    releases("liby", "2.0.0")
    want(advisory("A1", severity=100, day=0), 201)          # fix_by 7 where opened on day 0
    want(advisory("A2", "liby", [rng(None, None)], severity=40, day=0), 201)
    want(advisory("A3", "liby", [rng(None, None)], severity=0, day=0), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=0), 200)          # crit 3, sev 100
    want(scan("d2", {"liby": "2.0.0"}, day=1), 200)          # crit 2, sev 40 and sev 0
    want(scan("d3", {"libz": "1.0.0", "liby": "2.0.0"}, day=8), 200)   # crit 5: 100, 40, 0
    want(exploited("A2", day=8), 200)
    eq(summary(), {"day": 8, "open_exposures": 6, "overdue": 1, "exploited_open": 2,
                   "risk": 3 * 100 * 5 + 2 * 40 * 10 + 0 + 5 * 100 + 5 * 40 * 10 + 0}, "six unlike exposures")
