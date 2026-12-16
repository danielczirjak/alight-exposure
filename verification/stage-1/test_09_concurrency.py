"""50 requests in flight: single execution, consistent state, and the 1 s limit."""
import threading
from concurrent.futures import ThreadPoolExecutor

from lib import *
from model import Model


def together(jobs):
    """Run the zero-argument jobs, up to 50 at once, released from one barrier."""
    n = min(50, len(jobs))
    gate = threading.Barrier(n)

    def run(pair):
        i, job = pair
        if i < n:
            gate.wait()
        return job()

    with ThreadPoolExecutor(n) as ex:
        return list(ex.map(run, enumerate(jobs)))


def slow(results, limit=1.0):
    bad = [r for r in results if r.seconds > limit]
    expect(not bad, f"{len(bad)} of {len(results)} requests took over {limit}s; slowest {max((r.seconds for r in bad), default=0):.2f}s: {bad[0].what if bad else ''}")


@check("R85", "R9")
def same_key_release_50_at_once():
    for rnd in range(5):
        v = f"1.0.{rnd}"
        rs = together([lambda: release("libz", v, key=f"race-{rnd}") for _ in range(50)])
        eq(sorted({(r.status, r.raw.decode()) for r in rs}).__len__(), 1, f"round {rnd}: all 50 same-key requests get one and the same response, got {sorted({repr(r) for r in rs})[:4]}")
        want(rs[0], 201)


@check("R9", "R48")
def distinct_keys_same_release_one_winner():
    for rnd in range(5):
        v = f"2.0.{rnd}"
        rs = together([lambda: release("libz", v) for _ in range(50)])
        eq(sorted(r.status for r in rs), [201] + [409] * 49, f"round {rnd}: one 201, 49 already_released")


@check("R9", "R51")
def distinct_keys_same_advisory_one_winner():
    rs = together([lambda: advisory("A1") for _ in range(50)])
    eq(sorted(r.status for r in rs), [201] + [409] * 49, "one 201, 49 already_exists")


@check("R9", "R54")
def distinct_keys_same_flag_one_winner():
    want(advisory("A1"), 201)
    rs = together([lambda: exploited("A1") for _ in range(50)])
    eq(sorted(r.status for r in rs), [200] + [409] * 49, "one 200, 49 already_exploited")


@check("R9", "R74")
def fifty_plans_for_one_day():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    for day in range(5):
        rs = together([lambda: plan(day, 5) for _ in range(50)])
        eq(sorted(r.status for r in rs), [201] + [409] * 49, f"day {day}: one plan, 49 already_planned")


@check("R85", "R74")
def fifty_same_key_plans():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    rs = together([lambda: plan(3, 5, key="one") for _ in range(50)])
    eq(len({(r.status, r.raw) for r in rs}), 1, "identical responses")
    want(rs[0], 201)


@check("R9", "R45")
def fifty_rotations_to_one_token():
    who = [{"role": "feed"}, {"role": "scanner"}, {"team_id": "t1"}, {"team_id": "t2"}]
    rs = together([lambda w=who[i % 4]: rotate("contested", **w) for i in range(50)])
    eq(sorted(r.status for r in rs), [200] + [409] * 49, "exactly one caller can take a token")


@check("R9", "R20", "R21")
def mixed_days_at_once_never_go_backwards():
    for rnd in range(4):
        base = 100 * (rnd + 1)
        days = [base + (i * 17) % 50 for i in range(50)]
        rs = together([lambda d=d, i=i: release(f"p{rnd}-{i}", "1.0.0", day=d) for i, d in enumerate(days)])
        for r, d in zip(rs, days):
            expect(r.status == 201 or (r.status == 409 and r.code == "stale_time"), f"day {d}: {r!r}")
        accepted = [d for r, d in zip(rs, days) if r.status == 201]
        eq(max(accepted), max(days), "the highest day of the batch can never be stale")
        eq(summary()["day"], max(accepted), "highest accepted day = max over the 201s")


@check("R9", "R2", "R53", "R59")
def publications_racing_scans_lose_no_exposure():
    deps = [dep(f"d{i:02}", crit=1 + i % 5) for i in range(30)]
    for rnd in range(4):
        reset(fleet(deps))
        releases("libz", "1.0.0", "1.2.0")
        jobs = [lambda d=d, i=i: scan(d["deployment_id"], {"libz": "1.0.0" if i % 3 else "1.2.0"}) for i, d in enumerate(deps)]
        advs = [lambda i=i: advisory(f"A{i:02}") for i in range(20)]
        mixed = []
        for i in range(30):
            mixed.append(jobs[i])
            if i < 20:
                mixed.append(advs[i])
        rs = together(mixed)
        expect(all(r.status in (200, 201) for r in rs), f"round {rnd}: {[repr(r) for r in rs if r.status not in (200, 201)][:3]}")
        wanted = sorted((f"d{i:02}", f"A{j:02}") for i in range(30) if i % 3 for j in range(20))
        got = [(e["deployment_id"], e["advisory_id"]) for e in all_exposures()]
        eq(got, wanted, f"round {rnd}: rule 2 holds for every deployment x advisory after the race")
        eq(summary()["open_exposures"], len(wanted), f"round {rnd}: summary count")


@check("R9", "R78", "R63")
def reads_during_writes_are_internally_consistent():
    reset(fleet([dep("d1", crit=1)]))
    releases("libz", "1.0.0", "1.2.0")
    for i in range(40):
        want(advisory(f"A{i:02}", severity=10), 201)
    jobs = []
    for i in range(25):
        jobs.append(lambda i=i: scan("d1", {"libz": "1.0.0"} if i % 2 else {}))
        jobs.append(lambda: get("/summary"))
    rs = together(jobs)
    for r in rs[1::2]:
        s = want(r, 200).json
        expect((s["open_exposures"], s["risk"]) in [(0, 0), (40, 400)], f"summary shows a half-applied scan: {s}")


@check("R9", "R16")
def fifty_in_flight_mixed_within_one_second():
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    jobs = []
    for i in range(300):
        jobs.append([lambda i=i: release("load", f"1.0.{i}"), lambda i=i: scan(f"d{1 + i % 3}", {"libz": "1.0.0"}),
                     lambda: get("/summary"), lambda: get("/exposures"), lambda: get("/deployments/d1", T1),
                     lambda i=i: advisory(f"L{i}")][i % 6])
    rs = together(jobs)
    expect(all(r.status in (200, 201) for r in rs), f"{[repr(r) for r in rs if r.status not in (200, 201)][:3]}")
    slow(rs)
