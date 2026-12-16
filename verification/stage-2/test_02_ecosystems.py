"""T2-T7: packages in ecosystems, the ecosystem field, record shapes, ordering, the exposures filter."""
from lib import *

BAD_ECOSYSTEMS = ["npm", "Plain", "WREN", "heron ", "", "crane\n", "plain,wren", 1, True, ["wren"], {"e": "wren"}]


@check("T3")
def ecosystem_values_other_than_the_four_are_422():
    releases("libz", "1.0.0")
    wrong = []
    for bad in BAD_ECOSYSTEMS + [None]:
        cases = [("release", post("/releases", {"ecosystem": bad, "package": "libz", "version": "9.9.9", "day": 0}, FEED)),
                 ("advisory", post("/advisories", {**adv_body("A1"), "ecosystem": bad}, FEED)),
                 ("scan entry", post("/deployments/d1/scans", {"day": 0, "packages": [{"ecosystem": bad, "package": "libz", "version": "1.0.0"}]}, SCAN)),
                 ("yank", post("/yanks", {"ecosystem": bad, "package": "libz", "version": "1.0.0", "day": 0}, FEED))]
        for label, r in cases:
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{label} with ecosystem {bad!r}: {r!r}")
    expect(not wrong, "\n      ".join(wrong[:15]))
    want(get("/advisories/A1"), 404, "not_found", "nothing was stored")


@check("T3", "T4")
def without_an_ecosystem_the_package_is_plain_and_records_say_so():
    eq(want(release("libz", "1.0.0"), 201).json, {"release": {"ecosystem": "plain", "package": "libz", "version": "1.0.0", "day": 0}}, "release")
    want(release("libz", "1.0.0", eco="plain"), 409, "already_released", "the same package as without the field")
    eq(want(advisory("A1", day=2), 201).json["advisory"], {"advisory_id": "A1", "ecosystem": "plain", "package": "libz", "ranges": [rng("1.0.0", "1.2.0")],
       "severity": 75, "likelihood": 120, "published_day": 2, "exploited_day": None}, "advisory")
    eq(want(scan("d1", {"libz": "1.0.0"}, day=4), 200).json["deployment"]["packages"], [{"ecosystem": "plain", "package": "libz", "version": "1.0.0"}], "deployment")
    eq(all_exposures(), [{"deployment_id": "d1", "advisory_id": "A1", "ecosystem": "plain", "package": "libz", "version": "1.0.0",
                          "opened_day": 4, "fix_by": 34, "exploited": False, "overdue": False}], "exposure")
    releases("libz", "1.2.0", day=4)
    eq(want(plan(7, 3), 201).json, {"plan": {"day": 7, "slots": 3, "upgrades": [{"deployment_id": "d1", "ecosystem": "plain", "package": "libz", "version": "1.2.0"}]}}, "plan")
    eq(want(yank("libz", "1.2.0", day=7), 200).json, {"yank": {"ecosystem": "plain", "package": "libz", "version": "1.2.0", "day": 7}}, "yank")


@check("T4")
def records_carry_each_ecosystem():
    eq(want(release("libz", "2.0", eco="heron"), 201).json, {"release": {"ecosystem": "heron", "package": "libz", "version": "2.0", "day": 0}}, "heron release")
    eq(want(advisory("A1", ranges=[rng(None, "3.0")], eco="heron", day=1), 201).json["advisory"]["ecosystem"], "heron", "advisory 201")
    eq(want(exploited("A1", day=2), 200).json["advisory"]["ecosystem"], "heron", "exploited 200")
    eq(want(get("/advisories/A1"), 200).json["advisory"]["ecosystem"], "heron", "GET advisory")
    want(scan("d1", {"heron/libz": "2.0"}, day=2), 200)
    eq(want(change("d1", day=2, criticality=1), 200).json["deployment"]["packages"], [{"ecosystem": "heron", "package": "libz", "version": "2.0"}], "change answer")
    eq(deployment("d1", T1)["packages"], [{"ecosystem": "heron", "package": "libz", "version": "2.0"}], "team read")


@check("T2")
def one_name_in_two_ecosystems_is_two_packages():
    want(release("libz", "1.0.0", eco="wren"), 201)
    want(release("libz", "1.0.0", eco="crane"), 201, note="not already_released: another package")
    want(release("libz", "1.0.0"), 201, note="nor in plain")
    want(scan("d1", {"heron/libz": "1.0.0"}), 409, "unknown_release", "libz has no release in heron")
    want(advisory("AW", ranges=[rng(None, None)], eco="wren"), 201)
    want(scan("d1", {"crane/libz": "1.0.0"}), 200)
    eq(all_exposures(), [], "a wren advisory does not touch crane libz")
    want(scan("d1", {"crane/libz": "1.0.0", "wren/libz": "1.0.0"}), 200, note="a deployment may run both")
    eq([(e["advisory_id"], e["ecosystem"]) for e in all_exposures()], [("AW", "wren")], "only wren is exposed")


@check("T2", "T22")
def a_yank_in_one_ecosystem_leaves_the_other():
    for e in ["wren", "crane"]:
        releases("libz", "1.0.0", "2.0.0", eco=e)
    want(yank("libz", "2.0.0", eco="wren"), 200)
    want(yank("libz", "2.0.0", eco="crane"), 200, note="not already_yanked: another package")
    want(yank("libz", "1.0.0", eco="heron"), 409, "unknown_release")


@check("T2", "R4", "R5")
def a_plan_never_crosses_ecosystems():
    releases("libz", "1.0.0", eco="wren")
    releases("libz", "1.0.0", "9.0.0", eco="crane")
    want(advisory("AW", ranges=[rng(None, "5.0.0")], eco="wren"), 201)
    want(scan("d1", {"wren/libz": "1.0.0", "crane/libz": "1.0.0"}), 200)
    eq(want(plan(1, 9), 201).json["plan"]["upgrades"], [], "the only newer release belongs to crane libz, which is not exposed")


