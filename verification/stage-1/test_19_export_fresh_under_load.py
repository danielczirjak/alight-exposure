"""An export requested after a write was answered holds that write, also while other exports are being built.

§13: "GET /_test/export returns a JSON document from which POST /_test/import restores the service: ... and the completed
responses of §12." A service that lets one serialisation serve several export requests must not hand a later request a
document captured before that request was sent.
"""
import threading

from lib import *


@check("R86", "R95", "R9", "R16")
def an_export_sent_after_a_201_holds_that_write_while_other_exports_are_in_flight():
    deps = [dep(f"d{i:03}") for i in range(300)]
    reset(fleet(deps))
    releases("libz", "1.0.0", "1.2.0", day=1)
    want(advisory("A1", day=1), 201)
    for d in deps:
        want(scan(d["deployment_id"], {"libz": "1.0.0"}, day=1), 200)
    for day in range(2, 62):                      # sixty full plans, so that building a document takes a while
        want(plan(day, 1000), 201)
    stop, failures, background = threading.Event(), [], [0]

    def keep_exporting():
        while not stop.is_set():
            r = request("GET", "/_test/export")
            if r.status != 200:
                failures.append(f"background export: {r!r}")
                return
            background[0] += 1

    stale, checked = [], [0]

    def write_then_export(w):
        for i in range(60):
            key = f"fresh-under-load-{w}-{i}-end"
            r = release("fresh", f"{w}.0.{i}", day=61, key=key)
            if r.status != 201:
                failures.append(repr(r))
                return
            e = request("GET", "/_test/export")
            if e.status != 200:
                failures.append(f"export: {e!r}")
                return
            checked[0] += 1
            if key.encode() not in e.raw:
                stale.append(key)

    bg = [threading.Thread(target=keep_exporting) for _ in range(6)]
    for t in bg:
        t.start()
    ws = [threading.Thread(target=write_then_export, args=(w,)) for w in range(4)]
    for t in ws:
        t.start()
    for t in ws:
        t.join()
    stop.set()
    for t in bg:
        t.join()
    expect(not failures, f"{failures[:3]}")
    expect(background[0] >= 10, f"only {background[0]} exports ran alongside; the run proves nothing")
    expect(not stale, f"{len(stale)} of {checked[0]} exports, each sent after its write's 201 had arrived, do not hold that write, e.g. {stale[:4]}")
