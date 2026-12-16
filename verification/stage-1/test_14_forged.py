"""R88: documents whose digest is correct but whose content no run of the service could have produced.

The digest scheme is found from an export alone (try common canonical forms until one reproduces the
document's own digest), and each forgery edits the exported state and recomputes it. If the export
format changes so that this is no longer possible, the check fails loudly instead of passing.
"""
import copy
import hashlib
import json
import os

from lib import *


def schemes():
    for sort_keys in (True, False):
        for sep in [(",", ":"), (", ", ": ")]:
            for ascii_ in (True, False):
                yield lambda obj, s=sort_keys, p=sep, a=ascii_: hashlib.sha256(
                    json.dumps(obj, sort_keys=s, separators=p, ensure_ascii=a).encode()).hexdigest()


def forgeries():
    def edit(label, fn):
        return label, fn

    def dep_row(s, did):
        return next(d for d in s["deployments"] if d[0] == did)

    def set_caller(s, who, token):
        next(c for c in s["callers"] if c[0] == who)[1] = token

    yield edit("an exposure rule 2 does not give (d2 runs nothing)", lambda s: s["exposures"].append(["d2", "A1", 4, 34]))
    yield edit("an exposure to an advisory that does not exist", lambda s: s["exposures"].append(["d1", "A999", 4, 34]))
    yield edit("an exposure on a deployment that does not exist", lambda s: s["exposures"].append(["d999", "A1", 4, 34]))
    yield edit("a missing exposure that rule 2 gives", lambda s: s["exposures"].clear())
    yield edit("the same exposure twice", lambda s: s["exposures"].append(list(s["exposures"][0])))
    yield edit("fix_by one too high", lambda s: s["exposures"][0].__setitem__(3, 35))
    yield edit("fix_by one too low", lambda s: s["exposures"][0].__setitem__(3, 33))
    yield edit("a current token that is not in the history", lambda s: set_caller(s, "feed", "never-issued"))
    yield edit("a history without a current token", lambda s: s["token_history"].remove("feed-2"))
    yield edit("two callers holding one token", lambda s: set_caller(s, "scanner", "tok-ops"))
    yield edit("no ops caller", lambda s: s["callers"].remove(next(c for c in s["callers"] if c[0] == "ops")))
    yield edit("a caller for a team that does not exist", lambda s: (s["callers"].append(["team:ghost", "ghost-tok"]), s["token_history"].append("ghost-tok")))
    yield edit("a deployment of an unlisted team", lambda s: dep_row(s, "d2").__setitem__(1, "ghost"))
    yield edit("the same deployment twice", lambda s: s["deployments"].append(copy.deepcopy(dep_row(s, "d2"))))
    yield edit("criticality 6", lambda s: dep_row(s, "d2").__setitem__(2, 6))
    yield edit("windows [7]", lambda s: dep_row(s, "d2").__setitem__(3, [7]))
    yield edit("empty windows", lambda s: dep_row(s, "d2").__setitem__(3, []))
    yield edit("a deployment running an unreleased version", lambda s: dep_row(s, "d2")[4].append(["libz", "7.7.7"]))
    yield edit("a deployment running one package twice", lambda s: (dep_row(s, "d3")[4].extend([["free", "1.0.0"], ["free", "1.0.0"]])))
    yield edit("last_scan_day after the highest day", lambda s: dep_row(s, "d1").__setitem__(5, 999))
    yield edit("the same release twice", lambda s: s["releases"].append(list(s["releases"][0])))
    yield edit("a release that is not a version", lambda s: s["releases"].append(["libz", "01.2.0", 0]))
    yield edit("a release with a bad package name", lambda s: s["releases"].append(["Bad Name", "1.0.0", 0]))
    yield edit("the same advisory twice", lambda s: s["advisories"].append(copy.deepcopy(s["advisories"][0])))
    yield edit("severity 101", lambda s: s["advisories"][1].__setitem__("severity", 101))
    yield edit("likelihood 1001", lambda s: s["advisories"][1].__setitem__("likelihood", 1001))
    yield edit("an inverted range", lambda s: s["advisories"][1].__setitem__("ranges", [rng("2.0.0", "1.0.0")]))
    yield edit("no ranges", lambda s: s["advisories"][1].__setitem__("ranges", []))
    yield edit("published after the highest day", lambda s: s["advisories"][1].__setitem__("published_day", 999))
    yield edit("a negative published_day", lambda s: s["advisories"][1].__setitem__("published_day", -1))
    yield edit("exploited after the highest day", lambda s: s["advisories"][1].__setitem__("exploited_day", 999))
    yield edit("highest day below what was accepted", lambda s: s.__setitem__("highest_day", 1))
    yield edit("a negative highest day", lambda s: s.__setitem__("highest_day", -1))
    yield edit("a boolean highest day", lambda s: s.__setitem__("highest_day", True))
    yield edit("two plans for one day", lambda s: s["plans"].append(copy.deepcopy(s["plans"][0])))
    yield edit("a plan with more upgrades than slots", lambda s: s["plans"][0].__setitem__("slots", 0))
    yield edit("a plan for a day after the highest day", lambda s: s["plans"][0].__setitem__("day", 999))
    yield edit("an unnamed section", lambda s: s.__setitem__("surprise", []))


