# Exposure, stage 4

## Build and start

From this folder (`stage-4/`), one command builds the image and starts the service on port 8080:

```sh
docker build -t exposure-stage-4 . && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-4
```

`GET http://127.0.0.1:8080/health` answers `200 {"status":"ok"}` once the service is ready.
Nothing is downloaded at run time: the image uses the Python standard library only.

Configuration (environment):

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | Port the HTTP server listens on |
| `EXPOSURE_DATA` | `/var/lib/exposure/state.db` | SQLite file holding all state (kept across a container restart) |
| `EXPOSURE_PLANNER` | unset | `starting` selects the stage-4 starting policy, for measurement only; anything else (or unset) uses the default planner |

To run without Docker (Python 3.12 or newer): `PORT=8080 EXPOSURE_DATA=/tmp/exposure/state.db python3 -m exposure`.

## Structure

| Module | Role |
|---|---|
| `exposure/server.py` | HTTP/1.1 front end (stdlib `ThreadingHTTPServer`); every error in the JSON envelope |
| `exposure/api.py` | Routing, tokens and permissions, reads, `/_test` endpoints |
| `exposure/ops.py` | The POSTs (releases, advisories, amendments, withdrawals, flags, scans, changes, tokens, plans, yanks, freezes, acceptances) and the rest of the check order, shared by live requests and replay |
| `exposure/versions.py` | The four ecosystems' version grammars and orders: `order_key(ecosystem, text)` |
| `exposure/validate.py` | Strict JSON parsing and field, id and name formats |
| `exposure/model.py` | In-memory state: deployments (with every scan and change at its moment, and their history), advisories (with every version at its moment), acceptances, releases (by order key, text as released, with `requires`), yanks, freezes, advisories, exposures (with every open interval), plans, tokens; `via` |
| `exposure/planner.py` | Plan policies with slot counting; the stage-3 starting policy, exact (stage 4 hides accepted exposures from it, see Planner) |
| `exposure/joint.py` | Stage-3 rules 3 and 4: requirements of and on a deployment's upgraded packages (`broken`), and the smallest set of upgrades that closes an exposure (`joint_set`) |
| `exposure/store.py` | SQLite persistence: the reset body and one fsync'd log row per remembered request |
| `exposure/dashboard.py`, `exposure/static/` | `GET /dashboard` and its two same-origin assets (`dashboard.html`, `app.css`, `app.js`); the page reads the fleet in the browser with the typed token |
| `exposure/transfer.py` | `/_test/export`, `/_test/import` (this service's format 5, the stage-3 format 4, the stage-2 format 3 and the stage-1 format 2) and the replay that rebuilds state from the log |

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
- **Log rows and eras**: a row is `[caller, key, path, body, status, era, payload]`. Era 4 rows
  are this service's, era 3 rows came from a stage-3 export and era 2 rows from a stage-2
  export: all keep the SHA-256 of their answer (and a plan's upgrades, compactly), and each is
  decided by the rules of its stage (era 3: no `since`, no late scans, advisory answers without
  `amended_day`/`withdrawn_day`; era 2: also no `requires`). Era 1 rows came from a stage-1 export and keep
  stage 1's answer verbatim: a retry of that request repeats it byte for byte, with no
  `ecosystem` added.
- **Requirements and `via`**: a release keeps its `requires` by version. An exposure's `via`
  comes from the deployment's current scan: edges are what the release each package runs
  lists, between packages it runs; top-level packages are those no other requires; names are
  sorted, cycles end the walk. Cached per scan.
- **Exposures over time (stage 4)**: every request has a moment (day, acceptance order). A
  deployment keeps its scans and an advisory its versions (publication, amendments,
  withdrawal) in moment order; the open intervals of one (deployment, advisory) pair are
  derived by walking both in moment order, so a scan up to 14 days late, an amendment or a
  withdrawal re-derives only the pairs it touches. `fix_by` is worked out when read, from the
  severity on the day read. Acceptances are kept per pair; on an accepted day an exposure
  weighs 0 and is not overdue.
- **Reading the past (`as_of`)**: each deployment keeps an entry per day it changed
  (criticality, windows, scan, last scan day), rebuilt from its moments after a late scan, and
  every open interval is kept. A past read bisects to the end of the day; version and `via`
  come from that day's scan. Past days' summaries are made in one sweep over the intervals
  (difference arrays, cut where severity, criticality, exploitation, acceptance or overdue
  change) and kept until a late scan or a late exploit flag rewrites the days from its own on.
- **Reading what was known (`known`)**: the log is cut at the first accepted request whose day
  is above `known`; only deployments with a scan accepted after the cut (and dated by `as_of`)
  are re-derived from the scans before it, and exploit flags after it are not counted. A known
  summary never changes and is kept per (as_of, cut). `as_of` runs from
  the read floor (0, or the highest day of an imported stage-2 document, kept in the store) to
  the highest accepted day.
- **Yanks and freezes**: a yanked release stays released but no plan moves to it. A freeze is
  stored as its bounds; frozen days are found by bisect, never enumerated.
- **Exact numbers**: Python integers throughout; days are stored as decimal text.
- **Reads of the whole state**: `GET /summary` is built once per committed state.
  `GET /_test/export` takes a quick capture under the lock (texts that never change once made,
  and fragments rebuilt only when their change counter moved); joining, hashing and sending
  run outside it, and one build serves every export that arrived before its capture.
- **Export/import**: the document (format 5) holds the reset body, the log and a snapshot of
  the state they lead to, with a SHA-256 over its canonical JSON (no key, so an export imports
  into any build). Import replays the log through the same code as live requests: each row
  must give its recorded status and answer digest (era 1: stage 1's answer, ecosystems
  aside), each plan must keep rules 3 and 4 of its own stage, and the result must equal the
  snapshot (with each release's `requires`, the read floor, acceptances and each advisory's
  amendment and withdrawal days). History is rebuilt by the replay, so it is never truncated.
  A stage-3 export (format 4) imports under stage-3 rules; after it (and after any older
  export) no scan and no `known` may be dated before the highest day it reached. A stage-2 export (format 3) imports the same way under
  stage-2 rules and sets the read floor to its highest day; a stage-1 export (format 2) imports
  every package in plain, readable from day 0.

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

Stage 3 (rule 3): a deployment's upgrades are carried out together; afterwards every
requirement of an upgraded package, and every requirement on one, must hold. Rule 4: while
slots remain, no set of upgrades of one deployment that rule 3 lets join the plan and that fits
the remaining slots may close an open exposure. `joint.joint_set` finds the smallest such set
by a breadth-first repair search (mend the first broken requirement by moving the required
package into its range or the requiring one to any newer release; each package once, never one
the plan already moves).

The default planner (`shared_policy3`) starts from the stage-2 choice (`shared_policy`, below),
keeps on each deployment only the moves rule 3 allows together, then adds the smallest closing
sets in rank order until no set closes anything or the slots are full. The stage-2 choice
picks slots by the weight they
remove. An open exposure's value is the weight it would keep until its deployment's next
allowed day (in its windows and not frozen) plus 5 days. A non-plain (package, release) slot is
worth the summed gain of every eligible deployment it would move; the release is the package's
newest one outside every advisory when there is one (it closes everything and opens nothing),
otherwise the candidate among the open advisories' closing versions and the newest release
that gains most. A plain upgrade is a slot of its own. Slots are taken greedily by gain
(a pick removes its deployments from the package's other candidates); if slots remain once
nothing gains, closing upgrades are added (free ones into versions already in the plan first)
until rule 4 is met.

Stage 4: on a plan's day every open exposure accepted on that day is left off what the planner
sees (and off rule 4 in the replay check of recorded plans), then put back.

`EXPOSURE_PLANNER=starting` selects the starting policy as worded (stage 3's, with exposures
accepted on the plan's day left off)
(`starting_policy3`): walk the ranked list adding the oldest closing release that fits and
that rule 3 allows; walk again after progress; when a walk adds nothing, add the smallest
closing set of the first exposure one closes, and walk again; stop when there is none. Import and restart never run a planner: old plans replay
from their stored upgrades.

## How to verify

Commands run from the repository root unless noted. `<venv>` is the harness venv of the
working folder; the play and equivalence tools find the simulator through `WORLD_DIR` (default:
`../starfield-buildathon-2026/challenges/exposure/test` next to this repository).

| What | Command |
|---|---|
| Build and start | `docker build -t exposure-stage-4 stage-4 && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-4`, then `curl -s localhost:8080/health` |
| Supplied checks (suites 1 to 4) | from the working folder: `<venv>/bin/python -m harness run --track exposure --repo <this repo> --stage 4 --out <new folder>` |
| Version grammars and orders, stage-1 import refusals | `python3 -m unittest discover -s stage-4/tests` |
| Stage-1 exports import and repeat their answers | make fixtures with `stage-4/tools/stage1_fixtures.py` against a stage-1 container, then `python3 stage-4/tools/era_check.py --url http://127.0.0.1:8080 --fixtures DIR` |
| Default planner against the starting policy (`world_4.audit` each: rules 3 and 4, `via`, past and known reads) | `<venv>/bin/python -B stage-4/tools/play.py --seeds 1,2 --policies starting,default [--profile standard\|shared\|staggered\|interrupted] [--roundtrip]` (add `--largest` for the largest quarter) |
| Past reads at full volume, 50 in flight (stage-3 shapes) | `python3 stage-4/tools/fullpast.py` |
| Independent black-box checks | `cd verification/stage-4` and see its README |

`tools/` and `tests/` are for development and verification only and are not copied into the image.
