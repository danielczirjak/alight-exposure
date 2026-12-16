"""T25, T40, T41: a document exported by the stage-1 service, imported here.

fixtures/stage1.json was recorded from stage-1 as signed off (46d5a61): the export, every request that built it and the
exact response each got. Regenerate with fixtures/make_stage1_fixture.py.
"""
import copy
import hashlib
import json
import pathlib

from lib import *

FIX = json.loads((pathlib.Path(__file__).resolve().parent / "fixtures" / "stage1.json").read_text())
TOK = FIX["tokens"]


def load():
    want(request("POST", "/_test/import", FIX["export"], timeout=30), 204, note="import of the stage-1 export")


def with_ecosystem(path, body):
    b = copy.deepcopy(body)
    if "deployment" in b:
        b["deployment"]["packages"] = [{"ecosystem": "plain", **p} for p in b["deployment"]["packages"]]
    if "advisory" in b:
        b["advisory"]["ecosystem"] = "plain"
    if "exposures" in b:
        b["exposures"] = [{**e, "ecosystem": "plain"} for e in b["exposures"]]
    return b


def replay_all(when):
    wrong = []
    for x in FIX["requests"]:
        r = request("POST", x["path"], x["body"], token=TOK[x["caller"]], key=x["key"])
        if (r.status, r.json) != (x["status"], x["response"]):
            wrong.append(f"{x['label']}: stage 1 answered {x['status']} {json.dumps(x['response'])}; {when} got {r!r}")
    expect(not wrong, f"{len(wrong)} of {len(FIX['requests'])} completed responses are not repeated as they were:\n      " + "\n      ".join(wrong[:8]))


@check("T25")
def every_read_is_as_stage_1_answered_it_with_plain_packages():
    load()
    for path, body in FIX["reads"].items():
        eq(want(get(path), 200).json, with_ecosystem(path, body), path)
    eq(want(get("/exposures?ecosystem=plain&limit=500"), 200).json, with_ecosystem("", FIX["reads"]["/exposures?limit=500"]), "every imported exposure is plain")
    eq(want(get("/exposures?ecosystem=heron"), 200).json, {"exposures": [], "has_more": False}, "none is heron")


@check("T25", "T39")
def every_completed_response_is_repeated_exactly_in_stage_1_shape():
    load()
    replay_all("after the import")


@check("T25", "T41")
def a_stage_1_key_with_the_ecosystem_spelled_out_is_another_body():
    load()
    x = next(q for q in FIX["requests"] if q["label"] == "rel-libz-100")
    want(request("POST", x["path"], {**x["body"], "ecosystem": "plain"}, token=TOK["feed"], key=x["key"]), 409, "idempotency_key_reuse")
    s = next(q for q in FIX["requests"] if q["label"] == "scan-d3")
    body = {"day": s["body"]["day"], "packages": [{"ecosystem": "plain", **p} for p in s["body"]["packages"]]}
    want(request("POST", s["path"], body, token=TOK["scanner"], key=s["key"]), 409, "idempotency_key_reuse")


@check("T25")
def the_quarter_continues_where_the_export_left_it():
    load()
    f, o = TOK["feed"], TOK["ops"]
    want(release("libz", "5.0.0", day=8, token=f), 409, "stale_time", "highest accepted day 9 came with it")
    want(release("libz", "1.0.0", day=9, token=f), 409, "already_released", "releases came with it, as plain")
    want(release("libz", "1.0.0", day=9, token=f, eco="wren"), 201, note="wren libz is another package")
    want(exploited("A1", day=9, token=f), 409, "already_exploited")
    want(plan(9, 5, token=o), 409, "already_planned")
    for old in FIX["retired_tokens"]:
        want(get("/exposures", old), 401, "unauthenticated", f"{old} was rotated out before the export")
    want(rotate(FIX["retired_tokens"][0], day=9, token=o, role="scanner"), 409, "token_taken", "token history came with it")
    want(get("/deployments/d1", TOK["t1"]), 200, note="t1's rotated token works")


@check("T25", "T22", "T24")
def yanks_and_freezes_work_on_imported_state():
    load()
    f, o = TOK["feed"], TOK["ops"]
    u = want(plan(10, 1000, token=o), 201).json["plan"]["upgrades"]
    expect(any(x["deployment_id"] == "d1" and x["package"] == "libz" for x in u), f"before: d1 libz is closable, plan {u}")
    want(yank("libz", "1.2.0", day=10, token=f), 200, note="an imported release can be yanked")
    want(yank("libz", "1.3.0", day=10, token=f), 200)
    u = want(plan(11, 1000, token=o), 201).json["plan"]["upgrades"]
    expect(not any(x["package"] == "libz" for x in u), f"both closing libz releases are yanked, plan {u}")
    want(freeze("d1", 12, 12, day=11, token=TOK["t1"]), 201, note="an imported deployment can be frozen by its team")
    u = want(plan(12, 1000, token=o), 201).json["plan"]["upgrades"]
    expect(not any(x["deployment_id"] == "d1" for x in u), f"d1 is frozen on day 12, plan {u}")


