"""T8-T18: the four version grammars, their orders, and "the same version written differently".

Order is observed directly: an advisory whose range is {introduced: a, fixed: b} is accepted exactly when a is older than b
(spec §3: "When both are versions, introduced is older than fixed", in the advisory's ecosystem).
"""
import itertools
import random

from lib import *
from model2 import ECOSYSTEMS, key

VALID = {
    "plain": ["0.0.0", "1.2.3", "1.10.0", "999999999.999999999.999999999"],
    "wren": ["0.0.0", "1.4.0", "1.4.0-rc.2", "1.4.0+exp.7", "1.4.0-rc.2+exp.7", "1.0.0-0", "1.0.0-a", "1.0.0--", "1.0.0---x", "1.0.0-0a", "1.0.0-00a",
             "1.0.0-01a", "1.0.0-A-b.9", "1.0.0+001", "1.0.0+0.00.a", "1.0.0-rc+01", "1.0.0+-", "1.0.0-999999999", "1.0.0-1234567890a", "1.0.0+1234567890",
             "999999999.999999999.999999999", "1.0.0+" + "a" * 58],
    "heron": ["0", "2.0", "1.4.2", "1!0.3", "0!1", "2.0rc1", "2.0.post3", "3.1.dev0", "1a0", "1b7", "1.2.3.4.5", "1.2.3.4.5rc999999999", "1.post0", "1.dev0",
              "999999999!1", "0.0.0.0.0"],
    "crane": ["1.2", "1.2-3", "2:0.9~rc1-1", "1.10+dfsg.1", "0", "1", "0:0-0", "01", "1.02-003", "1~", "1~~", "1+", "1.", "1..2", "1-a", "1-~", "1-.", "1-+",
              "1a2b3", "1Z", "999999999", "999999999:999999999-999999999", "000000001", "1-000000000", "1" + "a" * 63],
}
INVALID = {
    "plain": ["1.2", "1.2.3.4", "01.2.3", "1.2.3-rc1", "1.2.3+b", "2.0", "1!1.0.0", "1:1.0.0", "1.2.3.post1", "1000000000.0.0", "1.2.3\n", "١.2.3"],
    "wren": ["1.4", "1", "1.4.0.0", "01.4.0", "1.04.0", "1.4.00", "1.4.0-", "1.4.0+", "1.4.0-+a", "1.4.0-rc..2", "1.4.0-rc.", "1.4.0-.rc", "1.4.0+a..b", "1.4.0+a.",
             "1.4.0-01", "1.4.0-rc.01", "1.4.0-00", "1.4.0-1234567890", "1.4.0-rc_1", "1.4.0+a_b", "1.4.0+a+b", "1.4.0-rc 1", "1.4.0rc1", "v1.4.0", "1.4.0\n", " 1.4.0",
             "1.4.0-rc\n", "1.4.0-é", "1.4.0-١", "1000000000.0.0", "1!1.0.0", "1.0.0+" + "a" * 59, "1.0.0-" + "a" * 59],
    "heron": ["", "v1", "1.", ".1", "1..2", "01", "1.02", "1.2.3.4.5.6", "1!", "!1", "01!1", "1!2!3", "1rc", "1a", "1b", "1.post", "1.dev", "1post1", "1dev1", "1.a1",
              "1.rc1", "1-rc1", "1rc01", "1rc1.post1", "1.post1.dev0", "1a1b1", "1RC1", "1c1", "1alpha1", "1.POST1", "2.0.0-1", "2.0+local", "1:2", "1\n", "1 ",
              "٢.0", "1000000000", "1rc1000000000", "1000000000!1",
              "999999999!999999999.999999999.999999999.999999999.999999999.post999999999"],
    "crane": ["", "a", "a1", ".1", "~1", "+1", "-1", "1-", "1--1", "1-1-1", "1:", ":1", "01:1", "a:1", "1:2:3", "1:a", "1000000000:1", "1000000000", "1.1000000000",
              "1-1000000000", "0000000001", "1a0000000001", "1_2", "1 2", "1/2", "1\n", "1-a\n", "1.١", "1é", "1-é", "1!2", "1" + "a" * 64],
}
NOT_STRINGS = [None, 1, 1.5, True, ["1.0.0"], {"v": "1"}]


