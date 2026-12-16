#!/usr/bin/env python3
"""Run the black-box checks against a running service.

    BASE_URL=http://127.0.0.1:8080 python3 run.py [-k substring] [-t T16] [--list]

Every check resets the service first. Exit status 0 only if every selected check passed.
"""
import argparse
import importlib
import pathlib
import sys
import time
import traceback

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import lib  # noqa: E402

for f in sorted(here.glob("test_*.py")):
    importlib.import_module(f.stem)

ap = argparse.ArgumentParser()
ap.add_argument("-k", default="", help="only checks whose name contains this")
ap.add_argument("-t", default="", help="only checks tagged with this ledger line, e.g. T16")
ap.add_argument("--list", action="store_true")
a = ap.parse_args()

import os  # noqa: E402

chosen = [c for c in lib.CHECKS if a.k in c[0] and (not a.t or a.t in c[1]) and not (os.environ.get("SELFTEST") and c[0] in lib.PRODUCT_ONLY)]
if a.list:
    for name, tags, _ in chosen:
        print(",".join(tags), name)
    sys.exit(0)

passed, failed = 0, []
for name, tags, fn in chosen:
    t0 = time.monotonic()
    try:
        lib.reset()
        fn()
    except Exception as e:  # noqa: BLE001
        msg = str(e) if isinstance(e, lib.Failure) else traceback.format_exc(limit=-4)
        failed.append((name, tags, msg))
        print(f"FAIL [{','.join(tags)}] {name}\n      {msg}", flush=True)
    else:
        passed += 1
        print(f"ok   [{','.join(tags)}] {name}  ({time.monotonic() - t0:.2f}s)", flush=True)

print(f"\n{passed} passed, {len(failed)} failed, {len(chosen)} checks, against {lib.BASE_URL}")
if failed:
    print("ledger lines with a failing check: " + " ".join(sorted({t for _, tags, _ in failed for t in tags}, key=lambda s: (len(s), s))))
sys.exit(1 if failed or not chosen else 0)
