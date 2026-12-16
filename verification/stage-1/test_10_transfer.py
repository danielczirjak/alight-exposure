"""§13 export and import, including altered and foreign documents."""
import copy
import json
import random

from lib import *


def populate():
    """A world with every kind of state. Returns the recorded idempotent requests."""
    sent = []

    def do(label, path, body, token, status):
        key = f"x-{label}"
        r = request("POST", path, body, token=token, key=key)
        expect(r.status == status, f"setup {label}: {r!r}")
        sent.append((label, path, body, token, key, r.status, r.json))

    do("rel1", "/releases", {"package": "libz", "version": "1.0.0", "day": 1}, FEED, 201)
    do("rel2", "/releases", {"package": "libz", "version": "1.2.0", "day": 1}, FEED, 201)
    do("adv1", "/advisories", adv_body("A1", day=2), FEED, 201)
    do("adv2", "/advisories", adv_body("A2", ranges=[rng(None, None)], severity=95, day=2), FEED, 201)
    do("scan1", "/deployments/d1/scans", {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"}]}, SCAN, 200)
    do("scan3", "/deployments/d3/scans", {"day": 4, "packages": [{"package": "libz", "version": "1.2.0"}]}, SCAN, 200)
    do("bad-scan", "/deployments/d2/scans", {"day": 4, "packages": [{"package": "libz", "version": "3.0.0"}]}, SCAN, 409)
    do("rel3", "/releases", {"package": "libz", "version": "3.0.0", "day": 5}, FEED, 201)
    do("flag", "/advisories/A1/exploited", {"day": 9}, FEED, 200)
    do("change", "/deployments/d1/changes", {"day": 10, "criticality": 5, "windows": [1, 4]}, OPS, 200)
    do("tok-feed", "/tokens", {"role": "feed", "token": "feed-2", "day": 10}, OPS, 200)
    do("tok-team", "/tokens", {"team_id": "t1", "token": "team1-2", "day": 10}, OPS, 200)
    do("plan", "/plans", {"day": 15, "slots": 7}, OPS, 201)
    do("stale", "/plans", {"day": 3, "slots": 7}, OPS, 409)
    return sent


def view():
    return {"summary": summary(), "exposures": all_exposures(),
            "deployments": [deployment(d) for d in ["d1", "d2", "d3"]],
            "advisories": [want(get(f"/advisories/{a}"), 200).json for a in ["A1", "A2"]],
            "team1": all_exposures("team1-2"), "team2": all_exposures(T2)}


def export():
    r = want(request("GET", "/_test/export"), 200, note="GET /_test/export without a token")
    expect(r.json is not None, "export is not a JSON document")
    return r.json


def behaves_like_the_exporter(sent, before):
    eq(view(), before, "every read is as the exporter answered it")
    current = {FEED: "feed-2"}
    for label, path, body, token, key, status, response in sent:
        r = request("POST", path, body, token=current.get(token, token), key=key)
        eq((r.status, r.json), (status, response), f"replay of {label} after import")
    want(release("libz", "4.0.0", day=14, token="feed-2"), 409, "stale_time", "highest accepted day is restored")
    want(release("libz", "4.0.0", day=15, token=FEED), 401, "unauthenticated", "rotated-away token stays unknown")
    want(rotate(FEED, day=15, role="scanner"), 409, "token_taken", "token history is restored")
    want(rotate(T1, day=15, team_id="t2"), 409, "token_taken", "team token history is restored")
    want(plan(15, 1), 409, "already_planned", "plans per day are restored")
    want(exploited("A1", day=15, token="feed-2"), 409, "already_exploited", "flags are restored")
    want(release("libz", "1.0.0", day=15, token="feed-2"), 409, "already_released", "releases are restored")
    want(request("POST", "/releases", {"package": "libz", "version": "8.0.0", "day": 15}, token="feed-2", key="x-rel1"),
         409, "idempotency_key_reuse", "remembered keys are restored with their bodies")
    want(scan("d1", {"libz": "1.0.0"}, day=40), 200)
    e = [x for x in all_exposures() if (x["deployment_id"], x["advisory_id"]) == ("d1", "A1")][0]
    eq((e["opened_day"], e["fix_by"]), (4, 34), "opened_day and fix_by are restored, not recomputed")


@check("R86", "R87")
def round_trip_over_another_world():
    sent = populate()
    before = view()
    doc = export()
    reset(fleet([dep("zz", "t9", 1, [0])], teams=["t9"]))
    r = want(request("POST", "/_test/import", doc), 204)
    expect(r.seconds < 10, f"import took {r.seconds:.2f}s")
    want(get("/deployments/zz"), 404, "not_found", "import replaces the previous world")
    behaves_like_the_exporter(sent, before)


@check("R86", "R87")
def export_is_a_snapshot_and_can_be_imported_twice():
    sent = populate()
    before = view()
    doc = export()
    want(scan("d1", {}, day=50), 200)
    want(advisory("A3", day=50, token="feed-2"), 201)
    want(request("POST", "/_test/import", doc), 204)
    want(get("/advisories/A3"), 404, "not_found", "state after the export is gone")
    eq(view(), before, "first import")
    want(plan(99, 3), 201)
    want(request("POST", "/_test/import", doc), 204)
    behaves_like_the_exporter(sent, before)


@check("R87")
def export_changes_nothing():
    populate()
    before = view()
    export()
    eq(view(), before, "GET /_test/export is a read")


@check("R87")
def empty_world_round_trip():
    doc = export()
    releases("libz", "1.0.0", day=77)
    want(request("POST", "/_test/import", doc), 204)
    eq(summary()["day"], 0, "day of an empty export")
    want(release("libz", "1.0.0", day=0), 201)


def leaves(node, path=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from leaves(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from leaves(v, path + (i,))
    else:
        yield path, node


def altered(value):
    if isinstance(value, bool):
        return [not value]
    if isinstance(value, int):
        return [value + 1]
    if isinstance(value, float):
        return [value + 1]
    if value is None:
        return [0]
    out = []
    if value:
        for i in {0, len(value) // 2, len(value) - 1}:
            c = value[i]
            out.append(value[:i] + ("7" if c != "7" else "8") + value[i + 1:])
    out.append(value + "x")
    return out


def put(doc, path, value):
    if not path:
        return value
    o = doc
    for p in path[:-1]:
        o = o[p]
    o[path[-1]] = value
    return doc


def refuse(label, payload, before, wrong):
    r = request("POST", "/_test/import", raw=payload)
    if (r.status, r.code) != (422, "validation_failed"):
        wrong.append(f"{label}: expected 422 validation_failed, got {r!r}")
        return False
    if (summary(), all_exposures()) != before:
        wrong.append(f"{label}: answered 422 but state changed")
        return False
    return True


@check("R88")
def malformed_and_foreign_documents():
    populate()
    before = (summary(), all_exposures())
    wrong = []
    for raw in [b"", b"{", b"null", b"[]", b"{}", b"42", b'"export"', b'{"teams":[]}',
                json.dumps(fleet()).encode(), b'{"state":{},"digest":""}', b"\xff\xfe"]:
        refuse(f"body {raw[:60]!r}", raw, before, wrong)
    expect(not wrong, "\n      ".join(wrong))


@check("R88")
def every_kind_of_alteration_is_refused():
    populate()
    doc = export()
    before = (summary(), all_exposures())
    all_leaves = list(leaves(doc))
    r = random.Random(7)
    sample = all_leaves if len(all_leaves) <= 250 else r.sample(all_leaves, 250)
    wrong, tried = [], 0
    for path, value in sample:
        for new in altered(value):
            bad = put(copy.deepcopy(doc), path, new)
            tried += 1
            if not refuse(f"{'/'.join(map(str, path))}: {value!r} -> {new!r}"[:300], json.dumps(bad).encode(), before, wrong):
                want(request("POST", "/_test/import", doc), 204)
            if len(wrong) >= 10:
                break
        if len(wrong) >= 10:
            break
    if isinstance(doc, dict):
        for k in list(doc):
            bad = {x: v for x, v in doc.items() if x != k}
            tried += 1
            if not refuse(f"top-level {k!r} removed", json.dumps(bad).encode(), before, wrong):
                want(request("POST", "/_test/import", doc), 204)
        if not refuse("top-level field added", json.dumps({**doc, "zz_unknown": 1}).encode(), before, wrong):
            want(request("POST", "/_test/import", doc), 204)
    text = json.dumps(doc).encode()
    refuse("truncated document", text[:len(text) * 2 // 3], before, wrong)
    expect(not wrong, f"after {tried} alterations of a produced export:\n      " + "\n      ".join(wrong))
