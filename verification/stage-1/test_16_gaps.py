"""Ledger lines R92-R110 that need only a BASE_URL. Each docstring quotes the spec sentence the check comes from."""
import copy
import http.client
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import lib
import restored
from lib import *
from test_14_forged import schemes


def together(jobs):
    gate = threading.Barrier(len(jobs))

    def run(job):
        gate.wait()
        return job()

    with ThreadPoolExecutor(len(jobs)) as ex:
        return list(ex.map(run, jobs))


@check("R92", "R87")
def new_work_on_imported_state():
    """§13 "After an import, the service behaves as the exporting one would have." """
    raw, theirs, m = restored.exporter()
    reset()
    want(request("POST", "/_test/import", raw=raw), 204)
    restored.use(raw, theirs, m, "after an import")


@check("R95", "R86", "R16")
def exports_taken_while_writes_are_running():
    """§13 "GET /_test/export returns a JSON document from which POST /_test/import restores the service" """
    releases("libz", "1.0.0", day=5)
    ids, lock, done = [], threading.Lock(), threading.Event()
    failures, exports = [], []

    def writer(w):
        for i in range(70):
            aid = f"W{w}-{i}"
            r = advisory(aid, day=5, key=f"key-{aid}")
            if r.status != 201:
                failures.append(repr(r))
            with lock:
                ids.append(aid)
            time.sleep(0.02)

    def exporter():
        while not done.is_set():
            r = request("GET", "/_test/export")
            if r.status != 200:
                failures.append(f"export: {r!r}")
                return
            exports.append((r.seconds, r.raw))
            time.sleep(0.05)

    e = threading.Thread(target=exporter)
    e.start()
    ws = [threading.Thread(target=writer, args=(w,)) for w in range(8)]
    for t in ws:
        t.start()
    for t in ws:
        t.join()
    done.set()
    e.join()
    expect(not failures, f"during the run: {failures[:3]}")
    expect(len(exports) >= 5, f"only {len(exports)} exports were taken while writes ran")
    slowest = max(s for s, _ in exports)
    expect(slowest < 1, f"an export taken while writes ran took {slowest:.2f}s")
    picked = [exports[i] for i in sorted({round(k * (len(exports) - 1) / 5) for k in range(6)})]
    partial = 0
    for n, (_, raw) in enumerate(picked):
        want(request("POST", "/_test/import", raw=raw), 204, note=f"export {n} taken under writes")
        here, wrong = 0, []
        for aid in ids:
            effect = get(f"/advisories/{aid}").status == 200
            # same key, another body, a stale day: idempotency_key_reuse if the response is remembered, stale_time if not
            r = advisory(aid, day=0, key=f"key-{aid}")
            remembered = r.code == "idempotency_key_reuse"
            expect(remembered or r.code == "stale_time", f"probe of {aid}: {r!r}")
            if effect != remembered:
                wrong.append(f"{aid}: effect {'present' if effect else 'absent'}, remembered response {'present' if remembered else 'absent'}")
            here += effect
        expect(not wrong, f"export {n} of {len(picked)} is torn ({len(wrong)} requests):\n      " + "\n      ".join(wrong[:6]))
        partial += 0 < here < len(ids)
    expect(partial, "none of the checked exports was taken in the middle of the writes; the run proves nothing")