@check("T25", "T39", "T26")
def both_eras_replay_after_stage_2_writes_a_re_export_and_its_import():
    load()
    f, o = TOK["feed"], TOK["ops"]
    a = want(release("libz", "2.0", day=10, token=f, key="s2-release", eco="heron"), 201)
    b = want(yank("libz", "2.0.0", day=10, token=f, key="s2-yank", eco="heron"), 200)
    c = want(freeze("d3", 20, 25, day=10, token=TOK["t2"], key="s2-freeze"), 201)
    raw = want(request("GET", "/_test/export", timeout=30), 200).raw
    reset()
    want(request("POST", "/_test/import", raw=raw, timeout=30), 204, note="import of the stage-2 re-export")
    replay_all("after a re-export and its import")
    eq(want(release("libz", "2.0", day=10, token=f, key="s2-release", eco="heron"), 201).json, a.json, "stage-2 era release")
    eq(want(yank("libz", "2.0.0", day=10, token=f, key="s2-yank", eco="heron"), 200).json, b.json, "stage-2 era yank")
    eq(want(freeze("d3", 20, 25, day=10, token=TOK["t2"], key="s2-freeze"), 201).json, c.json, "stage-2 era freeze")


@check("T40", "R87")
def importing_a_stage_1_document_removes_the_importers_yanks_and_freezes():
    releases("libz", "1.0.0", "1.2.0")
    want(yank("libz", "1.2.0", key="mine"), 200)
    want(freeze("d1", 0, 999), 201)
    load()
    f, o = TOK["feed"], TOK["ops"]
    want(yank("libz", "1.2.0", day=9, token=f, key="mine"), 200, note="neither the importer's yank nor its key survived")
    reset(fleet())
    releases("libz", "1.0.0", "1.2.0")
    want(freeze("d1", 10, 999), 201)
    load()
    u = want(plan(10, 1000, token=o), 201).json["plan"]["upgrades"]
    expect(any(x["deployment_id"] == "d1" for x in u), f"the importer's freeze of d1 is gone, so day 10 can upgrade it: {u}")


@check("T25", "T26", "R88")
@product_only
def an_edited_stage_1_export_with_its_seal_recomputed_is_refused():
    doc = FIX["export"]

    def seal(state):
        return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    expect(seal(doc["state"]) == doc["digest"], "the recorded stage-1 seal is sha256 of the canonical state; regenerate the fixture if this changed")

    def leaves(node, path=()):
        if isinstance(node, dict):
            for k, v in node.items():
                yield from leaves(v, path + (k,))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from leaves(v, path + (i,))
        else:
            yield path, node

    load()
    before = (want(get("/summary", TOK["ops"]), 200).json, want(get("/exposures", TOK["ops"]), 200).json)
    # One value in this fixture is never observed: d2's criticality at reset, overwritten on day 7 before any answer showed it. Stage 1,
    # reset with 3 there and sent the same 21 requests, exports exactly the document that edit produces, so it IS a document stage 1 produces
    # (§13 refuses only "a document the service did not produce").
    unobservable = {("_reset", "deployments", 1, "criticality")}
    wrong, n = [], 0
    for path, value in [x for x in leaves(doc["state"]) if x[0] not in unobservable]:
        bad = copy.deepcopy(doc)
        o = bad["state"]
        for p in path[:-1]:
            o = o[p]
        o[path[-1]] = (not value) if type(value) is bool else value + 1 if type(value) is int else 0 if value is None else value + "x"
        bad["digest"] = seal(bad["state"])
        n += 1
        r = request("POST", "/_test/import", bad, timeout=30)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{'/'.join(map(str, path))}: {value!r} -> {o[path[-1]]!r}: {r!r}")
            load()
    expect(n > 100, f"only {n} leaves")
    expect(not wrong, f"{len(wrong)} of {n} single-field edits of a stage-1 export were not refused; first 12:\n      " + "\n      ".join(wrong[:12]))
    eq((want(get("/summary", TOK["ops"]), 200).json, want(get("/exposures", TOK["ops"]), 200).json), before, "and the refusals changed nothing")
