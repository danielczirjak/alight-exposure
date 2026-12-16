"""T25 against the exports taken from the frozen stage-1 image (46d5a61): empty, mid-quarter and largest quarter.

Files are in band-work/fixtures/stage-1-exports/ (override with STAGE1_FIXTURES). Each recorded request is repeated after the
import and its answer compared byte for byte with what stage 1 sent.
"""
import json
import os
import pathlib

from lib import *

DIR = pathlib.Path(os.environ.get("STAGE1_FIXTURES") or pathlib.Path(__file__).resolve().parents[3] / "fixtures" / "stage-1-exports")


def token_for(tokens, x):
    who = x["caller"]
    if who == "last-world-request":
        p = x["path"]
        who = "scanner" if p.endswith("/scans") else "feed" if p == "/releases" or p.startswith("/advisories") else "ops"
    return tokens[who] if who in tokens else tokens["teams"][who.removeprefix("team:")]


def load(name):
    expect((DIR / f"{name}.json").is_file(), f"fixture {DIR / f'{name}.json'} not found")
    raw = (DIR / f"{name}.json").read_bytes()
    rec = json.loads((DIR / f"{name}.requests.json").read_text())
    r = want(request("POST", "/_test/import", raw=raw, timeout=60), 204, note=f"import of {name}.json")
    expect(r.seconds < 10, f"import of {name}.json took {r.seconds:.1f}s")
    return rec


def replay(rec, when):
    wrong = []
    for x in rec["requests"]:
        r = request("POST", x["path"], x["body"], token=token_for(rec["tokens"], x), key=x["key"])
        if (r.status, r.raw) != (x["status"], x["answer"].encode()):
            wrong.append(f"{x['caller']} {x['path']} key {x['key']}:\n        stage 1 sent {x['status']} {x['answer'][:200]}\n        {when} got  {r.status} {r.raw[:200].decode('utf-8', 'replace')}")
    expect(not wrong, f"{len(wrong)} of {len(rec['requests'])} answers are not byte-identical:\n      " + "\n      ".join(wrong[:5]))


@check("T25")
def the_empty_export_imports():
    rec = load("empty")
    eq(want(get("/summary", rec["tokens"]["ops"]), 200).json, {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0, "risk": 0}, "summary of the empty state")


@check("T25", "T39")
def the_mid_quarter_export_replays_byte_for_byte():
    replay(load("mid"), "stage 2")


@check("T25", "T39")
def the_mid_quarter_export_replays_after_stage_2_writes_and_a_re_export():
    rec = load("mid")
    tok = rec["tokens"]
    day = want(get("/summary", tok["ops"]), 200).json["day"]
    a = want(release("zz-new", "2.0", day=day, token=tok["feed"], key="era2-release", eco="heron"), 201)
    b = want(yank("zz-new", "2.0.0", day=day, token=tok["feed"], key="era2-yank", eco="heron"), 200)
    raw = want(request("GET", "/_test/export", timeout=30), 200).raw
    reset()
    want(request("POST", "/_test/import", raw=raw, timeout=60), 204, note="import of the stage-2 re-export")
    replay(rec, "after a re-export and its import")
    for label, first, again in [("release", a, release("zz-new", "2.0", day=day, token=tok["feed"], key="era2-release", eco="heron")),
                                ("yank", b, yank("zz-new", "2.0.0", day=day, token=tok["feed"], key="era2-yank", eco="heron"))]:
        eq((again.status, again.raw), (first.status, first.raw), f"stage-2 era {label}, byte for byte")


@check("T25", "T38")
def the_largest_quarter_export_imports_and_replays():
    replay(load("largest"), "stage 2")
