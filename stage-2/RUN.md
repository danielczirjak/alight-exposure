# Exposure, stage 1

## Build and start

From this folder (`stage-1/`), one command builds the image and starts the service on port 8080:

```sh
docker build -t exposure-stage-1 . && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-1
```

`GET http://127.0.0.1:8080/health` answers `200 {"status":"ok"}` once the service is ready.
Nothing is downloaded at run time: the image uses the Python standard library only.

Configuration (environment):

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | Port the HTTP server listens on |
| `EXPOSURE_DATA` | `/var/lib/exposure/state.db` | SQLite file holding all state (kept across a container restart) |
| `EXPOSURE_PLANNER` | unset | `starting` selects the spec's §14 starting policy, for measurement only; anything else (or unset) uses the default planner |

Start in §14 mode for comparisons: `docker run --rm -e PORT=8080 -e EXPOSURE_PLANNER=starting -p 8081:8080 exposure-stage-1`.

To run without Docker (Python 3.12 or newer): `PORT=8080 EXPOSURE_DATA=/tmp/exposure/state.db python3 -m exposure`.

## Structure

| Module | Role |
|---|---|
| `exposure/server.py` | HTTP/1.1 front end (stdlib `ThreadingHTTPServer`), JSON in and out |
| `exposure/api.py` | Routing, tokens and permissions, reads, `/_test` endpoints |
| `exposure/ops.py` | The seven POSTs and the rest of the check order (path ids, body, repeated key, `stale_time`, state), shared by live requests and replay |
| `exposure/validate.py` | Strict JSON parsing and field, id, package, version and range formats |
| `exposure/model.py` | In-memory domain state: deployments, releases, advisories, exposures, plans, tokens |
| `exposure/planner.py` | Plan policies: `risk` (default) and `starting` (§14 exactly) |
| `exposure/store.py` | SQLite persistence: the reset body and one fsync'd log row per remembered request |
| `exposure/transfer.py` | `/_test/export`, `/_test/import` and the replay that rebuilds state from the log |

How it holds the rules:

- **One lock** serialises every request, so concurrent requests and same-key retries see a single order.
- **Durability**: a request that reaches the repeated-key step appends one log row (caller, key,
  path, body, status, response) in one SQLite transaction (WAL, `synchronous=FULL`) before the
  reply is written. That row carries the state change, the highest day and the remembered
  response together. On start the service replays the log from the reset, then listens.
- **Reads of the whole state**: `GET /summary` is built once per committed state (every write
  appends to the log, so the log length names it). `GET /_test/export` takes only a quick
  capture under the lock: references to texts that never change once made (log rows, plans,
  changes, remembered rows) and per-deployment, per-advisory and per-package fragments that
  are rebuilt only when their change counter moved. The document is joined, hashed and sent
  outside the lock, and one build serves every export that arrived before its capture, so
  exports between writes neither hold the writes nor queue one full rebuild per write.
- **Exact numbers**: Python integers throughout; days are stored as decimal text.
- **Retries**: responses are remembered per caller and key with the path and a SHA-256 of the
  canonical request body; a repeat replays status and body, a mismatch is `409 idempotency_key_reuse`.
- **Export/import**: the document holds the reset body, the full request log and a snapshot of
  the state they lead to, with a SHA-256 digest over its canonical JSON (no key, so an export
  imports into any build). Import checks the digest. It then replays the log through the same
  code as live requests: each entry must give exactly its recorded response, each plan must keep
  rules 3 and 4, and the result must equal the snapshot. Only then is state replaced, so any
  single edited field is refused (`tools/forge_check.py` edits each field of an export in turn).

## Planner

The default planner (`risk_policy` in `exposure/planner.py`) keeps every rule of §1.3 and §1.4
and differs from §14 in two ways:

1. **One slot closes everything it can.** For each (deployment, package) with open exposures it
   picks the newest released version that leaves the least weight on that package. Usually that
   is a version outside every known advisory, which closes all of the package's advisories at
   once. §14 moves to the oldest version that closes only the top advisory.
2. **Groups are ranked by the weight their upgrade removes.** The value sums the weights the
   group would keep until the deployment's next window plus 5 days. That counts every advisory
   on the package and a fix-by day that is about to pass (weight x5).

All candidate groups that some upgrade would close are ranked, so a plan only uses fewer than
`slots` when no closing upgrade is left (rule 4).

Both planners read a per-(deployment, package) cache that is rebuilt only when a scan, release,
advisory or exploit flag touches it, so a plan costs one lookup per group (about 5 ms at
180,000 open exposures). Underneath, each package keeps an index (`PackageIndex` in
`model.py`): the releases outside each advisory, the advisories holding each release and the
releases outside all of them, so closing versions and targets are bisects. When no release is
outside every advisory, the target is the version, among each open advisory's closing version
and the newest release, that leaves the least weight (newest on a tie). Import checks rule 4 of
recorded plans through the same cache. `starting_reference` and `risk_reference` compute the same plans
directly; `tools/plan_equivalence.py` checks that the two agree on every day of sample quarters.

Measure it against §14 on sample quarters, in-process, with the harness venv:
`<venv>/bin/python -B tools/play.py --seeds 1,2,3,4,5 --policies starting,default`
(`tools/` is not copied into the image).

## How to verify

All commands run from the repository root unless noted; the harness venv is the one the
participant guide sets up in the working folder (`<venv>` below).

| What | Command |
|---|---|
| Build and start, as a grader does | `docker build -t exposure-stage-1 stage-1 && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-1`, then `curl -s localhost:8080/health` gives `{"status":"ok"}` |
| Supplied stage-1 checks | from the working folder: `<venv>/bin/python -m harness run --track exposure --repo <this repo> --stage 1 --out <new folder>` |
| Independent black-box checks (verifier) | `cd verification/stage-1 && BASE_URL=http://127.0.0.1:8080 python3 run.py` (see its README for `container_checks.py`, `kill_checks.py`, `load_checks.py`, `scale.py --worst`, `burst.py`, `plans_in_flight.py`) |
| Planner against §14 on sample quarters | `<venv>/bin/python -B stage-1/tools/play.py --seeds 1,2,3,4,5 --policies starting,default` (in-process, `world_1.audit` on every quarter) |
| Cached planners equal their reference versions | `<venv>/bin/python -B stage-1/tools/plan_equivalence.py --seeds 1,2,3 [--largest]` |
| Every single-field edit of an export is refused | `BASE_URL=http://127.0.0.1:8080 python3 stage-1/tools/forge_check.py` (resets the service) |
| §14 mode for comparisons | start a second container with `-e EXPOSURE_PLANNER=starting` |

`tools/` is for development and verification only and is not copied into the image.
