#!/usr/bin/env python3
"""T1: the stage-1 black-box checks, run against a stage-2 service.

    BASE_URL=http://127.0.0.1:8080 python3 -B run_stage1.py [-k substring]

The checks are verification/stage-1's own, unchanged. The one difference stage 2 makes to them is that records naming a package
now carry "ecosystem": "plain"; it is asserted on every such record and then removed, so the stage-1 expectations apply as written.
Left out: checks that edit or time the stage-1 export format itself (test_14), which test_07 replaces.
"""
import importlib
import pathlib
import sys
import time
import traceback

here = pathlib.Path(__file__).resolve().parent
s1 = here.parent / "stage-1"
sys.path.insert(0, str(s1))
import lib  # noqa: E402  (stage-1's lib)

SKIP_MODULES = {"test_14_forged"}
SKIP_CHECKS = {"test_16_gaps.forgeries_of_a_remembered_response_alone",      # edits rows of the stage-1 export layout
               "test_16_gaps.a_refused_import_changes_no_token_key_or_plan"}  # forges sections of the stage-1 export layout
missing = []


def strip(node, what):
    if isinstance(node, dict):
        if "package" in node and ("version" in node or "advisory_id" in node):
            if node.get("ecosystem") != "plain":
                missing.append(f"{what} -> {node}")
            node.pop("ecosystem", None)
        for v in node.values():
            strip(v, what)
    elif isinstance(node, list):
        for v in node:
            strip(v, what)


plain_init = lib.Resp.__init__


def init(self, status, raw, seconds, what):
    plain_init(self, status, raw, seconds, what)
    if status in (200, 201) and "/_test/" not in what:
        strip(self.json, what[:160])


lib.Resp.__init__ = init
for f in sorted(s1.glob("test_*.py")):
    if f.stem not in SKIP_MODULES:
        importlib.import_module(f.stem)

k = sys.argv[sys.argv.index("-k") + 1] if "-k" in sys.argv else ""
chosen = [c for c in lib.CHECKS if k in c[0] and c[0] not in SKIP_CHECKS and c[2].__module__ not in SKIP_MODULES]
passed, failed = 0, []
for name, tags, fn in chosen:
    t0 = time.monotonic()
    missing.clear()
    try:
        lib.reset()
        fn()
        if missing:
            raise lib.Failure(f"T4: {len(missing)} records name a package without \"ecosystem\": \"plain\", e.g. {missing[0]}")
    except Exception as e:  # noqa: BLE001
        failed.append(name)
        msg = str(e) if isinstance(e, lib.Failure) else traceback.format_exc(limit=-4)
        print(f"FAIL [{','.join(tags)}] {name}\n      {msg}", flush=True)
    else:
        passed += 1
        print(f"ok   [{','.join(tags)}] {name}  ({time.monotonic() - t0:.2f}s)", flush=True)
print(f"\n{passed} passed, {len(failed)} failed, {len(chosen)} stage-1 checks, against {lib.BASE_URL}")
sys.exit(1 if failed or not chosen else 0)
