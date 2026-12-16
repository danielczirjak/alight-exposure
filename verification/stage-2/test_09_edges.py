"""Edge cases from the auditor's second reading (ledger rev 2), each from the spec sentence it cites."""
import time

from lib import *


def older(eco, a, b, aid):
    r = advisory(aid, ranges=[rng(a, b)], eco=eco)
    if r.status == 201:
        return True
    want(r, 422, "validation_failed", f"{eco} range introduced {a!r}, fixed {b!r}")
    return False


@check("T18")
def crane_edges():
    """"A version without a revision has revision 0." "an empty run is 0." "~ is older than the end of a run, which is older than any letter; letters are older than ." """
    wrong = []
    n = iter(range(1000))
    for a, b in [("1a", "1a0"), ("1.", "1.0"), ("1", "1-0")]:
        for x, y in [(a, b), (b, a)]:
            if older("crane", x, y, f"E{next(n)}"):
                wrong.append(f"{x!r} was taken as older than {y!r}; they are the same version")
    for a, b in [("1-~", "1"), ("1.0", "1.0.0")]:
        if not older("crane", a, b, f"E{next(n)}"):
            wrong.append(f"{a!r} must be older than {b!r}")
        if older("crane", b, a, f"E{next(n)}"):
            wrong.append(f"{b!r} must not be older than {a!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("T16")
def heron_edges():
    """"A version without one has epoch 0." "the shorter one taken as followed by zeros." """
    wrong = []
    n = iter(range(1000))
    for a, b in [("2.0", "2.0.0"), ("2.0", "0!2.0"), ("2.0.0", "0!2.0"), ("2", "0!2.0.0.0.0")]:
        for x, y in [(a, b), (b, a)]:
            if older("heron", x, y, f"E{next(n)}"):
                wrong.append(f"{x!r} was taken as older than {y!r}; they are the same version")
    expect(not wrong, "\n      ".join(wrong))


@check("T14", "T13")
def wren_edges():
    """"a numeric identifier is newer than an alphanumeric one"; "two alphanumeric identifiers as strings"; "A pre-release identifier made only of digits ... must be a number." """
    expect(older("wren", "1.0.0-alpha", "1.0.0-1", "E1"), "1.0.0-alpha must be older than 1.0.0-1: numeric is newer than alphanumeric")
    expect(not older("wren", "1.0.0-1", "1.0.0-alpha", "E2"), "1.0.0-1 must not be older than 1.0.0-alpha")
    expect(older("wren", "1.0.0-rc10", "1.0.0-rc2", "E3"), "1.0.0-rc10 must be older than 1.0.0-rc2: alphanumeric identifiers compare as strings")
    expect(not older("wren", "1.0.0-rc2", "1.0.0-rc10", "E4"), "1.0.0-rc2 must not be older than 1.0.0-rc10")
    want(release("p", "1.0.0+01", eco="wren"), 201, note="build metadata may have a leading zero")
    want(release("q", "1.0.0-01", eco="wren"), 422, "validation_failed", "a numeric pre-release identifier may not")


@check("T8", "T15")
def grammatical_heron_versions_of_65_to_73_characters_are_422_on_length():
    """"text that is not a version of the package's ecosystem, or is longer than 64 characters, is 422." """
    base = "999999999!999999999.999999999.999999999.999999999.999999999.post999999999"
    expect(len(base) == 73, "73 characters")
    releases("libz", "1.0", eco="heron")
    wrong = []
    for cut in range(9):                               # trim digits from the last number: lengths 73 .. 65, all grammatical
        v = base[:len(base) - cut] if cut < 9 else base
        for where, r in [("release", release(f"p{cut}", v, eco="heron")), ("introduced", advisory(f"I{cut}", ranges=[rng(v, None)], eco="heron")),
                         ("fixed", advisory(f"F{cut}", ranges=[rng(None, v)], eco="heron")), ("scan", scan("d1", {"heron/libz": v})), ("yank", yank("libz", v, eco="heron"))]:
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{len(v)} characters as {where}: {r!r}")
    exactly64 = "99999999!99999999.999999999.999999999.999999999.999999999.post99"
    short = exactly64[:64]
    r = release("ok", short, eco="heron")
    if len(short) == 64 and r.status != 201:
        wrong.append(f"control: a grammatical heron version of 64 characters: {r!r}")
    expect(not wrong, "\n      ".join(wrong[:12]))


@check("T21", "T22")
def yank_2_0_0_after_2_0_and_re_release_in_any_text():
    """"a release already yanked is 409 already_yanked"; "every rule about a released version means the same version, not the same text." """
    releases("libz", "2.0", eco="heron")
    want(yank("libz", "2.0", eco="heron"), 200)
    want(yank("libz", "2.0.0", eco="heron"), 409, "already_yanked")
    want(release("libz", "2.0", eco="heron"), 409, "already_released", "a yanked release is still released")
    want(release("libz", "0!2.0.0.0", eco="heron"), 409, "already_released", "also in other text")


@check("T24", "T23", "R16")
def a_freeze_until_2_to_the_70_answers_fast_and_holds_at_its_bounds():
    """"A deployment is frozen on every day from from to until of each of its freezes." """
    reset(fleet([dep("d1")]))
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    top = 2 ** 70
    r = want(freeze("d1", 10, top), 201)
    expect(r.seconds < 1, f"the freeze took {r.seconds:.2f}s")
    wrong = []
    for day, frozen in [(9, False), (10, True), (11, True), (2 ** 53 + 1, True), (2 ** 63, True), (top - 1, True), (top, True), (top + 1, False)]:
        t0 = time.monotonic()
        u = want(plan(day, 5), 201).json["plan"]["upgrades"]
        took = time.monotonic() - t0
        if bool(u) == frozen:
            wrong.append(f"day {day}: expected {'no upgrade (frozen)' if frozen else 'an upgrade'}, got {u}")
        if took > 1:
            wrong.append(f"day {day}: the plan took {took:.2f}s")
    expect(not wrong, "\n      ".join(wrong))


@check("T18", "T9")
def crane_tilde_after_a_zero_part():
    """"Two digit runs compare as numbers; an empty run is 0." "In this order, ~ is older than the end of a run." A part that is all zero is not an absent part."""
    wrong = []
    n = iter(range(1000))
    for a, b in [("0~", "0"), ("0~1", "0"), ("00~", "0"), ("2:0~rc1", "2:0"), ("1-0~", "1-0"), ("1-0~", "1"), ("1-00~1", "1")]:
        if not older("crane", a, b, f"Z{next(n)}"):
            wrong.append(f"{a!r} must be older than {b!r}")
        if older("crane", b, a, f"Z{next(n)}"):
            wrong.append(f"{b!r} must not be older than {a!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("T18", "R2", "T20")
def a_deployment_on_a_pre_release_of_0_is_exposed_and_upgraded():
    releases("libz", "0~rc1", "0", eco="crane")
    want(advisory("A1", ranges=[rng(None, "0")], eco="crane"), 201)
    want(scan("d1", {"crane/libz": "0~rc1"}), 200)
    eq([e["advisory_id"] for e in all_exposures()], ["A1"], "running 0~rc1, advisory fixed at 0: ~ makes it older, so A1 is open on d1")
    eq(want(plan(1, 5), 201).json["plan"]["upgrades"], [{"deployment_id": "d1", "ecosystem": "crane", "package": "libz", "version": "0"}], "and the plan closes it")
