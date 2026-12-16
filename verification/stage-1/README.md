# Stage 1 verification

Black-box checks written from the stage-1 specification and `stage-1/LEDGER.md`, never from the product source.
Python 3, standard library only (`measure.py` also needs the shared harness venv).

| What | Command | Ledger lines |
|---|---|---|
| Behaviour, refusals, retries, concurrency, export/import, differential runs against `model.py` | `BASE_URL=http://127.0.0.1:8080 python3 run.py` (`-t R35` for one ledger line, `-k name` for one check) | R1-R11, R16, R18-R88 |
| Image: build, `$PORT`, startup, SIGKILL + restart, import into a second container, no outbound network | `python3 container_checks.py ../../stage-1` | R12-R15, R17, R84, R87 |
| Full data volume, 50 in flight, 1 s / 10 s limits (run alone on the machine) | `BASE_URL=... python3 scale.py` and `BASE_URL=... python3 scale.py --worst` | R16 |
| Several `slots` 1000 plans in flight at once at the worst shape (run alone) | `BASE_URL=... python3 plans_in_flight.py` | R16 |
| 50 summaries and 50 exports in flight at the worst shape (run alone) | `BASE_URL=... python3 burst.py` | R16 |
| Kills during publications, scans, rotations and plans; what callers were told before a kill; restart time after `scale.py --worst` (run alone) | `python3 kill_checks.py ../../stage-1` | R92-R94, R100, R105, R115 |
| Worst plan search: 10 ranges per advisory, nothing closable (run alone) | `BASE_URL=... python3 plan_search.py` | R99 |
| Requests during a full-size import or reset; 50 scans each moving 600 exposures; memory under 50 exports with writes (run alone) | `python3 load_checks.py ../../stage-1` | R112-R114 |
| Planner against the §14 baseline on `world_1.make_quarter` quarters | `../../../../starfield-buildathon-2026/.venv/bin/python -B measure.py --candidate URL --baseline URL --seeds 1,2,3,4,5` | R89, R90 |

Every check resets the service it talks to. `selftest/stub.py` is a throwaway HTTP front for `model.py`, used
only to show that the checks pass against something that follows the spec; it is not part of the product.

`test_14_forged.py` edits a real export and recomputes its digest, so it needs the product's export format and does
not pass against the stub.

## Known limitations

- An export that is rewritten so that it is consistent in every respect (current records, scan and change records,
  remembered answers) and then given a correctly recomputed digest is indistinguishable from one the service produced,
  because there is no secret (a secret would break import across builds). No check asserts that it is refused. Single-field
  edits with a recomputed digest are asserted to be refused (`test_14_forged.py`).
- Power loss is out of scope: durability is checked with SIGKILL only.
