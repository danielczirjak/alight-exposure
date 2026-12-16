# Stage 1 requirements ledger

Source: `starfield-buildathon-2026/challenges/exposure/spec/stage-1.md` (cited as §n).
Owner: the seat that delivers the line. B = builder, V = verifier (checks), R = reviewer, A = auditor, L = lead.
States: open, built, verified, rejected.
Revision 2 (auditor second reading): R10, R16, R17, R18, R30, R35, R43, R44, R68, R71, R87–R90 restated, R91 added. Interpretation I2 corrected: a body-id 404 (unknown team) comes after the key step and is remembered. I7: integrity over canonical parsed JSON. A line is verified only with check evidence from V or R, never from the builder alone.

Work items: WI-1 = complete service per §1–§13 with the §14 starting policy as planner (B).
WI-2 = better planner than §14, starting policy kept selectable for measurement (B).
Independent checks written from the spec (V). Review of each committed revision (R). Second reading and final sign-off (A).

| # | § | Requirement | Owner | State |
|---|---|---|---|---|
| R1 | §1.1 | What a deployment runs is exactly its latest scan; no other request (plan, change, advisory) alters it | B | open |
| R2 | §1.2 | Exposed exactly while running the advisory's package at a version inside one of its ranges | B | open |
| R3 | §1.3 | Plan upgrades only deployments whose windows include the plan's day (as of that day, after changes) | B | open |
| R4 | §1.3 | Plan upgrades only packages the deployment runs | B | open |
| R5 | §1.3 | Plan upgrades only to a released version newer than the one running | B | open |
| R6 | §1.3 | At most `slots` upgrades; at most one per (deployment, package) | B | open |
| R7 | §1.4 | Fewer than `slots` only when no further upgrade allowed by R3–R6 would close an open exposure | B | open |
| R8 | §1.5 | fix-by set when the exposure opens, never changes (not by changes, flags, rescans that keep it open) | B | open |
| R9 | §1 | R1–R8 and every rule below hold under concurrent requests (up to 50 in flight) and retries | B | open |
| R10 | §1 | Days are integers with no upper bound (2^63, 2^53+1 and opened_day+180 on them stay exact); all arithmetic exact, no floats | B | open |
| R11 | §1 | Teams and deployments exist only from the reset; they are never created by other requests | B | open |
| R12 | §2 | `stage-1/` holds Dockerfile, RUN.md (one command builds and starts, no manual setup) and source | B | open |
| R13 | §2 | Service listens on `$PORT`; only HTTP behaviour is used | B | open |
| R14 | §2 | No outbound network at run time: every dependency installed at `docker build` | B | open |
| R15 | §2 | First healthy response within 60 s of start, on 2 vCPU / 3 GiB | B | open |
| R16 | §2 | Every request answered within 1 s (10 s only for reset/import; GET /_test/export has 1 s) at the full data volume (20 teams, 300 deployments, 100 packages, 3,000 releases, 600 advisories, 30 packages/deployment, 180 days; worst case about 180,000 open exposures plus a quarter of remembered responses), with 50 in flight | B | open |
| R17 | §2 | State survives a restart, including a kill with no shutdown: the state change, the highest day and the remembered response commit in one durable transaction before the reply, serialised with the stale and key checks | B | open |
| R18 | §3 | Every state-changing request except /_test/* carries `day`, integer >= 0; otherwise 422 validation_failed | B | open |
| R19 | §3 | The day comes from the request, never the clock | B | open |
| R20 | §3 | `day` lower than the highest accepted day is 409 stale_time and changes nothing; an equal day is fine | B | open |
| R21 | §3 | Highest accepted day rises only with a 200/201 response; a refused request never raises it | B | open |
| R22 | §3 | Day d is in a deployment's windows when d mod 7 is one of `windows` | B | open |
| R23 | §3 | Version = MAJOR.MINOR.PATCH, non-negative integers of at most 9 digits, no leading zero (`0` allowed), nothing else; anything else where a version is expected is 422 | B | open |
| R24 | §3 | Versions compare numerically per component (1.10.0 newer than 1.9.0) | B | open |
| R25 | §3 | Range: inside when (introduced null or v >= introduced) and (fixed null or v < fixed) | B | open |
| R26 | §3 | When both bounds are versions, introduced must be older than fixed; otherwise 422 | B | open |
| R27 | §3 | Package names match `^[a-z0-9][a-z0-9-]{0,63}$`; otherwise 422 | B | open |
| R28 | §3 | team_id, deployment_id, advisory_id match `^[A-Za-z0-9_.:-]{1,64}$` wherever given in a body; otherwise 422 | B | open |
| R29 | §3 | Ordering by names/ids is plain character-by-character string comparison | B | open |
| R30 | §4 | GET /health returns 200 with JSON body {"status":"ok"} once ready, no token needed (the harness counts a start as healthy only with that body) | B | open |
| R31 | §4 | Every error is `{"error":{"code","message"}}` with the status the spec gives | B | open |
| R32 | §4 | Malformed body, missing field, wrong type (booleans and floats are not integers), out-of-range value: 422 validation_failed | B | open |
| R33 | §4 | An unnamed field in the body or in any nested object: 422 | B | open |
| R34 | §4 | Unknown id in a path: 404 not_found | B | open |
| R35 | §4 | Check order: token (401), permission (403), path ids (404), body (422), repeated key (§12), stale_time (409), then state (404 unknown team in a body, 409s). Ids in a body or query are state, not path: GET /exposures answers 422 for a bad limit/after before 404 for an unknown deployment_id | B | open |
| R36 | §4 | POST /_test/reset (no token) replaces all state with the body and returns 204 | B | open |
| R37 | §4 | Reset validation: ids and tokens unique non-empty strings (tokens unique across all callers), criticality integer 1–5, windows non-empty distinct integers 0–6, every team_id a listed team, no unnamed fields; invalid body is 422 and changes nothing | B | open |
| R38 | §4 | After reset: highest day 0, no releases, advisories, scans, plans, rotated tokens or remembered retries | B | open |
| R39 | §5 | Every endpoint except /health and /_test/* needs `Authorization: Bearer <token>`; missing or unknown token is 401 unauthenticated | B | open |
| R40 | §5 | Known token not allowed for the call: 403 forbidden | B | open |
| R41 | §5 | Permissions: feed = releases, advisories, exploited; scanner = scans; team = its own deployments and their exposures; ops = plans, changes, tokens, read every deployment, exposure, advisory and the summary | B | open |
| R42 | §5 | Another team's deployment is 404 to a team (GET deployment and the exposures filter) | B | open |
| R43 | §5 | POST /tokens (ops): body has `token` (non-empty string, else 422), `day` and exactly one of `role` (`feed` or `scanner`) and `team_id`; anything else 422 | B | open |
| R44 | §5 | Unknown team in POST /tokens: 404 not_found, decided after the key step and stale_time, and remembered for retries like any refusal | B | open |
| R45 | §5 | A token any caller holds or has ever held (reset tokens, ops token, rotated-out tokens): 409 token_taken | B | open |
| R46 | §5 | After rotation the old token is unknown (401) and the new one acts as that caller; 200 answer `{"token":{"team_id" or "role", "day"}}` never repeats the token | B | open |
| R47 | §6 | POST /releases (feed) returns 201 `{"release":{package,version,day}}`; a package exists once it has a release | B | open |
| R48 | §6 | Re-releasing an existing package+version: 409 already_released | B | open |
| R49 | §7 | POST /advisories (feed) validation: id, package name, 1–10 ranges each with exactly `introduced` and `fixed`, severity integer 0–100, likelihood integer 0–1000 | B | open |
| R50 | §7 | Advisory package need not be released yet | B | open |
| R51 | §7 | Known advisory_id: 409 already_exists | B | open |
| R52 | §7 | 201 answer shape with published_day = request day and exploited_day null | B | open |
| R53 | §9 | Publication opens exposures on every deployment already running an affected version, opened_day = publication day | B | open |
| R54 | §7 | POST /advisories/{id}/exploited (feed) returns 200 with exploited_day; already flagged 409 already_exploited; unknown id 404 | B | open |
| R55 | §7 | GET /advisories/{id} (ops) returns `{"advisory":{...}}` | B | open |
| R56 | §8 | POST /deployments/{id}/scans (scanner) returns 200 `{"deployment":{...}}`; the list replaces everything run; empty list = runs nothing | B | open |
| R57 | §8 | A package listed twice in a scan: 422 | B | open |
| R58 | §8 | An unreleased package+version in a scan: 409 unknown_release (nothing changes) | B | open |
| R59 | §9 | A scan opens exposures that start to hold (opened_day = scan day) and closes ones that stop; one that keeps holding across a scan (version changed but still inside) stays open with its opened_day and fix_by, `version` showing what now runs | B | open |
| R60 | §8 | GET /deployments/{id} (own team, ops): fields deployment_id, team_id, criticality, windows, packages (package order), last_scan_day (null before first scan) | B | open |
| R61 | §8 | POST /deployments/{id}/changes (ops): `day` plus at least one of criticality, windows (validated as in reset); 200 deployment | B | open |
| R62 | §8 | From the change day on, record, weights and later plans use the new values; open exposures keep their fix_by | B | open |
| R63 | §9 | Exposure fields: deployment_id, advisory_id, package, version, opened_day, fix_by, exploited, overdue | B | open |
| R64 | §9 | fix_by = opened_day + 7 (severity >= 90), +30 (70–89), +90 (40–69), +180 (< 40) | B | open |
| R65 | §9 | exploited true once the advisory has exploited_day | B | open |
| R66 | §9 | overdue true when the highest accepted day > fix_by | B | open |
| R67 | §9 | An exposure that closes and later holds again is a new exposure (new opened_day, new fix_by) | B | open |
| R68 | §9 | GET /exposures: open exposures only, ordered by the pair (deployment_id, advisory_id), never by a joined string; team sees own, ops all; `{"exposures","has_more"}` | B | open |
| R69 | §9 | `deployment_id` filter; unknown, or another team's to a team: 404 | B | open |
| R70 | §9 | `limit` 1–500, default 100; out of range or not an integer: 422 | B | open |
| R71 | §9 | `after` = `<deployment_id>/<advisory_id>` continues strictly after that pair, compared as a pair (deployments d, d-1, d.1, d:1 page correctly at limit=1); key need not exist; not two ids joined by `/`: 422 | B | open |
| R72 | §9 | has_more true exactly when more exposures follow the page | B | open |
| R73 | §10 | POST /plans (ops) `{day, slots}`, slots integer 0–1000; 201 `{"plan":{day,slots,upgrades:[{deployment_id,package,version}]}}` | B | open |
| R74 | §10 | One plan per day: a second plan for a day is 409 already_planned | B | open |
| R75 | §10 | An upgrade closes an exposure when the advisory's ranges do not contain the upgrade version | B | open |
| R76 | §10 | A plan changes nothing a deployment runs | B | open |
| R77 | §11 | weight = criticality(on d) × severity × (10 if exploited_day <= d) × (5 if d > fix_by) | B | open |
| R78 | §11 | GET /summary (ops) `{day, open_exposures, overdue, exploited_open, risk}` as of the highest accepted day | B | open |
| R79 | §12 | Idempotency-Key header (1–200 characters) required on the seven POSTs; missing or invalid: 422 | B | open |
| R80 | §12 | Keys are scoped to the caller, not the token; kept across token rotation | B | open |
| R81 | §12 | Same key + same body on the same path replays the first response (status and body), changing nothing, including a first response that was a refusal | B | open |
| R82 | §12 | Same key with a different body or a different path: 409 idempotency_key_reuse | B | open |
| R83 | §12 | A repeat is recognised before stale_time | B | open |
| R84 | §12 | Repeats are recognised after a restart, including a kill | B | open |
| R85 | §12 | Concurrent requests with the same key execute once | B | open |
| R86 | §13 | GET /_test/export returns a document holding teams, deployments, tokens, releases, advisories, scans, changes, new tokens, exposures, plans, highest day and completed responses | B | open |
| R87 | §13 | POST /_test/import replaces all state with the document (204): keys, tokens, token history, exposures and plans the importer had and the document lacks are gone; afterwards behaves exactly as the exporter would. Reset and import are atomic and durable across a kill | B | open |
| R88 | §13 | Import of a document the service did not produce (tampered, foreign, malformed): 422, nothing changes. Integrity over canonical parsed content (re-serialised JSON still imports) plus strict invariant validation that stands on its own | B | open |
| R89 | §11/§14 | Planner beats the §14 starting policy on quarter loss on sample quarters; the R3–R7 oracle holds on every plan of every sample quarter played | B | open |
| R90 | §14 | Starting policy implemented exactly as written and selectable only by environment variable (no endpoint, body field or header); the better planner is the default | B | open |
| R91 | §0 | No source code, API documentation or schemas from existing products in this domain are used | B | open |
