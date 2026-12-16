"""T19, T20: slots. Upgrades of one wren, heron or crane package to the same version share a slot; plain ones do not."""
import json
import random

from lib import *
from model2 import Model, slots_taken


def ups(day, slots):
    return want(plan(day, slots), 201).json["plan"]["upgrades"]


def _world(n, eco, versions=("1.0.0", "2.0.0"), ranges=None):
    ids = [f"d{i:02}" for i in range(n)]
    reset(fleet([dep(d) for d in ids]))
    releases("libz", *versions, eco=eco)
    want(advisory("A1", ranges=ranges or [rng(None, "2.0.0")], eco=eco), 201)
    for d in ids:
        want(scan(d, {f"{eco}/libz": versions[0]}), 200)
    return ids


@check("T19")
def upgrades_of_one_non_plain_release_share_one_slot():
    for eco in ["wren", "heron", "crane"]:
        ids = _world(12, eco)
        eq(sorted(u["deployment_id"] for u in ups(1, 1)), ids, f"{eco}: 12 deployments to one release fit in slots=1, and rule 4 has nothing left")


@check("T19", "T20")
def plain_upgrades_take_a_slot_each():
    _world(12, "plain")
    for day, slots, n in [(1, 1, 1), (2, 5, 5), (3, 11, 11), (4, 12, 12), (5, 1000, 12)]:
        eq(len(ups(day, slots)), n, f"12 closable plain upgrades, slots={slots}")


@check("T19")
def zero_slots_takes_nothing():
    for eco in ["plain", "wren", "heron", "crane"]:
        _world(3, eco)
        eq(ups(1, 0), [], f"{eco}: slots=0")


@check("T19")
def the_specs_example():
    reset(fleet([dep(f"d{i}") for i in range(1, 6)]))
    releases("libz", "1.0", "2.0", "2.1", eco="heron")
    releases("libz", "1.0", "2.0", eco="crane")
    want(advisory("H1", ranges=[rng(None, "2.0")], eco="heron"), 201)
    want(advisory("C1", ranges=[rng(None, "2.0")], eco="crane"), 201)
    for d in ["d1", "d2", "d3"]:
        want(scan(d, {"heron/libz": "1.0"}), 200)
    want(scan("d5", {"crane/libz": "1.0"}), 200)
    u = ups(1, 1000)
    problems = []
    for x in u:
        if x["ecosystem"] == "heron" and x["version"] not in ("2.0", "2.1") or x["ecosystem"] == "crane" and x["version"] != "2.0":
            problems.append(x)
    expect(not problems, f"unexpected targets {problems}")
    eq(slots_taken([{"deployment_id": d, "ecosystem": "heron", "package": "libz", "version": "2.0"} for d in ["d1", "d2", "d3"]]
                   + [{"deployment_id": "d4", "ecosystem": "heron", "package": "libz", "version": "2.1"},
                      {"deployment_id": "d5", "ecosystem": "crane", "package": "libz", "version": "2.0"}]), 3, "the spec's count: three slots")
    expect(slots_taken(u) <= 3, f"plan takes {slots_taken(u)} slots: {u}")


@check("T19")
def different_releases_of_one_package_are_different_slots():
    reset(fleet([dep("d1"), dep("d2")]))
    releases("libz", "1.0", "2.0", "3.0", eco="heron")
    want(advisory("A1", ranges=[rng(None, "2.0")], eco="heron"), 201)
    want(advisory("A2", ranges=[rng("2.5", "3.0"), rng(None, "1.5")], eco="heron"), 201)
    want(scan("d1", {"heron/libz": "1.0"}), 200)
    releases("libz", "2.7", eco="heron")
    want(scan("d2", {"heron/libz": "2.7"}), 200)          # only 3.0 closes A2 for d2
    u = ups(1, 1)
    eq(slots_taken(u), 1, "slots=1")
    expect(len(u) >= 1, "one closable slot exists, so the plan cannot be empty")


@check("T19")
def packages_of_the_same_name_in_two_ecosystems_are_different_slots():
    reset(fleet([dep("d1"), dep("d2")]))
    for eco, d in [("wren", "d1"), ("crane", "d2")]:
        releases("libz", "1.0.0", "2.0.0", eco=eco)
        want(advisory(f"A-{eco}", ranges=[rng(None, "2.0.0")], eco=eco), 201)
        want(scan(d, {f"{eco}/libz": "1.0.0"}), 200)
    eq(len(ups(1, 1)), 1, "slots=1: only one of them fits")
    eq(len(ups(2, 2)), 2, "slots=2: both")


@check("T19", "R6")
def at_most_one_upgrade_per_deployment_and_package():
    reset(fleet([dep("d1")]))
    releases("libz", "1.0", "2.0", "3.0", eco="heron")
    want(advisory("A1", ranges=[rng(None, "2.0")], eco="heron"), 201)
    want(advisory("A2", ranges=[rng(None, "3.0")], eco="heron"), 201)
    want(scan("d1", {"heron/libz": "1.0"}), 200)
    eq(len(ups(1, 1000)), 1, "two advisories on one package of one deployment: one upgrade")


