"""Writes racing an import. The import is the linearisation point: a write answered 200/201 is either fully in the
post-import state or fully replaced by it, never half-applied (§1: the rules "apply to all operations, including
concurrent requests"; §13: "After an import, the service behaves as the exporting one would have").

What a client can know: a write answered before the import was sent is before it, and a write sent after the 204 arrived
is after it. A write that overlaps the import may fall on either side, but all of it on the same side: its record, the
exposures it opened and its remembered response.
"""
import threading
import time

from lib import *

N_DEPS = 300
N_ADV = 60


@check("R87", "R9", "R95", "R112")
def writes_racing_an_import_fall_wholly_on_one_side():
    deps = [dep(f"d{i:03}") for i in range(N_DEPS)]
    reset(fleet(deps))
    releases("libz", "1.0.0", day=5)
    for i in range(N_ADV):
        want(advisory(f"A{i:02}", day=5), 201)
    for i in range(150):                                  # bulk, so that the import takes long enough to overlap
        want(scan(f"d{i:03}", {"libz": "1.0.0"}, day=5), 200)
    for i in range(1500):
        want(release("bulk", f"1.0.{i}", day=5), 201)
    base = want(request("GET", "/_test/export"), 200).raw

    overlapped_total = before_total = after_total = 0
    for rnd in range(4):
        want(request("POST", "/_test/import", raw=base, timeout=30), 204)
        writes, lock, stop = [], threading.Lock(), threading.Event()
        free = iter(range(150, N_DEPS))

        def worker(w):
            n = 0
            while not stop.is_set():
                n += 1
                did = None
                if n % 2 == 0:
                    with lock:
                        i = next(free, None)
                    did = f"d{i:03}" if i is not None else None
                if did:
                    path, token = f"/deployments/{did}/scans", SCAN
                    body = {"day": 5, "packages": [{"package": "libz", "version": "1.0.0"}]}
                else:
                    path, token = "/advisories", FEED
                    body = adv_body(f"L{rnd}-{w}-{n}", package="nobody", day=5)
                key = f"race-{rnd}-{w}-{n}"
                t0 = time.monotonic()
                r = request("POST", path, body, token=token, key=key)
                t1 = time.monotonic()
                with lock:
                    writes.append({"path": path, "token": token, "body": body, "key": key, "did": did, "t0": t0, "t1": t1, "r": r})
                time.sleep(0.04)

        ts = [threading.Thread(target=worker, args=(w,)) for w in range(6)]
        for t in ts:
            t.start()
        time.sleep(0.5)
        sent = time.monotonic()
        imported = request("POST", "/_test/import", raw=base, timeout=30)
        done = time.monotonic()
        time.sleep(0.5)
        stop.set()
        for t in ts:
            t.join()
        want(imported, 204)

        wrong = []
        for x in writes:
            r = x["r"]
            if r.status != (200 if x["did"] else 201):
                wrong.append(f"{x['key']} {x['path']}: answered {r!r}")
                continue
            # same key, same path, a stale day: idempotency_key_reuse if the response is remembered, stale_time if not
            probe = post(x["path"], {**x["body"], "day": 0}, x["token"], x["key"])
            if probe.code not in ("idempotency_key_reuse", "stale_time"):
                wrong.append(f"{x['key']}: probe answered {probe!r}")
                continue
            remembered = probe.code == "idempotency_key_reuse"
            if x["did"]:
                d = deployment(x["did"])
                opened = len(want(get(f"/exposures?deployment_id={x['did']}&limit=500"), 200).json["exposures"])
                parts = {"remembered response": remembered, "packages": bool(d["packages"]), "last_scan_day": d["last_scan_day"] is not None,
                         f"its {N_ADV} exposures": opened == N_ADV}
                if opened not in (0, N_ADV):
                    wrong.append(f"{x['key']}: {opened} of the scan's {N_ADV} exposures are open")
                    continue
            else:
                parts = {"remembered response": remembered, "advisory": get(f"/advisories/{x['body']['advisory_id']}").status == 200}
            if len(set(parts.values())) != 1:
                wrong.append(f"{x['key']} {x['path']} is half-applied: {parts}")
                continue
            x["present"] = remembered
            if x["t1"] < sent and remembered:
                wrong.append(f"{x['key']}: answered before the import was sent, yet it is in the post-import state")
            if x["t0"] > done and not remembered:
                wrong.append(f"{x['key']}: sent after the import's 204 had arrived, yet it is gone")
            overlapped_total += x["t0"] < done and x["t1"] > sent
            before_total += not remembered
            after_total += remembered
        judged = [x for x in writes if "present" in x]
        kept = [x for x in judged if x["present"]]
        gone = [x for x in judged if not x["present"]]
        if kept and gone:
            first_kept_answer = min(x["t1"] for x in kept)
            for y in gone:
                if y["t0"] > first_kept_answer:
                    wrong.append(f"{y['key']} is gone, yet it was sent after a write that survived had already been answered: no single linearisation point")
                    break
        expect(not wrong, f"round {rnd}, {len(writes)} writes, import took {imported.seconds:.2f}s:\n      " + "\n      ".join(wrong[:8]))
    expect(before_total and after_total and overlapped_total,
           f"the race proved too little: {before_total} replaced, {after_total} kept, {overlapped_total} overlapped an import")