@check("T5")
def packages_are_ordered_by_ecosystem_then_name():
    specs = [("wren", "a"), ("plain", "z"), ("heron", "lib10"), ("heron", "lib2"), ("crane", "zz"), ("heron", "lib-2"), ("plain", "0ad"), ("crane", "a"), ("wren", "0")]
    for e, p in specs:
        releases(p, "1.0.0", eco=e)
    r = want(scan("d1", {f"{e}/{p}": "1.0.0" for e, p in specs}), 200)
    eq([(x["ecosystem"], x["package"]) for x in r.json["deployment"]["packages"]], sorted(specs), "order in the scan answer")
    eq([(x["ecosystem"], x["package"]) for x in deployment("d1")["packages"]], sorted(specs), "order in GET")


@check("T7")
def the_same_ecosystem_and_package_twice_is_422():
    releases("libz", "1.0.0")
    releases("libz", "1.0.0", eco="heron")
    for label, pair in [("twice in heron", [{"ecosystem": "heron", "package": "libz", "version": "1.0.0"}, {"ecosystem": "heron", "package": "libz", "version": "1.0"}]),
                        ("plain, named and unnamed", [{"package": "libz", "version": "1.0.0"}, {"ecosystem": "plain", "package": "libz", "version": "1.0.0"}])]:
        want(post("/deployments/d1/scans", {"day": 0, "packages": pair}, SCAN), 422, "validation_failed", label)
    eq(deployment("d1")["last_scan_day"], None, "nothing stored")
    want(scan("d1", {"libz": "1.0.0", "heron/libz": "1.0.0"}), 200, note="the same name in two ecosystems is allowed")


def _fleet_of_exposures():
    for i, e in enumerate(["plain", "wren", "heron", "crane"]):
        releases("libz", "1.0.0", eco=e)
        want(advisory(f"A-{e}", ranges=[rng(None, None)], eco=e), 201)
    for d in ["d1", "d2", "d3"]:
        want(scan(d, {f"{e}/libz": "1.0.0" for e in ["plain", "wren", "heron", "crane"]}), 200)


@check("T6")
def the_ecosystem_filter():
    _fleet_of_exposures()
    for e in ["plain", "wren", "heron", "crane"]:
        r = want(get(f"/exposures?ecosystem={e}"), 200)
        eq([(x["deployment_id"], x["advisory_id"]) for x in r.json["exposures"]], [(d, f"A-{e}") for d in ["d1", "d2", "d3"]], f"ops, {e}")
        r = want(get(f"/exposures?ecosystem={e}", T2), 200)
        eq([(x["deployment_id"], x["advisory_id"]) for x in r.json["exposures"]], [("d3", f"A-{e}")], f"team t2, {e}")
    eq(len(all_exposures()), 12, "without the parameter: all of them")


@check("T6", "R72")
def the_filter_with_limit_after_has_more_and_deployment_id():
    _fleet_of_exposures()
    r = want(get("/exposures?ecosystem=heron&limit=2"), 200)
    eq(([x["deployment_id"] for x in r.json["exposures"]], r.json["has_more"]), (["d1", "d2"], True), "first page")
    r = want(get("/exposures?ecosystem=heron&limit=2&after=d2/A-heron"), 200)
    eq(([x["deployment_id"] for x in r.json["exposures"]], r.json["has_more"]), (["d3"], False), "last page")
    r = want(get("/exposures?ecosystem=heron&limit=1&after=d3/A-heron"), 200)
    eq((r.json["exposures"], r.json["has_more"]), ([], False), "other ecosystems' rows sort after it and do not count")
    r = want(get("/exposures?ecosystem=wren&deployment_id=d2"), 200)
    eq([(x["deployment_id"], x["ecosystem"]) for x in r.json["exposures"]], [("d2", "wren")], "with deployment_id")


@check("T6")
def a_bad_ecosystem_parameter_is_422_before_the_deployment_404():
    wrong = []
    for bad in ["npm", "Heron", "", "heron%20", "heron%0A", "plain,wren"]:
        for tok, path in [(OPS, f"/exposures?ecosystem={bad}"), (OPS, f"/exposures?deployment_id=ghost&ecosystem={bad}"), (T1, f"/exposures?ecosystem={bad}&deployment_id=d3")]:
            r = get(path, tok)
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{path} as {tok}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))
    want(get("/exposures?deployment_id=ghost&ecosystem=wren"), 404, "not_found", "a valid ecosystem, an unknown deployment")
    want(get("/exposures?ecosystem=npm", FEED), 403, "forbidden", "permission first")
    want(request("GET", "/exposures?ecosystem=npm"), 401, "unauthenticated", "token first")


@check("T3", "R33")
def ecosystem_is_not_a_field_of_other_bodies():
    wrong = []
    for path, body, tok in [("/plans", {"day": 0, "slots": 1, "ecosystem": "wren"}, OPS),
                            ("/deployments/d1/changes", {"day": 0, "criticality": 2, "ecosystem": "wren"}, OPS),
                            ("/deployments/d1/scans", {"day": 0, "packages": [], "ecosystem": "wren"}, SCAN),
                            ("/freezes", {"deployment_id": "d1", "from": 1, "until": 2, "day": 0, "ecosystem": "wren"}, OPS),
                            ("/advisories", {**adv_body("A1", ranges=[{"introduced": None, "fixed": None, "ecosystem": "wren"}])}, FEED)]:
        r = post(path, body, tok)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{path} {body}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))
