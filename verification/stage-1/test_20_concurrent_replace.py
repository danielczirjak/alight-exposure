"""R117: two imports, or an import and a reset, in flight together.

§1: the rules "apply to all operations, including concurrent requests and retries". §13: "A successful import returns 204.
After an import, the service behaves as the exporting one would have." So once both have answered 204, the state is
exactly one of the two, the one that came last, and never a mix or what was there before.
"""
import json
import random
import threading
import time

from lib import *


def canonical(raw):
    return json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"))


def export():
    return want(request("GET", "/_test/export", timeout=30), 200).raw


def world(tag, day, deployments, releases_n, advisories_n):
    """Build a world unlike the others in every section; return (export bytes, its summary)."""
    reset(fleet([dep(f"{tag}{i:02}", crit=1 + i % 5) for i in range(deployments)]))
    releases("libz", "1.0.0", "1.2.0", day=day)
    for i in range(advisories_n):
        want(advisory(f"{tag}-A{i:02}", severity=10, day=day), 201)
    for i in range(deployments):
        want(scan(f"{tag}{i:02}", {"libz": "1.0.0"}, day=day), 200)
    for i in range(releases_n):
        want(release(f"{tag}-bulk", f"1.0.{i}", day=day), 201)
    want(plan(day, 7), 201)
    return export(), summary()


def run_rounds(label, contenders, before, rounds, seed):
    """contenders: two of (name, path, body bytes, export of the state it must produce, its summary)."""
    r = random.Random(seed)
    before_raw, before_summary = before
    allowed = [before_summary, contenders[0][4], contenders[1][4]]
    winners = {c[0]: 0 for c in contenders}
    overlapped = 0
    took = {}
    for c in contenders:                                    # how long each takes alone, to aim the faster one inside the slower
        want(request("POST", "/_test/import", raw=before_raw, timeout=30), 204)
        took[c[0]] = want(request("POST", c[1], raw=c[2], timeout=30), 204).seconds
    slow, fast = sorted(contenders, key=lambda c: -took[c[0]])
    for rnd in range(rounds):
        want(request("POST", "/_test/import", raw=before_raw, timeout=30), 204)
        stop, odd, spans = threading.Event(), [], {}

        def reader():
            while not stop.is_set():
                resp = get("/summary")
                if resp.status != 200 or resp.json not in allowed:
                    odd.append(repr(resp))
                    return
                time.sleep(0.01)

        def send(c, delay):
            time.sleep(delay)
            t0 = time.monotonic()
            resp = request("POST", c[1], raw=c[2], timeout=30)
            spans[c[0]] = (t0, time.monotonic(), resp)

        # the slower call starts first and the faster one is sent somewhere inside it; every fifth round sends the
        # second only well after the first has answered, in alternating order, to pin "the later one wins"
        if rnd % 5 == 4:
            first, second = contenders if rnd % 2 else contenders[::-1]
            delays = (0.0, took[first[0]] * 3 + 1.0)
        else:
            first, second = slow, fast
            delays = (0.0, r.random() * 0.85 * took[slow[0]])
        readers = [threading.Thread(target=reader) for _ in range(2)]
        senders = [threading.Thread(target=send, args=(first, delays[0])), threading.Thread(target=send, args=(second, delays[1]))]
        for t in readers + senders:
            t.start()
        for t in senders:
            t.join()
        stop.set()
        for t in readers:
            t.join()

        where = f"{label}, round {rnd}"
        for name, (_, _, resp) in spans.items():
            want(resp, 204, note=f"{where}: {name}")
        expect(not odd, f"{where}: a GET /summary during the two calls saw a state that is none of before, {contenders[0][0]}, {contenders[1][0]}: {odd[0] if odd else ''}")
        got = canonical(export())
        match = [c[0] for c in contenders if canonical(c[3]) == got]
        if not match:
            was = "the state from before both calls" if got == canonical(before_raw) else "a document that is neither"
            raise Failure(f"{where}: both answered 204, and the export afterwards is {was}; summary {summary()}, "
                          f"{contenders[0][0]} {contenders[0][4]}, {contenders[1][0]} {contenders[1][4]}")
        winner = match[0]
        winners[winner] += 1
        eq(summary(), next(c[4] for c in contenders if c[0] == winner), f"{where}: the summary belongs to the same world as the export")
        (a, (a0, a1, _)), (b, (b0, b1, _)) = spans.items()
        if a1 < b0:
            eq(winner, b, f"{where}: {a} had answered 204 before {b} was sent, so {b} must be last")
        elif b1 < a0:
            eq(winner, a, f"{where}: {b} had answered 204 before {a} was sent, so {a} must be last")
        else:
            overlapped += 1
    expect(overlapped >= rounds // 3, f"{label}: only {overlapped} of {rounds} rounds had both calls in flight at once; the run proves nothing")
    for name, _, _, doc, doc_summary in contenders:         # and each document still imports and re-exports as itself
        want(request("POST", "/_test/import", raw=doc, timeout=30), 204)
        expect(canonical(export()) == canonical(doc), f"{label}: {name} does not re-export identically after the rounds")
        eq(summary(), doc_summary, f"{label}: summary of {name}")


@check("R117", "R87", "R9")
def two_imports_in_flight_together():
    a_doc, a_sum = world("a", 11, 40, 700, 12)
    b_doc, b_sum = world("b", 22, 25, 450, 20)
    c_doc, c_sum = world("c", 33, 5, 40, 3)
    run_rounds("two imports", [("import A", "/_test/import", a_doc, a_doc, a_sum), ("import B", "/_test/import", b_doc, b_doc, b_sum)],
               (c_doc, c_sum), rounds=25, seed=117)


@check("R117", "R87", "R36", "R9")
def an_import_and_a_reset_in_flight_together():
    a_doc, a_sum = world("a", 11, 40, 700, 12)
    c_doc, c_sum = world("c", 33, 5, 40, 3)
    body = fleet([dep(f"r{i:03}", crit=2) for i in range(300)])
    reset(body)
    r_doc, r_sum = export(), summary()
    run_rounds("import and reset", [("import A", "/_test/import", a_doc, a_doc, a_sum), ("reset", "/_test/reset", json.dumps(body).encode(), r_doc, r_sum)],
               (c_doc, c_sum), rounds=25, seed=118)
