# Stage 2 verification

Black-box checks written from the stage-2 specification and `stage-2/LEDGER.md`, never from the product source. Python 3, standard
library only, except `measure.py` (the shared harness venv) and the dashboard checks (Chromium, via Docker).

| What | Command | Ledger lines |
|---|---|---|
| Version grammars and orders, ecosystems, slots, yanks, freezes, stage-1 import, export and forgeries, differential runs against `model2.py` | `BASE_URL=http://127.0.0.1:8080 python3 -B run.py` (`-t T16` for one ledger line, `-k name` for one check) | T2-T26, T39-T41 |
| The stage-1 checks, against a stage-2 service | `BASE_URL=... python3 -B run_stage1.py` | T1 |
| The same, against the image with no outbound network | `./offline_stage1.sh ../../stage-2` | T59 |
| Dashboard, in a real browser | `BASE_URL=... ./dashboard.sh` | T27-T34, parts of T35 |
| Kill and restart, both eras of keys, import into a fresh service and into one with another `EXPOSURE_PLANNER` | `python3 -B restart_checks.py ../../stage-2` | T25, T26, T39, T40 |
| Full-volume timings with shared slots, restart time and peak memory (run alone on the machine) | `python3 -B scale.py ../../stage-2`, then `--no-clean`, then `--varied` | T38, T50 |
| Default planner against the stage-2 starting policy on `world_2` quarters, with rules 3 and 4 checked on every plan | `../../../../starfield-buildathon-2026/.venv/bin/python -B measure.py --candidate URL --baseline URL --seeds 1,2,3,4,5` (baseline: `EXPOSURE_PLANNER=starting`) | T36, T37 |

Every check resets the service it talks to.

- `fixtures/stage1.json` was recorded from stage-1 as signed off (46d5a61): an export, the requests that built it and the exact
  answer each got. `fixtures/make_stage1_fixture.py` regenerates it.
- `selftest/` holds a throwaway HTTP front for `model2.py` and a minimal dashboard page, used only to show that the checks pass
  against something that follows the spec (`SELFTEST=1` skips the two checks that need the product's own export format). Not product code.
- Known limitation, as in stage 1: an export rewritten to be consistent in every respect, with its seal recomputed, cannot be told
  from a genuine one. Power loss is out of scope.