@check("R96", "R9", "R3", "R7")
def plans_racing_scans_and_window_changes():
    """§1 "The following apply to all operations, including concurrent requests and retries" """
    n = 12
    ids = [f"d{i:02}" for i in range(n)]
    reset(fleet([dep(d, windows=[0]) for d in ids]))
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    r = random.Random(96)
    before_total = after_total = 0
    wrong = []
    for rnd in range(30):
        day = 7 * (rnd + 1)                        # always weekday 0
        for d in ids:
            want(change(d, day=day, windows=[0]), 200)
            want(scan(d, {"libz": "1.0.0"}, day=day), 200)
        spans = {}

        def mutate(d, delay, kind):
            time.sleep(delay)
            t0 = time.monotonic()
            resp = scan(d, {"libz": "1.2.0"}, day=day) if kind == "scan" else change(d, day=day, windows=[3])
            spans[d] = (t0, time.monotonic(), resp, kind)

        planned = {}

        def ask():
            time.sleep(0.012)
            t0 = time.monotonic()
            resp = plan(day, 1000)
            planned["span"] = (t0, time.monotonic(), resp)

        jobs = [lambda d=d, x=r.random() * 0.03, k=r.choice(["scan", "change"]): mutate(d, x, k) for d in ids] + [ask]
        together(jobs)
        ps, pe, resp = planned["span"]
        want(resp, 201)
        ups = resp.json["plan"]["upgrades"]
        chosen = {u["deployment_id"] for u in ups}
        if len(chosen) != len(ups) or any(u != {"deployment_id": u["deployment_id"], "package": "libz", "version": "1.2.0"} or u["deployment_id"] not in ids for u in ups):
            wrong.append(f"round {rnd}: plan holds something no order allows: {ups}")
            continue
        # Mutations touch different deployments, so a serial order is just the set applied before the plan:
        # d is upgraded iff its mutation came after the plan (R7 forces it in, R3/R5 force it out).
        applied = {d for d in ids if d not in chosen}
        before_total += len(applied)
        after_total += len(chosen)
        for d, (ms, me, mr, kind) in spans.items():
            want(mr, 200)
            if me < ps and d not in applied:
                wrong.append(f"round {rnd}: the {kind} on {d} answered before the plan was sent, yet the plan upgrades {d}")
            if ms > pe and d in applied:
                wrong.append(f"round {rnd}: the {kind} on {d} was sent after the plan answered, yet the plan leaves {d} out")
        for x in applied:
            for y in chosen:
                if spans[y][1] < spans[x][0]:
                    wrong.append(f"round {rnd}: {y}'s change answered before {x}'s was sent, yet the plan sees {x}'s and not {y}'s: no serial order")
    expect(not wrong, "\n      ".join(wrong[:8]))
    expect(before_total and after_total, f"no interleaving happened ({before_total} before, {after_total} after); the run proves nothing")


@check("R97", "R82", "R85")
def one_key_two_bodies_50_at_once():
    """§12 "The same key with a different body or on a different path is 409 idempotency_key_reuse." """
    for rnd in range(5):
        key, pair = f"two-bodies-{rnd}", [f"1.{rnd}.0", f"2.{rnd}.0"]
        rs = together([lambda v=pair[i % 2]: (v, release("libz", v, key=key)) for i in range(50)])
        won = {v for v, x in rs if x.status == 201}
        eq(len(won), 1, f"round {rnd}: exactly one of the two bodies is executed")
        winner = won.pop()
        loser = [v for v in pair if v != winner][0]
        eq(len({x.raw for v, x in rs if v == winner}), 1, f"round {rnd}: all 25 senders of the winning body get the same response")
        eq(sorted({(x.status, x.code) for v, x in rs if v == loser}), [(409, "idempotency_key_reuse")], f"round {rnd}: all 25 senders of the other body")
        want(release("libz", winner), 409, "already_released", "the winning body took effect")
        want(release("libz", loser), 201, note="the other body had no effect")


@check("R97", "R82", "R85")
def one_key_two_paths_50_at_once():
    """§12 "The same key with a different body or on a different path is 409 idempotency_key_reuse." """
    for rnd in range(5):
        reset()
        rs = together([lambda d=["d1", "d2"][i % 2]: (d, scan(d, {}, key="two-paths")) for i in range(50)])
        won = {d for d, x in rs if x.status == 200}
        eq(len(won), 1, f"round {rnd}: exactly one path is executed")
        winner = won.pop()
        loser = "d2" if winner == "d1" else "d1"
        eq(len({x.raw for d, x in rs if d == winner}), 1, f"round {rnd}: one response for the winning path")
        eq(sorted({(x.status, x.code) for d, x in rs if d == loser}), [(409, "idempotency_key_reuse")], f"round {rnd}: the other path")
        eq([deployment(winner)["last_scan_day"], deployment(loser)["last_scan_day"]], [0, None], f"round {rnd}: exactly one effect")


