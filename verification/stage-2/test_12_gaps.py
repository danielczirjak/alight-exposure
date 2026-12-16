"""Ledger lines T46, T47, T51-T56 (opened from the auditor's gap answer). Each docstring quotes the spec sentence the check comes from."""
import json
import pathlib
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from lib import *

FIX = json.loads((pathlib.Path(__file__).resolve().parent / "fixtures" / "stage1.json").read_text())


def together(jobs):
    gate = threading.Barrier(len(jobs))

    def run(job):
        gate.wait()
        return job()

    with ThreadPoolExecutor(len(jobs)) as ex:
        return list(ex.map(run, jobs))


@check("T46", "T22", "T24")
def a_plan_sent_after_a_yanks_200_or_a_freezes_201_honours_it():
    """§1 "The following apply to all operations, including concurrent requests and retries." """
    reset(fleet([dep("d1")]))
    releases("libz", "1.0.0", "1.2.0", "1.3.0", "1.4.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    for day, gone in enumerate(["1.2.0", "1.3.0"], start=1):
        want(yank("libz", gone, day=day), 200)
        u = want(plan(day, 5), 201).json["plan"]["upgrades"]
        expect(len(u) == 1 and u[0]["version"] not in ["1.2.0", "1.3.0"][:day], f"the plan sent after the yank of {gone} answered 200 holds {u}")
    want(freeze("d1", 3, 3, day=3), 201)
    eq(want(plan(3, 5), 201).json["plan"]["upgrades"], [], "the plan sent after the freeze answered 201")


@check("T46", "R9")
def a_racing_plan_matches_the_state_before_or_after_the_yank_or_freeze():
    """§1 "... including concurrent requests and retries" """
    r = random.Random(46)
    seen = {"yank before": 0, "yank after": 0, "freeze before": 0, "freeze after": 0}
    wrong = []
    ids = [f"d{i:02}" for i in range(12)]
    for rnd in range(60):
        kind = "yank" if rnd % 2 else "freeze"
        reset(fleet([dep(d) for d in ids]))
        releases("libz", "1.0", "2.0", eco="heron")
        want(advisory("A1", ranges=[rng(None, "2.0")], eco="heron"), 201)
        for d in ids:
            want(scan(d, {"heron/libz": "1.0"}), 200)
        out = {}

        def write():
            time.sleep(r.random() * 0.012)
            out["write"] = yank("libz", "2.0", day=1, eco="heron") if kind == "yank" else freeze("d00", 1, 9, day=1)

        def ask():
            time.sleep(r.random() * 0.012)
            out["plan"] = plan(1, 5)

        together([write, ask])
        want(out["write"], 200 if kind == "yank" else 201)
        got = sorted(u["deployment_id"] for u in want(out["plan"], 201).json["plan"]["upgrades"])
        before, after = ids, ([] if kind == "yank" else ids[1:])
        if got == before:
            seen[f"{kind} before"] += 1
        elif got == after:
            seen[f"{kind} after"] += 1
        else:
            wrong.append(f"round {rnd}, {kind}: the plan upgrades {got}; before the {kind} it is {before}, after it {after}")
    expect(not wrong, "\n      ".join(wrong[:6]))
    expect(all(seen.values()), f"not every interleaving happened, so the run proves too little: {seen}")


@check("T47", "T9", "T21", "R9")
def fifty_releases_of_one_version_in_different_texts_and_fifty_yanks_of_it():
    """"every rule about a released version means the same version, not the same text." """
    for rnd in range(4):
        texts = [f"{rnd + 2}" + ".0" * (i % 5) for i in range(25)] + [f"0!{rnd + 2}" + ".0" * (i % 5) for i in range(25)]
        rs = together([lambda t=t: release("libz", t, eco="heron") for t in texts])
        eq(sorted(x.status for x in rs), [201] + [409] * 49, f"round {rnd}: 50 releases of one heron version, different texts and keys")
        expect(all(x.code == "already_released" for x in rs if x.status == 409), "every 409 is already_released")
        won = next(x.json["release"]["version"] for x in rs if x.status == 201)
        ys = together([lambda t=t: yank("libz", t, eco="heron") for t in texts])
        eq(sorted(x.status for x in ys), [200] + [409] * 49, f"round {rnd}: 50 yanks of it")
        expect(all(x.code == "already_yanked" for x in ys if x.status == 409), "every 409 is already_yanked")
        eq(next(x.json["yank"]["version"] for x in ys if x.status == 200), won, "the yank names the release as it was released")


@check("T47", "T39", "R85")
def fifty_freezes_on_one_key_are_one_freeze():
    """"A freeze takes an Idempotency-Key as in §12." """
    rs = together([lambda: freeze("d1", 5, 9, day=1, key="one") for _ in range(50)])
    eq(len({(x.status, x.raw) for x in rs}), 1, "all 50 get one and the same response")
    want(rs[0], 201)
    raw = want(request("GET", "/_test/export", timeout=30), 200).raw
    expect(raw.count(b'"/freezes"') <= 2, f"the export records {raw.count(b'/freezes')} freeze requests for one key")


@check("T51", "R16")
def a_filter_that_matches_nothing_among_180000_open_answers_within_a_second():
    """§2 "Per-request timeout 1 s" at the stated data volume, with "only the exposures of packages in that ecosystem." """
    ids = [f"d{i:03}" for i in range(300)]
    reset(fleet([dep(d) for d in ids]))
    pk = [f"lib{i:02}" for i in range(30)]
    with ThreadPoolExecutor(20) as ex:
        for x in ex.map(lambda p: release(p, "1.0", eco="heron"), pk):
            want(x, 201)
        for x in ex.map(lambda i: advisory(f"A{i:03}", package=pk[i % 30], ranges=[rng(None, None)], eco="heron"), range(600)):
            want(x, 201)
        for x in ex.map(lambda d: scan(d, {f"heron/{p}": "1.0" for p in pk}), ids):
            want(x, 200)
    eq(summary()["open_exposures"], 180000, "setup")
    for path, tok in [("/exposures?ecosystem=plain", OPS), ("/exposures?ecosystem=plain&limit=500", OPS), ("/exposures?ecosystem=wren", T1), ("/exposures?ecosystem=crane&after=d150/A300", OPS)]:
        for _ in range(3):
            r = want(get(path, tok), 200)
            eq(r.json, {"exposures": [], "has_more": False}, path)
            expect(r.seconds < 1, f"{path} took {r.seconds:.2f}s with 180,000 open and none matching")


def load_stage1():
    want(request("POST", "/_test/import", FIX["export"], timeout=30), 204, note="import of the stage-1 export")
    return FIX["tokens"]


@check("T52", "T39")
def a_stage_1_key_on_a_stage_2_path_is_reuse():
    """§12 "The same key with a different body or on a different path is 409 idempotency_key_reuse." """
    tok = load_stage1()
    feed = next(x for x in FIX["requests"] if x["label"] == "rel-libz-100")
    ops = next(x for x in FIX["requests"] if x["label"] == "plan-9")
    want(yank("libz", "1.0.0", day=9, token=tok["feed"], key=feed["key"]), 409, "idempotency_key_reuse", "a stage-1 feed key sent to /yanks")
    want(request("POST", "/yanks", feed["body"], token=tok["feed"], key=feed["key"]), 409, "idempotency_key_reuse", "the very same body, on /yanks")
    want(freeze("d1", 10, 12, day=9, token=tok["ops"], key=ops["key"]), 409, "idempotency_key_reuse", "a stage-1 ops key sent to /freezes")
    want(yank("libz", "1.0.0", day=9, token=tok["feed"]), 200, note="nothing was yanked by the refused calls")


@check("T54", "T25", "R59")
def the_quarter_continues_on_imported_exposures():
    """"Every package in it is in plain, and the quarter continues from where the export left it." """
    tok = load_stage1()

    def of(did, aid):
        hits = [e for e in want(get("/exposures?limit=500", tok["ops"]), 200).json["exposures"] if (e["deployment_id"], e["advisory_id"]) == (did, aid)]
        return (hits[0]["opened_day"], hits[0]["fix_by"], hits[0]["version"]) if hits else None

    eq(of("d1", "A1"), (4, 34, "1.0.0"), "as exported")
    s = tok["scanner"]
    want(scan("d1", {"libz": "1.0.0", "liby": "1.0.0"}, day=40, token=s), 200)
    eq(of("d1", "A1"), (4, 34, "1.0.0"), "a rescan of the same versions keeps opened_day and fix_by")
    eq(of("d1", "A2"), (4, 11, "1.0.0"), "for both imported exposures")
    want(scan("d1", {"libz": "1.2.0", "liby": "1.0.0"}, day=41, token=s), 200)
    eq(of("d1", "A1"), None, "a fixing scan closes the imported exposure")
    want(advisory("A9", "liby", [rng(None, "2.0.0")], severity=40, day=42, token=tok["feed"]), 201)
    eq(of("d1", "A9"), (42, 132, "1.0.0"), "a new advisory opens on the imported scan")


@check("T55", "T24", "T26")
def a_one_day_freeze_above_2_to_the_53_survives_export_and_import():
    """"from is a day, at least day; until is a day, at least from." """
    base = 2 ** 53
    reset(fleet([dep("d1")]))
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    first = want(freeze("d1", base + 1, base + 1, key="edge"), 201)
    raw = want(request("GET", "/_test/export", timeout=30), 200).raw
    reset()
    want(request("POST", "/_test/import", raw=raw, timeout=30), 204)
    again = freeze("d1", base + 1, base + 1, key="edge")
    eq((again.status, again.raw), (first.status, first.raw), "the freeze's answer, byte for byte")
    for day, n in [(base, 1), (base + 1, 0), (base + 2, 1)]:
        eq(len(want(plan(day, 5), 201).json["plan"]["upgrades"]), n, f"plan on {day} after the import")


@check("T56", "T22", "T9")
def a_release_yanked_under_another_text_is_skipped_for_the_next_closing_release():
    """"From the yank on, no plan upgrades to the yanked release." """
    releases("libz", "1.0", "2.0", "2.1", eco="heron")
    want(advisory("A1", ranges=[rng(None, "2.0")], eco="heron"), 201)
    want(scan("d1", {"heron/libz": "1.0"}), 200)
    want(yank("libz", "2.0.0", eco="heron"), 200)
    eq(want(plan(1, 5), 201).json["plan"]["upgrades"], [{"deployment_id": "d1", "ecosystem": "heron", "package": "libz", "version": "2.1"}], "2.0 was yanked as 2.0.0")