@check("T20")
def a_free_upgrade_that_closes_is_required_while_slots_remain():
    # five deployments to one release take one slot together; with slots=2 the plan is short of its slots, so all five must be in
    ids = _world(5, "heron")
    eq(sorted(u["deployment_id"] for u in ups(1, 2)), ids, "fewer than slots slots are used, so no closing upgrade may be left out")


@check("T20")
def a_second_package_is_required_when_a_slot_is_free():
    reset(fleet([dep("d1"), dep("d2"), dep("d3")]))
    for name in ["liba", "libb", "libc"]:
        releases(name, "1.0.0", "2.0.0", eco="wren")
        want(advisory(f"A-{name}", package=name, ranges=[rng(None, "2.0.0")], eco="wren"), 201)
    for d, name in zip(["d1", "d2", "d3"], ["liba", "libb", "libc"]):
        want(scan(d, {f"wren/{name}": "1.0.0"}), 200)
    for day, slots, n in [(1, 1, 1), (2, 2, 2), (3, 3, 3), (4, 4, 3)]:
        eq(len(ups(day, slots)), n, f"three packages that each need their own slot, slots={slots}")


@check("T19", "T20", "T22", "T24", "R3", "R4", "R5", "R6", "R73")
def random_worlds_obey_rules_3_and_4_in_slots():
    wrong, plans = [], 0
    pools = {"plain": ["1.0.0", "1.2.0", "1.9.0", "1.10.0", "2.0.0", "3.0.0"],
             "wren": ["1.0.0-rc.1", "1.0.0", "1.2.0-beta", "1.2.0", "2.0.0-0", "2.0.0"],
             "heron": ["1.0.dev0", "1.0", "1.2rc1", "1.2", "1.2.post1", "2.0"],
             "crane": ["1.0~rc1", "1.0", "1.0-2", "1.2", "1:0.5", "1:2"]}
    for seed in range(14):
        r = random.Random(seed)
        m = Model()
        deps = [dep(f"d{i}", r.choice(["t1", "t2"]), r.randint(1, 5), r.sample(range(7), r.randint(2, 7))) for i in range(12)]
        m.load_reset(fleet(deps))
        reset(fleet(deps))

        def both(path, body, tok, statuses=(200, 201)):
            k = newkey()
            resp = request("POST", path, body, token=tok, key=k)
            expect(resp.status in statuses, f"setup {path} {body}: {resp!r}")
            st, _ = m.handle("POST", path, tok, k, json.dumps(body).encode())
            expect(st == resp.status, f"model says {st}, service {resp!r} for {path} {body}")

        pkgs = [(e, "p0") for e in pools] + [("heron", "p1"), ("wren", "p1")]
        for e, p in pkgs:
            for v in pools[e]:
                both("/releases", {"ecosystem": e, "package": p, "version": v, "day": 0}, FEED)
        day, na = 0, 0
        for rnd in range(14):
            for _ in range(3):
                e, p = r.choice(pkgs)
                a, b = sorted(r.sample(range(len(pools[e])), 2))
                both("/advisories", adv_body(f"A{na}", p, [rng(r.choice([pools[e][a], None]), r.choice([pools[e][b], pools[e][b], None]))], r.randint(0, 100), 100, day, e), FEED)
                na += 1
            for _ in range(6):
                chosen = r.sample(pkgs, r.randint(0, 5))
                both(f"/deployments/d{r.randrange(12)}/scans", {"day": day, "packages": [{"ecosystem": e, "package": p, "version": r.choice(pools[e][:4])} for e, p in chosen]}, SCAN)
            if r.random() < 0.6:
                e, p = r.choice(pkgs)
                v = r.choice(pools[e])
                both("/yanks", {"ecosystem": e, "package": p, "version": v, "day": day}, FEED, (200, 409))
            if r.random() < 0.6:
                first = day + r.randint(0, 3)
                both("/freezes", {"deployment_id": f"d{r.randrange(12)}", "from": first, "until": first + r.randint(0, 4), "day": day}, OPS)
            both(f"/deployments/d{r.randrange(12)}/changes", {"day": day, "windows": r.sample(range(7), r.randint(2, 7))}, OPS)
            slots = r.choice([0, 1, 1, 2, 2, 3, 4, 7, 40, 1000])
            resp = want(plan(day, slots), 201)
            plans += 1
            for problem in m.plan_problems(day, slots, resp.json["plan"]["upgrades"]):
                wrong.append(f"seed {seed} day {day} slots {slots}: {problem}")
            m.day = max(m.day, day)
            day += r.choice([1, 1, 2, 3, 5])
    expect(not wrong, f"{len(wrong)} violations over {plans} plans, first ten:\n      " + "\n      ".join(wrong[:10]))