@check("R98", "R46", "R9")
def nothing_sent_after_the_rotations_200_gets_in_on_the_old_token():
    """§5 "From then on the caller's old token is unknown" """
    cases = [({"role": "feed"}, FEED, lambda t, i: release("race", f"1.0.{i}", token=t)),
             ({"role": "scanner"}, SCAN, lambda t, i: scan("d1", {}, token=t)),
             ({"team_id": "t1"}, T1, lambda t, i: get("/deployments/d1", t))]
    for who, old, use in cases:
        for rnd in range(3):
            reset()
            log, stop = [], threading.Event()
            counter = iter(range(10_000_000))

            def worker():
                while not stop.is_set():
                    i = next(counter)
                    t0 = time.monotonic()
                    r = use(old, i)
                    log.append((t0, r.status, r.code))

            ts = [threading.Thread(target=worker) for _ in range(12)]
            for t in ts:
                t.start()
            time.sleep(0.25)
            r = rotate(f"next-{rnd}", **who)
            answered = time.monotonic()
            time.sleep(0.25)
            stop.set()
            for t in ts:
                t.join()
            want(r, 200)
            late = [x for x in log if x[0] > answered]
            early = [x for x in log if x[1] in (200, 201)]
            expect(early and late, f"{who}: {len(early)} requests got in before and {len(late)} were sent after; the run proves nothing")
            bad = [x for x in late if (x[1], x[2]) != (401, "unauthenticated")]
            expect(not bad, f"{who}: {len(bad)} of {len(late)} requests sent after the rotation's 200 had arrived were not 401, e.g. {bad[:3]}")


@check("R101", "R72", "R68")
def a_teams_last_page_ignores_other_teams_exposures():
    """§9 "A team sees only its own deployments' exposures" """
    releases("libz", "1.0.0")
    for a in ["A1", "A2"]:
        want(advisory(a), 201)
    for d in ["d1", "d2", "d3"]:                 # d1, d2 belong to t1; d3 (t2) sorts after both
        want(scan(d, {"libz": "1.0.0"}), 200)
    for path, n, more in [("/exposures?limit=4", 4, False), ("/exposures?limit=3", 3, True), ("/exposures?limit=2&after=d1/A2", 2, False),
                          ("/exposures?limit=1&after=d2/A1", 1, False), ("/exposures?limit=2&deployment_id=d2", 2, False)]:
        r = want(get(path, T1), 200)
        eq((len(r.json["exposures"]), r.json["has_more"]), (n, more), f"{path} as t1, with t2's exposures sorting after")
    eq(want(get("/exposures?limit=4"), 200).json["has_more"], True, "control: ops does see that more follow")


@check("R102", "R70", "R72")
def limit_500_of_501():
    """§9 "limit (1 to 500, default 100)" """
    releases("libz", "1.0.0")
    want(scan("d1", {"libz": "1.0.0"}), 200)
    with ThreadPoolExecutor(10) as ex:
        for r in ex.map(lambda i: advisory(f"A{i:03}"), range(501)):
            want(r, 201)
    r = want(get("/exposures?limit=500"), 200)
    eq((len(r.json["exposures"]), r.json["has_more"]), (500, True), "501 open, limit=500")
    r = want(get("/exposures?limit=500&after=d1/A499"), 200)
    eq(([e["advisory_id"] for e in r.json["exposures"]], r.json["has_more"]), (["A500"], False), "the 501st")


