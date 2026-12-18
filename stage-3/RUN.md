# Exposure, stage 2

## Build and start

From this folder (`stage-2/`), one command builds the image and starts the service on port 8080:

```sh
docker build -t exposure-stage-2 . && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-2
```

`GET http://127.0.0.1:8080/health` answers `200 {"status":"ok"}` once the service is ready.
Nothing is downloaded at run time: the image uses the Python standard library only.

Configuration (environment):

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | Port the HTTP server listens on |
| `EXPOSURE_DATA` | `/var/lib/exposure/state.db` | SQLite file holding all state (kept across a container restart) |
| `EXPOSURE_PLANNER` | unset | `starting` selects the stage-2 starting policy, for measurement only; anything else (or unset) uses the default planner |

To run without Docker (Python 3.12 or newer): `PORT=8080 EXPOSURE_DATA=/tmp/exposure/state.db python3 -m exposure`.

## Structure

| Module | Role |
|---|---|
| `exposure/server.py` | HTTP/1.1 front end (stdlib `ThreadingHTTPServer`); every error in the JSON envelope |
| `exposure/api.py` | Routing, tokens and permissions, reads, `/_test` endpoints |
| `exposure/ops.py` | The POSTs (releases, advisories, flags, scans, changes, tokens, plans, yanks, freezes) and the rest of the check order, shared by live requests and replay |
| `exposure/versions.py` | The four ecosystems' version grammars and orders: `order_key(ecosystem, text)` |
| `exposure/validate.py` | Strict JSON parsing and field, id and name formats |
| `exposure/model.py` | In-memory state: deployments, releases (by order key, text as released), yanks, freezes, advisories, exposures, plans, tokens |
| `exposure/planner.py` | Plan policies with slot counting; the stage-2 starting policy, exact |
| `exposure/store.py` | SQLite persistence: the reset body and one fsync'd log row per remembered request |
| `exposure/dashboard.py`, `exposure/static/` | `GET /dashboard` and its two same-origin assets (`dashboard.html`, `app.css`, `app.js`); the page reads the fleet in the browser with the typed token |
| `exposure/transfer.py` | `/_test/export`, `/_test/import` (this service's format 3 and the stage-1 format 2) and the replay that rebuilds state from the log |

How it holds the rules:

- **Packages and versions**: a package is (ecosystem, name). Every version is looked up by its
  order key, so a version written another way is the same version (re-release is
  `already_released`, a scan of it is not `unknown_release`, ranges compare in the ecosystem's
  order); records keep the text as written.
- **One lock** serialises every request, so concurrent requests and same-key retries see one
  order. Reset and import build their new state outside it and take it only to swap.
- **Durability**: a request that reaches the repeated-key step appends one log row in one
  SQLite transaction (WAL, `synchronous=FULL`) before the reply is written. On start the
  service replays the log from the reset, then listens.
- **Log rows and eras**: a row is `[caller, key, path, body, status, era, payload]`. Era 2 rows
  keep the SHA-256 of their answer (and a plan's upgrades, compactly). Era 1 rows came from a
  stage-1 export and keep stage 1's answer verbatim: a retry of that request repeats it byte
  for byte, with no `ecosystem` added.
- **Yanks and freezes**: a yanked release stays released but no plan moves to it. A freeze is
  stored as its bounds; frozen days are found by bisect, never enumerated.
- **Exact numbers**: Python integers throughout; days are stored as decimal text.
- **Reads of the whole state**: `GET /summary` is built once per committed state.
  `GET /_test/export` takes a quick capture under the lock (texts that never change once made,
  and fragments rebuilt only when their change counter moved); joining, hashing and sending
  run outside it, and one build serves every export that arrived before its capture.
- **Export/import**: the document (format 3) holds the reset body, the log and a snapshot of
  the state they lead to, with a SHA-256 over its canonical JSON (no key, so an export imports
  into any build). Import replays the log through the same code as live requests: each row
  must give its recorded status and answer digest (era 1: stage 1's answer, ecosystems
  aside), each plan must keep rules 3 and 4, and the result must equal the snapshot. A
  stage-1 export (format 2) imports the same way, every package in plain.

## Dashboard

`GET /dashboard` (no token) serves a page that reads `GET /summary` and then
`GET /exposures?limit=50[&ecosystem=…]` with the token typed into it (a plain text input),
sent as its UTF-8 bytes and never trimmed. Open and Refresh both read with the token now in the
field and the chosen filter; neither changes the field or the filter. A 401 or 403 from `/summary` shows `dashboard-error` and hides the fleet;
a network failure or 5xx shows `dashboard-failure` instead. Summary, rows and messages are
drawn once, after both reads, and only if no newer open, refresh or filter change has started
since. Numbers are parsed as text, so days and risk stay exact at any size. The rows container
holds rows only; loading, empty and "first 50" notes sit beside it.

## Planner

Slots: the upgrades of one `wren`, `heron` or `crane` package to the same release share one
slot; each `plain` upgrade takes its own. A plan never upgrades a deployment outside its
windows or frozen on the day, and never moves to a yanked release. Upgrades are listed by
(deployment, ecosystem, package) and name each release as it was released.

The default planner (`shared_policy` in `exposure/planner.py`) picks slots by the weight they
remove. An open exposure's value is the weight it would keep until its deployment's next
allowed day (in its windows and not frozen) plus 5 days. A non-plain (package, release) slot is
worth the summed gain of every eligible deployment it would move; the release is the package's
newest one outside every advisory when there is one (it closes everything and opens nothing),
otherwise the candidate among the open advisories' closing versions and the newest release
that gains most. A plain upgrade is a slot of its own. Slots are taken greedily by gain
(a pick removes its deployments from the package's other candidates); if slots remain once
nothing gains, closing upgrades are added (free ones into versions already in the plan first)
until rule 4 is met.

`EXPOSURE_PLANNER=starting` selects the stage-2 starting policy, exactly
(`starting_reference` walks every exposure as the spec words it; `starting_policy` gives the
same plans from per-group caches). Import and restart never run a planner: old plans replay
from their stored upgrades.

## How to verify

Commands run from the repository root unless noted. `<venv>` is the harness venv of the
working folder; the play and equivalence tools find the simulator through `WORLD_DIR` (default:
`../starfield-buildathon-2026/challenges/exposure/test` next to this repository).

| What | Command |
|---|---|
| Build and start | `docker build -t exposure-stage-2 stage-2 && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-2`, then `curl -s localhost:8080/health` |
| Supplied checks (suites 1 and 2, and 3 as the overshoot) | from the working folder: `<venv>/bin/python -m harness run --track exposure --repo <this repo> --stage 2 --out <new folder>` |
| Version grammars and orders | `python3 -m unittest discover -s stage-2/tests` |
| Stage-1 exports import and repeat their answers (T25) | make fixtures with `stage-2/tools/stage1_fixtures.py` against a stage-1 container, then `python3 stage-2/tools/era_check.py --url http://127.0.0.1:8080 --fixtures DIR` |
| Default planner against the starting policy (`world_2.audit` each) | `<venv>/bin/python -B stage-2/tools/play.py --seeds 1,2,3,4,5 --policies starting,default` (add `--largest` for the largest quarter) |
| Cached planner equals its reference | `<venv>/bin/python -B stage-2/tools/plan_equivalence.py --seeds 1,2,3` |
| Independent black-box checks | `cd verification/stage-2` and see its README |

`tools/` and `tests/` are for development and verification only and are not copied into the image.
