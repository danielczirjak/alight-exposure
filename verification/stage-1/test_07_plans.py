"""§1.3, §1.4, §10: what a plan may and must contain, whatever the planner."""
import random

from lib import *
from model import Model


def ups(r):
    return r.json["plan"]["upgrades"]


@check("R73", "R7")
def spec_example():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    eq(want(plan(7, 12), 201).json,
       {"plan": {"day": 7, "slots": 12, "upgrades": [{"deployment_id": "d1", "package": "libz", "version": "1.2.0"}]}},
       "§10 example: exactly one closing upgrade exists, and only one version closes it")


@check("R73", "R6")
def zero_slots():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    eq(want(plan(7, 0), 201).json, {"plan": {"day": 7, "slots": 0, "upgrades": []}}, "slots 0")


@check("R74")
def one_plan_per_day():
    want(plan(7, 1), 201)
    want(plan(7, 1), 409, "already_planned")
    want(plan(7, 999), 409, "already_planned", "different slots")
    want(plan(8, 1), 201)


@check("R3", "R22")
def only_deployments_in_window():
    reset(fleet([dep("d1", windows=[3]), dep("d2", windows=[0, 5])]))
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    want(scan("d2", {"libz": "1.0.0"}), 200)
    for day in range(7, 29):
        got = sorted(u["deployment_id"] for u in ups(want(plan(day, 10), 201)))
        wanted = sorted(d for d, w in [("d1", [3]), ("d2", [0, 5])] if day % 7 in w)
        eq(got, wanted, f"day {day} (mod 7 = {day % 7})")


@check("R3", "R62")
def windows_are_those_after_a_change():
    reset(fleet([dep("d1", windows=[3])]))
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    want(change("d1", day=9, windows=[4]), 200)
    eq(ups(want(plan(10, 5), 201)), [], "day 10 = weekday 3: no longer a window")
    eq(len(ups(want(plan(11, 5), 201))), 1, "day 11 = weekday 4: the new window")


@check("R4", "R7")
def only_packages_the_deployment_runs():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    want(scan("d1", {}, day=1), 200)
    eq(ups(want(plan(2, 10), 201)), [], "package was removed by the latest scan")


@check("R5")
def never_a_downgrade():
    releases("libz", "1.0.0", "2.0.0")
    want(advisory("A1", ranges=[rng("2.0.0", None)]), 201)
    want(scan("d1", {"libz": "2.0.0"}), 200)
    eq(ups(want(plan(1, 10), 201)), [], "the only version outside the range is older: nothing is allowed")