def _grammar(eco, via, values, ok):
    wrong = []
    reset()
    if via == "scan":
        for i, v in enumerate(VALID[eco]):
            release("libz", v, eco=eco)            # a same-version repeat is 409; either way it is released
    for i, v in enumerate(values):
        if via == "release":
            r = release(f"p{i}", v, eco=eco)
            good = r.status == 201
        elif via == "introduced":
            r = advisory(f"A{i}", ranges=[rng(v, None)], eco=eco)
            good = r.status == 201
        elif via == "fixed":
            r = advisory(f"A{i}", ranges=[rng(None, v)], eco=eco)
            good = r.status == 201
        elif via == "scan":
            r = scan("d1", {f"{eco}/libz": v})
            good = r.status == 200
        else:
            releases(f"p{i}", VALID[eco][1], eco=eco)
            r = yank(f"p{i}", v, eco=eco)
            good = (r.status, r.code) == (409, "unknown_release") or r.status == 200
        if ok and not good:
            wrong.append(f"{eco} {v!r} as {via}: should be a version, got {r!r}")
        if not ok and (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{eco} {v!r} as {via}: expected 422 validation_failed, got {r!r}")
    expect(not wrong, f"{len(wrong)} wrong:\n      " + "\n      ".join(wrong[:15]))


def _make(eco, via, ok):
    values = VALID[eco] if ok else INVALID[eco] + [x for x in NOT_STRINGS if x is not None or via not in ("introduced", "fixed")]   # null is a valid bound

    def fn():
        _grammar(eco, via, values, ok)
    fn.__name__ = f"{eco}_{'valid' if ok else 'invalid'}_as_{via}"
    fn.__module__ = __name__
    tag = {"plain": "T12", "wren": "T13", "heron": "T15", "crane": "T17"}[eco]
    values_range = via in ("introduced", "fixed")
    check(tag, "T8", "T11")(fn) if not values_range else check(tag, "T8", "T9")(fn)


for _eco_name in ECOSYSTEMS:
    for _via in ["release", "introduced", "fixed", "scan", "yank"]:
        _make(_eco_name, _via, False)
        if _via != "yank":
            _make(_eco_name, _via, True)


# ------------------------------------------------------------------ order
CHAINS = {   # each list is strictly increasing, oldest first
    "plain": ["0.0.0", "0.0.9", "0.0.10", "0.9.0", "0.10.0", "1.0.0", "1.9.0", "1.10.0", "2.0.0", "10.0.0"],
    "wren": ["0.9.9", "1.0.0-a", "1.0.0-a.a", "1.0.0-a.1", "1.0.0-a.2", "1.0.0-a.10", "1.0.0-b", "1.0.0-rc", "1.0.0-0", "1.0.0-0.z", "1.0.0-0.0", "1.0.0-2", "1.0.0-10",
             "1.0.0", "1.0.1-rc.1", "1.0.1", "1.9.0", "1.10.0", "2.0.0-rc.1", "2.0.0"],
    "heron": ["0.9", "1.dev0", "1.dev2", "1.dev10", "1a0", "1a2", "1a10", "1b0", "1b3", "1rc0", "1rc1", "1rc10", "1", "1.post0", "1.post2", "1.post10", "1.0.0.0.1.dev0",
              "1.0.0.0.1", "1.0.1", "1.9", "1.10", "2.0.dev1", "2.0", "1!0.1", "1!2", "2!0"],
    "crane": ["0", "0.9", "1~~", "1~~a", "1~", "1~rc1", "1~rc1-1", "1~rc2", "1", "1-1", "1-1.1", "1-2", "1-10", "1-a", "1A", "1Z", "1a", "1a1", "1b", "1.0~beta", "1.0",
              "1.0a", "1.0.0", "1.0.1", "1.0+", "1.2", "1.10", "1.10+dfsg.1", "1.a", "1+", "2", "10", "1:0", "1:0.1", "2:0~", "2:0"],
}
SAME = {
    "plain": [],
    "wren": [("1.0.0", "1.0.0+a"), ("1.0.0+a", "1.0.0+b.2"), ("1.4.0-rc.2", "1.4.0-rc.2+exp.7"), ("1.0.0+001", "1.0.0+1")],
    "heron": [("2.0", "2.0.0"), ("2", "2.0.0.0.0"), ("0!1.4", "1.4"), ("2.0rc1", "2rc1"), ("2.0.post3", "2.0.0.0.post3"), ("3.1.dev0", "3.1.0.dev0"), ("1!0.3", "1!0.3.0")],
    "crane": [("1.2", "1.02"), ("1.2", "0:1.2"), ("1.2", "1.2-0"), ("1.2", "1.2-000"), ("1.2-3", "1.2-03"), ("2:0.9~rc1-1", "2:00.09~rc01-01"), ("1", "001"), ("1.0a0", "1.0a"), ("1.0.", "1.0.0"), ("1.", "1.0")],
}


def _older(eco, a, b, aid):
    r = advisory(aid, ranges=[rng(a, b)], eco=eco)
    if r.status == 201:
        return True
    want(r, 422, "validation_failed", f"{eco} range introduced {a!r}, fixed {b!r}")
    return False


def _chain(eco):
    reset()
    wrong, n = [], itertools.count()
    chain = CHAINS[eco]
    pairs = [(i, j) for i in range(len(chain)) for j in range(len(chain)) if i != j]
    for i, j in pairs:
        got = _older(eco, chain[i], chain[j], f"A{next(n)}")
        if got != (i < j):
            wrong.append(f"{eco}: {chain[i]!r} should {'' if i < j else 'not '}be older than {chain[j]!r}")
    for a, b in SAME[eco]:
        for x, y in [(a, b), (b, a)]:
            if _older(eco, x, y, f"A{next(n)}"):
                wrong.append(f"{eco}: {x!r} was taken as older than {y!r}; they are the same version")
    expect(not wrong, f"{len(wrong)} wrong:\n      " + "\n      ".join(wrong[:15]))


def _random_pairs(eco, seed):
    r = random.Random(seed)
    reset()
    num = lambda: r.choice(["0", "1", "2", "9", "10", "11"])

    def gen():
        if eco == "plain":
            return ".".join(num() for _ in range(3))
        if eco == "wren":
            ident = lambda: r.choice(["0", "1", "2", "10", "a", "b", "rc", "RC", "x-1", "-", "1a", "beta"])
            s = ".".join(r.choice(["0", "1", "2"]) for _ in range(3))
            if r.random() < 0.7:
                s += "-" + ".".join(ident() for _ in range(r.randint(1, 3)))
            return s + ("+" + ident() if r.random() < 0.3 else "")
        if eco == "heron":
            s = r.choice(["", "", "0!", "1!"]) + ".".join(r.choice(["0", "1", "2", "10"]) for _ in range(r.randint(1, 5)))
            return s + (r.choice(["a", "b", "rc", ".post", ".dev"]) + r.choice(["0", "1", "2", "10"]) if r.random() < 0.6 else "")
        part = lambda: "".join(r.choice(["0", "1", "00", "01", "2", "10", "a", "b", "A", "Z", ".", "+", "~", "~~", "rc"]) for _ in range(r.randint(0, 4)))
        s = r.choice(["", "", "0:", "1:"]) + r.choice(["0", "1", "01", "2"]) + part()
        return s + ("-" + (part() or "0") if r.random() < 0.5 else "")

    pool = sorted({v for v in (gen() for _ in range(900)) if key(eco, v) is not None})
    wrong = []
    for n in range(900):
        a, b = r.choice(pool), r.choice(pool)
        expected = key(eco, a) < key(eco, b)
        if _older(eco, a, b, f"P{n}") != expected:
            wrong.append(f"{eco}: {a!r} vs {b!r}: expected {'older' if expected else 'same or newer'}")
    expect(not wrong, f"{len(wrong)} of 900 pairs wrong (seed {seed}):\n      " + "\n      ".join(wrong[:15]))


def _register():
    tags = {"plain": "T12", "wren": "T14", "heron": "T16", "crane": "T18"}
    for eco in ECOSYSTEMS:
        for kind, body in [("chain", lambda e=eco: _chain(e)), ("random_pairs", lambda e=eco: _random_pairs(e, 20 + len(e)))]:
            def fn(b=body):
                b()
            fn.__name__ = f"{eco}_order_{kind}"
            fn.__module__ = __name__
            check(tags[eco], "T9")(fn)


_register()


# ------------------------------------------------------------------ the same version, written differently
def _all_same_cases():
    return [(eco, a, b) for eco in ECOSYSTEMS for a, b in SAME[eco]]


@check("T9", "T10")
def re_releasing_the_same_version_in_other_text_is_already_released():
    wrong = []
    for eco, a, b in _all_same_cases():
        reset()
        r = release("libz", a, eco=eco)
        eq(want(r, 201).json, {"release": {"ecosystem": eco, "package": "libz", "version": a, "day": 0}}, f"{eco} {a}: kept as released")
        r = release("libz", b, eco=eco)
        if (r.status, r.code) != (409, "already_released"):
            wrong.append(f"{eco}: {a!r} is released; releasing {b!r} gave {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("T9", "T10")
def a_scan_in_other_text_is_the_released_version_and_keeps_its_own_text():
    wrong = []
    for eco, a, b in _all_same_cases():
        reset()
        releases("libz", a, eco=eco)
        r = scan("d1", {f"{eco}/libz": b})
        if r.status != 200 or r.json["deployment"]["packages"] != [{"ecosystem": eco, "package": "libz", "version": b}]:
            wrong.append(f"{eco}: released {a!r}, scan of {b!r} gave {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("T9", "T10")
def ranges_compare_by_order_and_are_kept_as_published():
    wrong = []
    for eco, a, b in _all_same_cases():
        reset()
        releases("libz", a, eco=eco)
        eq(want(advisory("LO", ranges=[rng(b, None)], eco=eco), 201).json["advisory"]["ranges"], [rng(b, None)], f"{eco}: range text {b!r} kept")
        want(advisory("HI", ranges=[rng(None, b)], eco=eco), 201)
        want(scan("d1", {f"{eco}/libz": a}), 200)
        got = [e["advisory_id"] for e in all_exposures()]
        if got != ["LO"]:
            wrong.append(f"{eco}: running {a!r}; introduced {b!r} contains it and fixed {b!r} does not, but exposures are {got}")
        eq(want(get("/advisories/HI"), 200).json["advisory"]["ranges"], [rng(None, b)], f"{eco}: GET keeps {b!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("T9", "T10", "T21")
def a_yank_in_other_text_names_the_release_as_released():
    wrong = []
    for eco, a, b in _all_same_cases():
        reset()
        releases("libz", a, eco=eco)
        r = yank("libz", b, eco=eco)
        want_body = {"yank": {"ecosystem": eco, "package": "libz", "version": a, "day": 0}}
        if (r.status, r.json) != (200, want_body):
            wrong.append(f"{eco}: released {a!r}, yank of {b!r}: expected 200 {want_body}, got {r!r}")
            continue
        r = yank("libz", a, eco=eco)
        if (r.status, r.code) != (409, "already_yanked"):
            wrong.append(f"{eco}: yanked as {b!r}; yanking {a!r} again gave {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("T9", "T10", "R59")
def a_rescan_in_other_text_keeps_the_exposure_and_shows_the_new_text():
    for eco, a, b in _all_same_cases():
        reset()
        releases("libz", a, eco=eco)
        want(advisory("A1", ranges=[rng(None, None)], day=2, eco=eco), 201)
        want(scan("d1", {f"{eco}/libz": a}, day=4), 200)
        want(scan("d1", {f"{eco}/libz": b}, day=40), 200)
        eq(all_exposures(), [{"deployment_id": "d1", "advisory_id": "A1", "ecosystem": eco, "package": "libz", "version": b,
                              "opened_day": 4, "fix_by": 34, "exploited": False, "overdue": True}], f"{eco}: {a!r} rescanned as {b!r} (J5)")


@check("T9", "T10", "T19")
def a_plan_writes_the_release_as_released_whatever_the_ranges_and_scans_wrote():
    releases("libz", "1.0", eco="heron")
    releases("libz", "2.0", eco="heron")
    want(advisory("A1", ranges=[rng(None, "2.0.0.0")], eco="heron"), 201)
    want(scan("d1", {"heron/libz": "1.0.0"}), 200)
    eq(want(plan(1, 5), 201).json["plan"]["upgrades"], [{"deployment_id": "d1", "ecosystem": "heron", "package": "libz", "version": "2.0"}], "upgrade text (T10, J2)")


@check("T9", "R5")
def the_same_version_in_other_text_is_not_newer():
    for eco, a, b in _all_same_cases():
        reset()
        releases("libz", a, eco=eco)
        want(advisory("A1", ranges=[rng(None, None)], eco=eco), 201)
        want(scan("d1", {f"{eco}/libz": b}), 200)
        eq(want(plan(1, 5), 201).json["plan"]["upgrades"], [], f"{eco}: running {b!r}, only release is {a!r}: nothing is newer")