@check("R103", "R69")
def an_empty_deployment_id_is_not_no_filter():
    """§9 "A deployment_id that is unknown, or is another team's to a team, is 404 not_found." """
    releases("libz", "1.0.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    for tok in [OPS, T1, T2]:
        for path in ["/exposures?deployment_id=", "/exposures?deployment_id=&limit=5", "/exposures?limit=5&deployment_id="]:
            want(get(path, tok), 404, "not_found", f"{path} as {tok}")


@check("R104", "R35", "R40")
def permission_comes_before_the_query():
    """§4 "A request is checked in this order, and the first failure is the response: the token, what the caller may do, ..." """
    want(get("/exposures?limit=0", FEED), 403, "forbidden")
    want(get("/exposures?deployment_id=ghost", SCAN), 403, "forbidden")
    want(get("/exposures?after=nonsense", FEED), 403, "forbidden")


@check("R105", "R10", "R22")
def plans_on_days_above_2_to_the_53():
    """§3 "A day d is in a deployment's windows when d mod 7 is one of its windows." """
    for base in [2 ** 53, 2 ** 63, 2 ** 70]:
        day = next(d for d in range(base + 1, base + 100) if d % 7 == 3 and int(float(d)) % 7 != 3)
        wrong_weekday = int(float(day)) % 7
        reset(fleet([dep("right", windows=[3]), dep("rounded", windows=[wrong_weekday])]))
        releases("libz", "1.0.0", "1.2.0")
        want(advisory("A1"), 201)
        for d in ["right", "rounded"]:
            want(scan(d, {"libz": "1.0.0"}), 200)
        eq(want(plan(day, 10), 201).json, {"plan": {"day": day, "slots": 10, "upgrades": [{"deployment_id": "right", "package": "libz", "version": "1.2.0"}]}},
           f"day {day}: mod 7 is 3; as a double it would be {wrong_weekday}")


@check("R105", "R10", "R87")
def a_huge_day_survives_export_and_import():
    """§1 "Days are integers and all arithmetic is exact." """
    for day in [2 ** 53 + 1, 2 ** 70 + 1]:
        reset()
        releases("libz", "1.0.0", "1.2.0")
        want(scan("d1", {"libz": "1.0.0"}), 200)
        want(advisory("A1", severity=95, day=day), 201)
        first = want(plan(day, 5, key="huge"), 201).json
        before = (summary(), all_exposures())
        raw = want(request("GET", "/_test/export"), 200).raw
        reset()
        want(request("POST", "/_test/import", raw=raw), 204)
        eq((summary(), all_exposures()), before, f"day {day} after export and import")
        eq((summary()["day"], all_exposures()[0]["fix_by"]), (day, day + 7), "exact values")
        eq(want(plan(day, 5, key="huge"), 201).json, first, "the remembered plan")
        want(release("tick", "0.0.1", day=day - 1), 409, "stale_time", "one below the restored day")


def _acts_as_feed(token, version):
    """None if a client that sends `token` as UTF-8 in the Authorization header is the feed, else what it got."""
    u = urlsplit(lib.BASE_URL)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
    try:
        body = json.dumps({"package": "libz", "version": version, "day": 0}).encode()
        c.putrequest("POST", "/releases")
        c.putheader("Content-Length", str(len(body)))
        c.putheader("Idempotency-Key", newkey())
        c.putheader("Authorization", b"Bearer " + token.encode("utf-8"))
        c.endheaders(body)
        r = c.getresponse()
        data = r.read()
        return None if r.status == 201 else f"{r.status} {data[:200].decode('utf-8', 'replace')}"
    finally:
        c.close()


@check("R106", "R46")
def tokens_with_spaces_symbols_and_non_ascii_are_taken_and_authenticate():
    """§5 "From then on the caller's old token is unknown and the new one acts as that caller." Lead's ruling: non-ASCII is accepted and authenticates sent as UTF-8."""
    wrong = []
    for i, token in enumerate(["a b+/=", "two  spaces", "t\u00f6k\u00e9n", "\u9375", "\U0001f511-key"]):
        reset()
        r = rotate(token, role="feed")
        if r.status != 200:
            wrong.append(f"{token!r}: expected 200, got {r!r}")
            continue
        problem = _acts_as_feed(token, f"1.0.{i}")
        if problem:
            wrong.append(f"{token!r}: the rotation answered 200, but the token sent as UTF-8 got {problem}")
    expect(not wrong, "\n      ".join(wrong))


@check("R106", "R43", "R35")
def a_token_no_header_can_carry_is_422():
    """§5 "the new one acts as that caller". Lead's ruling: control characters (below 0x20, and 0x7F) and leading or trailing whitespace are 422 validation_failed."""
    wrong = []
    for token in ["line\nbreak", "cr\rhere", "nul\x00here", "unit\x1fhere", "del\x7fhere", "tab\tinside", "trailing ", " leading", "trailing\t", "\tleading", " "]:
        reset()
        releases("libz", "0.0.1", day=5)
        for day, note in [(5, ""), (1, " (stale day: the body is checked first)")]:
            r = rotate(token, day=day, role="feed")
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{token!r}{note}: expected 422 validation_failed, got {r!r}")
                break
        else:
            r = release("libz", "0.0.2", day=5)
            if r.status != 201:
                wrong.append(f"{token!r}: refused, but the feed's old token stopped working: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R106", "R37")
def reset_takes_any_unique_non_empty_token():
    """§4 "Ids and tokens are unique non-empty strings." Lead's ruling: the POST /tokens restrictions do not apply to reset."""
    for token in ["trailing ", "tab\tinside", "t\u00f6k\u00e9n"]:
        body = fleet()
        body["teams"][1]["token"] = token
        want(request("POST", "/_test/reset", body), 204, note=f"reset with team token {token!r}")


@check("R107", "R28", "R37")
def a_bad_id_on_a_team_nothing_references():
    """§3 "Ids (team_id, deployment_id, advisory_id) match ^[A-Za-z0-9_.:-]{1,64}$." """
    before = deployment("d1")
    for bad in ["a b", "t" * 65, "t9\n", "t/9", ""]:
        body = fleet()
        body["teams"].append({"team_id": bad, "token": "tok-extra"})
        body["deployments"][0]["criticality"] = 1
        want(request("POST", "/_test/reset", body), 422, "validation_failed", f"team_id {bad!r}, referenced by no deployment")
        eq(deployment("d1"), before, "the refused reset changed nothing")
    body = fleet()
    body["teams"].append({"team_id": "t" * 64, "token": "tok-extra"})
    want(request("POST", "/_test/reset", body), 204, note="control: 64 characters are fine")


@check("R109", "R88")
def forgeries_of_a_remembered_response_alone():
    """§13 "An import of a document the service did not produce is 422 validation_failed and changes nothing." """
    releases("libz", "1.0.0", "1.2.0", day=1)
    want(advisory("A1", day=2), 201)
    targets = {}

    def keep(key, caller, r, status):
        expect(r.status == status, f"setup {key}: {r!r}")
        targets[key] = caller

    keep("r109-release", "feed", release("liby", "3.0.0", day=3, key="r109-release"), 201)
    keep("r109-refused-scan", "scanner", scan("d2", {"libz": "9.9.9"}, day=3, key="r109-refused-scan"), 409)
    keep("r109-scan", "scanner", scan("d1", {"libz": "1.0.0"}, day=4, key="r109-scan"), 200)
    keep("r109-ghost", "ops", rotate("x", day=4, key="r109-ghost", team_id="ghost"), 404)
    keep("r109-stale", "ops", plan(0, 1, key="r109-stale"), 409)
    keep("r109-plan", "ops", plan(7, 3, key="r109-plan"), 201)
    raw = want(request("GET", "/_test/export"), 200).raw
    doc = json.loads(raw)
    digest = next((f for f in schemes() if "state" in doc and f(doc["state"]) == doc.get("digest")), None)
    expect(digest is not None, "cannot recompute the export's digest from the document; this check needs a new way to build the forgeries")

    def rows(node, key):
        if isinstance(node, list):
            if key in node:
                yield node
            else:
                for x in node:
                    yield from rows(x, key)
        elif isinstance(node, dict):
            for x in node.values():
                yield from rows(x, key)

    other_status = {200: 409, 201: 409, 404: 409, 409: 200}
    other_caller = {"feed": "scanner", "scanner": "ops", "ops": "feed"}
    edits = []
    for key, caller in targets.items():
        found = list(rows(doc["state"], key))
        expect(found, f"the export holds no record under key {key}")

        def add(label, change_row, which, key=key):
            def fn(state):
                rs = list(rows(state, key))
                for row in (rs if which is None else [rs[which]]):
                    change_row(row)
            edits.append((f"{key}: {label}", fn))

        def set_status(row):
            for j, x in enumerate(row):
                if type(x) is int and x in other_status:
                    row[j] = other_status[x]

        def set_caller(row, caller=caller):
            row[row.index(caller)] = other_caller[caller]

        def set_key(row, key=key):
            row[row.index(key)] = key + "-forged"

        def set_body(row):
            for j, x in enumerate(row):
                if isinstance(x, str) and x.startswith("{"):
                    row[j] = x[:-1] + ',"forged":1}'

        for n, row in enumerate(found):
            where = f"in record {n + 1} of {len(found)}"
            add(f"status {where}", set_status, n)
            add(f"caller {where}", set_caller, n)
            add(f"key {where}", set_key, n)
            if any(isinstance(x, str) and x.startswith("{") for x in row):
                add(f"response body {where}", set_body, n)
        if len(found) > 1:                        # the same remembered response, edited in every place it is stored
            add("status in every record", set_status, None)
            add("caller in every record", set_caller, None)
    wrong = []
    for label, fn in edits:
        bad = copy.deepcopy(doc)
        fn(bad["state"])
        expect(bad["state"] != doc["state"], f"{label}: edited nothing")
        bad["digest"] = digest(bad["state"])
        r = request("POST", "/_test/import", bad)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{label}: {r!r}")
            want(request("POST", "/_test/import", raw=raw), 204, note="restore after an accepted forgery")
    expect(len(edits) >= 30, f"only {len(edits)} forgeries were built")
    expect(not wrong, f"{len(wrong)} of {len(edits)} forgeries were not refused:\n      " + "\n      ".join(wrong[:12]))
    want(request("POST", "/_test/import", raw=raw), 204, note="control: the unedited export imports")


@check("R110", "R88", "R87")
def a_refused_import_changes_no_token_key_or_plan():
    """§13 "An import of a document the service did not produce is 422 validation_failed and changes nothing." """
    other = fleet()
    other.update(feed_token="other-feed", ops_token="other-ops")
    reset(other)
    want(release("libq", "1.0.0", day=2, token="other-feed", key="other-key"), 201)
    want(plan(9, 1, token="other-ops"), 201)
    foreign = json.loads(want(request("GET", "/_test/export"), 200).raw)
    digest = next((f for f in schemes() if "state" in foreign and f(foreign["state"]) == foreign.get("digest")), None)

    reset()
    releases("libz", "1.0.0", "1.2.0", day=1)
    want(advisory("A1", day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    want(rotate("feed-2", day=5, role="feed"), 200)
    kept = want(release("libk", "1.0.0", day=6, token="feed-2", key="kept"), 201).json
    planned = want(plan(7, 3, key="kept-plan"), 201).json
    before = (summary(), all_exposures(), [deployment(d) for d in ["d1", "d2", "d3"]])

    bad_digest = copy.deepcopy(foreign)
    if "digest" in bad_digest:
        bad_digest["digest"] = "0" * len(str(bad_digest["digest"]))
    docs = [("malformed JSON", b'{"state": '), ("another world's export with a wrong digest", json.dumps(bad_digest).encode())]
    if digest:
        late = copy.deepcopy(foreign)
        late["state"]["highest_day"] = 1          # below what that world accepted
        late["digest"] = digest(late["state"])
        docs.append(("another world's export, forged below its plan day, digest recomputed", json.dumps(late).encode()))
        extra = copy.deepcopy(foreign)
        extra["state"]["zz_unknown"] = []
        extra["digest"] = digest(extra["state"])
        docs.append(("another world's export with an unknown section, digest recomputed", json.dumps(extra).encode()))
    for label, data in docs:
        want(request("POST", "/_test/import", raw=data), 422, "validation_failed", label)
        eq((summary(), all_exposures(), [deployment(d) for d in ["d1", "d2", "d3"]]), before, f"{label}: summary, exposures, deployments")
        for tok in ["feed-2", SCAN, T1, T2, OPS]:
            expect(get("/summary", tok).status != 401, f"{label}: token {tok} stopped working")
        for tok in [FEED, "other-feed", "other-ops"]:
            want(get("/summary", tok), 401, "unauthenticated", f"{label}: token {tok}")
        want(rotate(FEED, day=7, role="scanner"), 409, "token_taken", f"{label}: the rotated-out token is still in the history")
        eq(want(release("libk", "1.0.0", day=6, token="feed-2", key="kept"), 201).json, kept, f"{label}: remembered release")
        want(release("libk", "2.0.0", day=7, token="feed-2", key="kept"), 409, "idempotency_key_reuse", f"{label}: remembered key with another body")
        eq(want(plan(7, 3, key="kept-plan"), 201).json, planned, f"{label}: remembered plan")
        want(plan(7, 3), 409, "already_planned", f"{label}: the plan for day 7")
    want(plan(9, 1), 201, note="the refused documents' plan for day 9 did not arrive")
    want(release("libq", "1.0.0", day=9, token="feed-2", key="other-key"), 201, note="nor did their release or their key")
    want(rotate("other-feed", day=9, role="feed"), 200, note="nor did their token history")


@check("R116", "R79")
def idempotency_key_length_is_counted_in_characters():
    """§12 "require an Idempotency-Key header of 1 to 200 characters; a missing or invalid one is 422 validation_failed." """
    u = urlsplit(lib.BASE_URL)

    def send(key, version):
        c = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
        try:
            body = json.dumps({"package": "libz", "version": version, "day": 0}).encode()
            c.putrequest("POST", "/releases")
            c.putheader("Content-Length", str(len(body)))
            c.putheader("Authorization", "Bearer " + FEED)
            c.putheader("Idempotency-Key", key.encode("utf-8"))
            c.endheaders(body)
            r = c.getresponse()
            return r.status, json.loads(r.read())
        finally:
            c.close()

    wrong = []
    for i, ch in enumerate(["é", "鍵", "\U0001f511"]):
        size = len(ch.encode())
        status, first = send(ch * 200, f"1.{i}.0")
        if status != 201:
            wrong.append(f"200 x {ch!r} ({200 * size} bytes as UTF-8): expected 201, got {status} {first}")
        elif send(ch * 200, f"1.{i}.0") != (201, first):
            wrong.append(f"200 x {ch!r}: accepted, but the repeat is not the first response again")
        status, resp = send(ch * 201, f"2.{i}.0")
        if status != 422 or resp.get("error", {}).get("code") != "validation_failed":
            wrong.append(f"201 x {ch!r}: expected 422 validation_failed, got {status} {resp}")
    expect(not wrong, "\n      ".join(wrong))
