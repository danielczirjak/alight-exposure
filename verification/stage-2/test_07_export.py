"""T26, T39, T40, T41: the stage-2 export, its forgeries, reset, and the body comparison for retries."""
import copy
import hashlib
import json

from lib import *


def rich():
    releases("libz", "1.0.0", "1.2.0", day=1)
    releases("libz", "1.0", "2.0", day=1, eco="heron")
    releases("libz", "1.0.0-rc.1+b1", "1.0.0", day=1, eco="wren")
    releases("libz", "1.02-003", "2:0.9~rc1-1", day=1, eco="crane")
    want(advisory("A1", ranges=[rng(None, "2.0.0")], day=2, eco="heron"), 201)
    want(advisory("A2", ranges=[rng(None, "2:0")], day=2, eco="crane"), 201)
    want(scan("d1", {"libz": "1.0.0", "heron/libz": "1.0.0", "crane/libz": "1.2-3"}, day=4), 200)
    want(scan("d3", {"wren/libz": "1.0.0+local"}, day=4), 200)
    want(change("d1", day=5, criticality=5), 200)
    want(exploited("A1", day=6), 200)
    done = {}
    done["yank"] = (yank("libz", "1.0.0+zz", day=6, key="k-yank", eco="wren"), lambda: yank("libz", "1.0.0+zz", day=6, key="k-yank", eco="wren"))
    done["yank-refused"] = (yank("libz", "9.9", day=6, key="k-yank-no", eco="heron"), lambda: yank("libz", "9.9", day=6, key="k-yank-no", eco="heron"))
    done["freeze"] = (freeze("d3", 7, 8, day=6, token=T2, key="k-freeze"), lambda: freeze("d3", 7, 8, day=6, token=T2, key="k-freeze"))
    done["freeze-404"] = (freeze("d1", 7, 8, day=6, token=T2, key="k-freeze-no"), lambda: freeze("d1", 7, 8, day=6, token=T2, key="k-freeze-no"))
    done["plan"] = (plan(7, 3, key="k-plan"), lambda: plan(7, 3, key="k-plan"))
    for k, (r, _) in done.items():
        expect(r.status in (200, 201, 404, 409), f"setup {k}: {r!r}")
    return done


def view():
    return (summary(), all_exposures(), [deployment(d) for d in ["d1", "d2", "d3"]], [want(get(f"/advisories/{a}"), 200).json for a in ["A1", "A2"]])


@check("T26", "T39")
def round_trip_of_everything_stage_2_adds():
    done = rich()
    before = view()
    raw = want(request("GET", "/_test/export", timeout=30), 200).raw
    reset()
    want(request("POST", "/_test/import", raw=raw, timeout=30), 204)
    eq(view(), before, "every read, version texts included")
    for k, (first, again) in done.items():
        r = again()
        eq((r.status, r.json), (first.status, first.json), f"replay of {k} after the import")
    want(yank("libz", "1.0.0", day=7, eco="wren"), 409, "already_yanked", "the yank itself came with it")
    want(release("libz", "1.0.0+other", day=7, eco="wren"), 409, "already_released", "the yanked release is still released")
    u = want(plan(8, 1000), 201).json["plan"]["upgrades"]
    expect(not any(x["deployment_id"] == "d3" for x in u), f"d3 is frozen on day 8 in the imported state: {u}")


@check("T26", "R88")
@product_only
def every_single_leaf_edited_with_the_seal_recomputed_is_refused():
    rich()
    raw = want(request("GET", "/_test/export", timeout=30), 200).raw
    doc = json.loads(raw)

    def schemes():
        for sk in (True, False):
            for sep in [(",", ":"), (", ", ": ")]:
                for asc in (True, False):
                    yield lambda o, s=sk, p=sep, a=asc: hashlib.sha256(json.dumps(o, sort_keys=s, separators=p, ensure_ascii=a).encode()).hexdigest()

    seal = next((f for f in schemes() if "state" in doc and f(doc["state"]) == doc.get("digest")), None)
    expect(seal is not None, "cannot recompute the export's seal from the document; this check needs a new way to build a validly sealed forgery")

    def leaves(node, path=()):
        if isinstance(node, dict):
            for k, v in node.items():
                yield from leaves(v, path + (k,))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from leaves(v, path + (i,))
        else:
            yield path, node

    wrong, n = [], 0
    for path, value in list(leaves(doc["state"])):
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
            want(request("POST", "/_test/import", raw=raw, timeout=30), 204, note="restore after an accepted edit")
    expect(n > 150, f"only {n} leaves")
    expect(not wrong, f"{len(wrong)} of {n} single-field edits were not refused; first 15:\n      " + "\n      ".join(wrong[:15]))


@check("T40", "R38")
def a_reset_leaves_no_yanks_freezes_or_their_keys():
    releases("libz", "1.0.0", "1.2.0")
    want(yank("libz", "1.2.0", key="y"), 200)
    want(freeze("d1", 0, 999, key="f"), 201)
    reset()
    releases("libz", "1.0.0", "1.2.0")
    want(advisory("A1"), 201)
    want(scan("d1", {"libz": "1.0.0"}), 200)
    eq([u["version"] for u in want(plan(1, 5), 201).json["plan"]["upgrades"]], ["1.2.0"], "1.2.0 is not yanked and d1 is not frozen")
    want(yank("libz", "1.0.0", day=1, key="y"), 200, note="the yank key is free again")
    want(freeze("d2", 3, 4, day=1, key="f"), 201, note="the freeze key is free again")


@check("T41")
def the_body_comparison_uses_the_body_as_sent():
    want(release("libz", "1.0.0", key="a"), 201)
    want(release("libz", "1.0.0", key="a", eco="plain"), 409, "idempotency_key_reuse", 'no ecosystem versus "ecosystem":"plain"')
    want(release("libz", "2.0", key="b", eco="heron"), 201)
    want(release("libz", "2.0.0", key="b", eco="heron"), 409, "idempotency_key_reuse", "2.0 versus 2.0.0")
    want(yank("libz", "2.0", key="c", eco="heron"), 200)
    want(yank("libz", "2.0.0", key="c", eco="heron"), 409, "idempotency_key_reuse", "a yank of the same release in other text")
    want(scan("d1", {"libz": "1.0.0"}, key="d"), 200)
    want(scan("d1", {"plain/libz": "1.0.0"}, key="d"), 409, "idempotency_key_reuse", "a scan entry with plain spelled out")
    want(advisory("A1", ranges=[rng(None, "1.0.0+a")], eco="wren", key="e"), 201)
    want(advisory("A1", ranges=[rng(None, "1.0.0+b")], eco="wren", key="e"), 409, "idempotency_key_reuse", "a range bound with other build metadata")
