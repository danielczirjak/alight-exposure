"""The stage-1 structural and refused-import forgery checks (R88, R110), retargeted to the stage-2 export layout without naming its sections.

test_07 changes every scalar. Here rows are dropped and duplicated in every list, a section is added, and a refused import is checked to have changed nothing.
"""
import copy
import hashlib
import json

from lib import *


def seal_of(doc):
    for sk in (True, False):
        for sep in [(",", ":"), (", ", ": ")]:
            for asc in (True, False):
                f = lambda o, s=sk, p=sep, a=asc: hashlib.sha256(json.dumps(o, sort_keys=s, separators=p, ensure_ascii=a).encode()).hexdigest()
                if "state" in doc and f(doc["state"]) == doc.get("digest"):
                    return f
    raise Failure("cannot recompute the export's seal from the document; this check needs a new way to build a validly sealed forgery")


def build():
    releases("libz", "1.0.0", "1.2.0", "1.3.0", day=1)
    releases("libz", "1.0", "2.0", day=1, eco="heron")
    want(advisory("A1", day=2), 201)
    want(advisory("A2", ranges=[rng(None, "2.0")], day=2, eco="heron"), 201)
    want(scan("d1", {"libz": "1.0.0", "heron/libz": "1.0"}, day=4), 200)
    want(scan("d3", {"heron/libz": "1.0"}, day=4), 200)
    want(change("d1", day=5, criticality=5), 200)
    want(exploited("A1", day=6), 200)
    want(rotate("feed-2", day=6, role="feed"), 200)
    want(yank("libz", "1.3.0", day=6, token="feed-2"), 200)
    want(freeze("d3", 9, 11, day=6), 201)
    planned = want(plan(7, 3, key="kept-plan"), 201)
    return want(request("GET", "/_test/export", timeout=30), 200).raw, planned


@check("T26", "R88")
def dropped_and_duplicated_rows_and_an_added_section_are_refused():
    raw, _ = build()
    doc = json.loads(raw)
    seal = seal_of(doc)

    def lists(node, path=()):
        if isinstance(node, dict):
            for k, v in node.items():
                yield from lists(v, path + (k,))
        elif isinstance(node, list):
            if node and all(isinstance(x, (list, dict)) for x in node):
                yield path
            for i, v in enumerate(node):
                if len(path) < 2:
                    yield from lists(v, path + (i,))

    edits = []
    for path in lists(doc["state"]):
        if len(path) == 1:
            edits.append((f"last row of {path[0]} dropped", path, lambda xs: xs.pop()))
            edits.append((f"last row of {path[0]} duplicated", path, lambda xs: xs.append(copy.deepcopy(xs[-1]))))
    expect(len(edits) >= 12, f"only {len(edits)} row edits could be built")
    wrong = []
    for label, path, fn in edits + [("an unnamed section added", None, None)]:
        bad = copy.deepcopy(doc)
        if path is None:
            bad["state"]["zz_unknown"] = []
        else:
            fn(bad["state"][path[0]])
        bad["digest"] = seal(bad["state"])
        r = request("POST", "/_test/import", bad, timeout=30)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{label}: {r!r}")
            want(request("POST", "/_test/import", raw=raw, timeout=30), 204, note="restore after an accepted forgery")
    expect(not wrong, f"{len(wrong)} of {len(edits) + 1} forgeries were not refused:\n      " + "\n      ".join(wrong[:12]))


@check("T26", "T40", "R110")
def a_refused_import_changes_no_token_key_plan_yank_or_freeze():
    other = fleet()
    other.update(feed_token="other-feed", ops_token="other-ops")
    reset(other)
    want(release("libq", "1.0.0", day=2, token="other-feed", key="other-key"), 201)
    foreign = json.loads(want(request("GET", "/_test/export", timeout=30), 200).raw)
    seal = seal_of(foreign)
    reset()
    _, planned = build()
    before = (summary(), all_exposures(), [deployment(d) for d in ["d1", "d2", "d3"]])
    bad_seal = {**foreign, "digest": "0" * 64}
    extra = copy.deepcopy(foreign)
    extra["state"]["zz_unknown"] = []
    extra["digest"] = seal(extra["state"])
    for label, data in [("malformed JSON", b'{"state": '), ("another world with a wrong seal", json.dumps(bad_seal).encode()), ("another world with an unknown section", json.dumps(extra).encode())]:
        want(request("POST", "/_test/import", raw=data, timeout=30), 422, "validation_failed", label)
        eq((summary(), all_exposures(), [deployment(d) for d in ["d1", "d2", "d3"]]), before, f"{label}: reads")
        want(get("/summary", "other-ops"), 401, "unauthenticated", f"{label}: the other world's ops token")
        want(rotate(FEED, day=7, role="scanner"), 409, "token_taken", f"{label}: token history")
        again = plan(7, 3, key="kept-plan")
        eq((again.status, again.raw), (planned.status, planned.raw), f"{label}: the remembered plan")
        want(yank("libz", "1.3.0", day=7, token="feed-2"), 409, "already_yanked", f"{label}: the yank")
    u = want(plan(10, 50), 201).json["plan"]["upgrades"]
    expect(not any(x["deployment_id"] == "d3" for x in u), f"d3 is still frozen on day 10: {u}")


@check("T25", "T26", "R88")
def a_stage_1_document_holding_what_stage_1_cannot_hold_is_refused():
    """"also accepts a document exported by the stage-1 service. Every package in it is in plain." Stage 1 answers an ecosystem field with 422 and has no /yanks or /freezes, so no export of it holds these."""
    import pathlib
    doc = json.loads((pathlib.Path(__file__).resolve().parent / "fixtures" / "stage1.json").read_text())["export"]
    seal = seal_of(doc)
    compact = lambda o: hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    log, kept = doc["state"]["_log"], doc["state"]["remembered"]
    first = next(r for r in log if r[2] == "/releases" and r[4] == 201)
    row = next(r for r in kept if r[1] == first[1])
    expect(row[3] == compact(first[3]), "the recorded body hash is sha256 of the canonical body; this check needs updating if that changed")

    def with_ecosystem():
        bad = copy.deepcopy(doc)
        r = next(x for x in bad["state"]["_log"] if x[1] == first[1])
        r[3] = {**r[3], "ecosystem": "wren"}
        next(x for x in bad["state"]["remembered"] if x[1] == first[1])[3] = compact(r[3])
        return bad

    def with_row(path, body, status, answer):
        bad = copy.deepcopy(doc)
        caller = "feed" if path == "/yanks" else "ops"
        text = json.dumps(answer, separators=(",", ":"))
        bad["state"]["_log"].append([caller, "forged-row", path, body, status, text])
        bad["state"]["remembered"].append([caller, "forged-row", path, compact(body), status])
        return bad

    cases = [("a release body carrying ecosystem wren", with_ecosystem()),
             ("an added POST /yanks row", with_row("/yanks", {"package": "libz", "version": "1.3.0", "day": 9}, 200, {"yank": {"ecosystem": "plain", "package": "libz", "version": "1.3.0", "day": 9}})),
             ("an added POST /freezes row", with_row("/freezes", {"deployment_id": "d1", "from": 10, "until": 12, "day": 9}, 201, {"freeze": {"deployment_id": "d1", "from": 10, "until": 12, "day": 9}}))]
    wrong = []
    for label, bad in cases:
        bad["digest"] = seal(bad["state"])
        r = request("POST", "/_test/import", bad, timeout=30)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{label}, seal recomputed: expected 422 validation_failed, got {r!r}")
            reset()
    expect(not wrong, "\n      ".join(wrong))