@check("R88")
def correctly_digested_forgeries_of_an_invariant_are_refused():
    releases("libz", "1.0.0", "1.2.0", day=1)
    releases("free", "1.0.0", day=1)
    want(advisory("A1", day=2), 201)
    want(advisory("A2", "liby", day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    want(rotate("feed-2", day=4, role="feed"), 200)
    want(plan(5, 3), 201)
    raw = want(request("GET", "/_test/export"), 200).raw
    doc = json.loads(raw)
    digest = next((f for f in schemes() if "state" in doc and f(doc["state"]) == doc.get("digest")), None)
    expect(digest is not None, "cannot recompute the export's digest from the document; this check needs a new way to build a validly digested forgery")
    before = (summary(), all_exposures(), deployment("d1"), deployment("d2"))
    wrong = []
    for label, fn in forgeries():
        bad = copy.deepcopy(doc)
        fn(bad["state"])
        expect(bad["state"] != doc["state"] or type(bad["state"]["highest_day"]) is bool, f"forgery {label!r} edited nothing")
        bad["digest"] = digest(bad["state"])
        r = request("POST", "/_test/import", bad)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{label}: expected 422 validation_failed, got {r!r}")
            want(request("POST", "/_test/import", raw=raw), 204, note="restore after an accepted forgery")
            continue
        r = get("/summary")
        if r.status != 200 or (r.json, all_exposures(), deployment("d1"), deployment("d2")) != before:
            wrong.append(f"{label}: answered 422 but state changed")
            want(request("POST", "/_test/import", raw=raw), 204, note="restore after a leaking refusal")
    expect(not wrong, f"{len(wrong)} of {len(list(forgeries()))} forgeries:\n      " + "\n      ".join(wrong))
    want(request("POST", "/_test/import", raw=raw), 204, note="control: the unedited export still imports")


def single_field_edits():
    def dep_row(s):
        return next(d for d in s["deployments"] if d[0] == "d1")

    def adv(s):
        return next(a for a in s["advisories"] if a["advisory_id"] == "A1")

    yield "criticality of d2, never changed, 2 -> 4", lambda s: next(d for d in s["deployments"] if d[0] == "d2").__setitem__(2, 4)
    yield "windows of d2, never changed, -> [2]", lambda s: next(d for d in s["deployments"] if d[0] == "d2").__setitem__(3, [2])
    yield "criticality of d1, after a recorded change to 5, 5 -> 4", lambda s: dep_row(s).__setitem__(2, 4)
    yield "windows of d1, after a recorded change to [1,4], -> [1,5]", lambda s: dep_row(s).__setitem__(3, [1, 5])
    yield "running version of d1 1.0.0 -> 1.1.0 (released, same exposures)", lambda s: dep_row(s)[4][0].__setitem__(1, "1.1.0")
    yield "last_scan_day of d1 4 -> 3", lambda s: dep_row(s).__setitem__(5, 3)
    yield "severity of A1 75 -> 76 (same fix-by band)", lambda s: adv(s).__setitem__("severity", 76)
    yield "likelihood of A1 120 -> 121", lambda s: adv(s).__setitem__("likelihood", 121)
    yield "published_day of A1 2 -> 1", lambda s: adv(s).__setitem__("published_day", 1)
    yield "exploited_day of A1 6 -> 5", lambda s: adv(s).__setitem__("exploited_day", 5)
    yield "slots of the day-7 plan 3 -> 4", lambda s: s["plans"][0].__setitem__("slots", 4)


@check("R88", "R86")
def a_single_field_edit_is_refused_even_with_the_digest_recomputed():
    # §13: "An import of a document the service did not produce is 422 validation_failed and changes nothing."
    # Lead's ruling: single-field edits must break an invariant. A rewrite that is consistent in every
    # respect (records and remembered answers included) is a known limitation and is not asserted.
    releases("libz", "1.0.0", "1.1.0", "1.2.0", day=1)
    want(advisory("A1", day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    want(change("d1", day=5, criticality=5, windows=[1, 4]), 200)
    want(exploited("A1", day=6), 200)
    want(plan(7, 3), 201)
    raw = want(request("GET", "/_test/export"), 200).raw
    doc = json.loads(raw)
    digest = next((f for f in schemes() if "state" in doc and f(doc["state"]) == doc.get("digest")), None)
    if digest is None:
        return                      # no client can recompute the digest, so these forgeries cannot be made
    wrong = []
    for label, fn in single_field_edits():
        bad = copy.deepcopy(doc)
        fn(bad["state"])
        expect(bad["state"] != doc["state"], f"edit {label!r} edited nothing")
        bad["digest"] = digest(bad["state"])
        r = request("POST", "/_test/import", bad)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{label}: expected 422 validation_failed, got {r!r}")
            want(request("POST", "/_test/import", raw=raw), 204, note="restore after an accepted edit")
    expect(not wrong, f"{len(wrong)} of {len(list(single_field_edits()))} single-field edits were not refused:\n      " + "\n      ".join(wrong))
    want(request("POST", "/_test/import", raw=raw), 204, note="control: the unedited export still imports")


def leaves(node, path=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from leaves(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from leaves(v, path + (i,))
    else:
        yield path, node


def another(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 1
    if value is None:
        return 0
    return value + "x" if isinstance(value, str) else value + 1


@check("R88")
def every_single_leaf_of_an_export_edited_with_the_digest_recomputed_is_refused():
    # Not tied to section names: every scalar anywhere in the exported state is changed, one at a time.
    releases("libz", "1.0.0", "1.1.0", "1.2.0", day=1)
    want(advisory("A1", day=2), 201)
    want(advisory("A2", ranges=[rng(None, "1.1.0")], severity=95, day=2), 201)
    want(scan("d1", {"libz": "1.0.0"}, day=4), 200)
    want(scan("d3", {"libz": "1.2.0"}, day=4), 200)
    want(scan("d2", {"libz": "9.9.9"}, day=4), 409, "unknown_release")
    want(change("d1", day=5, criticality=5, windows=[0, 1, 4]), 200)
    want(exploited("A1", day=6), 200)
    want(rotate("feed-2", day=6, role="feed"), 200)
    want(rotate("team1-2", day=6, team_id="t1"), 200)
    want(rotate("x", day=6, team_id="ghost"), 404, "not_found")
    want(plan(7, 3), 201)
    raw = want(request("GET", "/_test/export"), 200).raw
    doc = json.loads(raw)
    digest = next((f for f in schemes() if "state" in doc and f(doc["state"]) == doc.get("digest")), None)
    expect(digest is not None, "cannot recompute the export's digest from the document; this check needs a new way to build a validly digested forgery")
    wrong, n = [], 0
    for path, value in list(leaves(doc["state"])):
        bad = copy.deepcopy(doc)
        o = bad["state"]
        for p in path[:-1]:
            o = o[p]
        o[path[-1]] = another(value)
        bad["digest"] = digest(bad["state"])
        n += 1
        r = request("POST", "/_test/import", bad)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{'/'.join(map(str, path))}: {value!r} -> {o[path[-1]]!r}: {r!r}")
            want(request("POST", "/_test/import", raw=raw), 204, note="restore after an accepted edit")
    expect(n > 100, f"only {n} leaves found; the sweep proves too little")
    expect(not wrong, f"{len(wrong)} of {n} single-leaf edits were not refused; first 15:\n      " + "\n      ".join(wrong[:15]))