@check("R5")
def never_an_unreleased_version():
    releases("libz", "1.0.0", "1.1.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    for u in ups(want(plan(1, 10), 201)):
        expect(u["version"] == "1.1.0", f"the fix 1.2.0 is not released; plan says {u}")


@check("R6")
def one_upgrade_per_deployment_and_package():
    releases("libz", "1.0.0", "1.2.0", "2.5.0")
    want(advisory("A1"), 201)
    want(advisory("A2", ranges=[rng("0.1.0", "2.0.0")]), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    u = ups(want(plan(1, 10), 201))
    eq(len(u), 1, "two advisories, one (deployment, package): one upgrade")


@check("R6", "R7")
def slots_are_filled_up_to_the_cap():
    reset(fleet([dep(f"d{i:02}") for i in range(12)]))
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    for i in range(12):
        want(scan(f"d{i:02}", {"libz": "1.0.0"}), 200)
    for day, slots, wanted in [(1, 5, 5), (2, 11, 11), (3, 12, 12), (4, 13, 12), (5, 1000, 12), (6, 1, 1)]:
        eq(len(ups(want(plan(day, slots), 201))), wanted, f"12 closable pairs, slots={slots}")


@check("R7", "R75")
def closing_needs_only_one_of_several_advisories():
    # no release is outside both ranges, but one is outside A2's: that upgrade closes an exposure
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1", ranges=[rng("1.0.0", None)]), 201)
    want(advisory("A2", ranges=[rng("1.0.0", "1.2.0")]), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    eq(ups(want(plan(1, 10), 201)), [{"deployment_id": "d1", "package": "libz", "version": "1.2.0"}],
       "1.2.0 closes A2 although A1 stays open: rule 4 requires it")


@check("R7", "R75", "R25")
def closing_version_between_two_ranges():
    releases("libz", "1.0.0", "1.5.0", "2.5.0")
    want(advisory("A1", ranges=[rng("1.0.0", "1.5.0"), rng("2.0.0", None)]), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    eq(ups(want(plan(1, 10), 201)), [{"deployment_id": "d1", "package": "libz", "version": "1.5.0"}],
       "1.5.0 is the only release outside both ranges")


@check("R76", "R1")
def a_plan_changes_nothing():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=1), 200)
    before = (deployment("d1"), all_exposures(), want(get("/advisories/A1"), 200).json)
    s = summary()
    want(plan(1, 10), 201)
    eq((deployment("d1"), all_exposures(), want(get("/advisories/A1"), 200).json), before, "state after a plan")
    eq(summary(), s, "summary after a plan on the same day")


@check("R3", "R4", "R5", "R6", "R7", "R73", "R75")
def random_worlds_obey_rules_3_and_4():
    wrong, plans = [], 0
    for seed in range(12):
        r = random.Random(seed)
        m = Model()
        deps = [dep(f"d{i}", r.choice(["t1", "t2"]), r.randint(1, 5), r.sample(range(7), r.randint(1, 4))) for i in range(12)]
        m.load_reset(fleet(deps))
        reset(fleet(deps))

        def both(method, path, body, tok):
            resp = request(method, path, body, token=tok, key=newkey())
            expect(resp.status in (200, 201), f"setup {path}: {resp!r}")
            st, _ = m.handle(method, path, tok, newkey(), json_bytes(body))
            expect(st == resp.status, f"model disagrees on setup {path}")

        pkgs = ["p0", "p1", "p2", "p3"]
        rel = {p: [] for p in pkgs}
        day, na = 0, 0
        for p in pkgs:
            for _ in range(r.randint(2, 6)):
                v = f"{r.randint(0, 3)}.{r.choice([0, 1, 2, 9, 10])}.{r.choice([0, 3, 11])}"
                if v not in rel[p]:
                    rel[p].append(v)
                    both("POST", "/releases", {"package": p, "version": v, "day": day}, FEED)
        for rnd in range(14):
            for _ in range(3):
                p = r.choice(pkgs)
                ranges = []
                for _ in range(r.randint(1, 3)):
                    a, b = sorted(r.sample(rel[p] + ["0.0.1", "4.0.0"], 2), key=lambda s: tuple(map(int, s.split("."))))
                    ranges.append(rng(r.choice([a, a, None]), r.choice([b, b, None])))
                both("POST", "/advisories", adv_body(f"A{na}", p, ranges, r.randint(0, 100), 100, day), FEED)
                na += 1
            for _ in range(5):
                chosen = r.sample(pkgs, r.randint(0, 4))
                both("POST", f"/deployments/d{r.randrange(12)}/scans",
                     {"day": day, "packages": [{"package": p, "version": r.choice(rel[p])} for p in chosen]}, SCAN)
            both("POST", f"/deployments/d{r.randrange(12)}/changes", {"day": day, "windows": r.sample(range(7), r.randint(1, 5))}, OPS)
            slots = r.choice([0, 1, 2, 3, 5, 8, 40, 1000])
            resp = want(plan(day, slots), 201)
            plans += 1
            p_ = resp.json["plan"]
            if (p_["day"], p_["slots"]) != (day, slots):
                wrong.append(f"seed {seed} day {day}: plan echoes {p_['day']}/{p_['slots']}")
            for problem in m.plan_problems(day, slots, p_["upgrades"]):
                wrong.append(f"seed {seed} day {day} slots {slots}: {problem}")
            m.day = max(m.day, day)
            day += r.choice([1, 1, 2, 3, 11])
    expect(not wrong, f"{len(wrong)} violations over {plans} plans, first ten:\n      " + "\n      ".join(wrong[:10]))


def json_bytes(obj):
    import json
    return json.dumps(obj).encode()
