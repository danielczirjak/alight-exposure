# Stage 1 requirements ledger

Source: `starfield-buildathon-2026/challenges/exposure/spec/stage-1.md` (cited as §n).
Owner: the seat that delivers the line. B = builder, V = verifier (checks), R = reviewer, A = auditor, L = lead.
States: open, built, verified, rejected.
WI-1 at 01d590a: verified by verifier (run.py 244/246, container_checks 10/10, §14 450/450 plans, scale --worst) and reviewer (harness stage 1 pass, run.py 164/164, two world_1 quarters audited, kill+restart). Rejected: R16 (50 exports in flight 1.83 s; one slots=1000 plan 1.07 s), R31 (stdlib HTML error pages), R32/R37/R43 (lone surrogate gives 500), R86 (no scan/change/grant records in export), R88 (10 of 11 single-field edits accepted with recomputed digest). Fixes owed by builder before WI-2.
cffffcc (WI-2 + fixes): verifier accepts R3–R7, R32, R37, R43, R73–R77, R86–R90 (R89: loss −51.4% vs §14 over seeds 1–5 and 101–105, every seed lower); rejects R31 (HTML on other methods, long headers/URLs) and R16 (50 exports in flight up to 8.6 s). Reviewer partial recheck pending.
Gap question 1 (auditor, on afb77f6): 20 unexercised requirements opened as R92–R111; R91 needs an attestation, not a check.
FINAL: stage-1 accepted by auditor at 46d5a61 (product identical to 71540d2). Isolated harness: stage 1 pass, claimed stage 1. R108 (docker restart with 20 writers, 2,020 releases replayed) and R111 (RUN.md as written) verified. harness check: only the submission-level files missing. Known limit kept: R88 cannot detect a fully consistent rewrite with a recomputed digest.
71540d2 (71540d29dc3b…): accepted by verifier (R16 exports+writes max 0.120 s, R31 versionless lines answered, run.py 278/278, container 13/13, kill 9/9, harness pass, R117 two imports / import+reset pass) and reviewer (R16 incl. stale-fragment publications max 0.428 s, R31 40/40 raw-socket cases, R86–R88, R17 store error path, import races incl. two imports + reset, harness pass, run.py 203/203). Remaining: auditor sign-off lines R108, R111.
e2d365e (fixes for R16, R31, R106, R112, R116): reviewer and verifier both reject R16 (25 exports + 25 writes in flight: slowest 1.55–2.63 s, export rebuilt under the lock after every write) and R31 (request line without a version: connection closed, no bytes). Verifier passes R92–R107, R109, R110, R112–R116 and the import-linearisation check; reviewer confirms R112, R89 (fresh seeds 511–514, mean 51.8), R90. R91 closed by builder attestation.
Gap question 2 (verifier, on 6c3895f): five more opened as R112–R116. R106 failed on cffffcc (non-ASCII and newline tokens answered 200 but could not authenticate); ruled: UTF-8 header tokens must work, header-unsafe tokens on POST /tokens are 422, reset unchanged.
Revision 2 (auditor second reading): R10, R16, R17, R18, R30, R35, R43, R44, R68, R71, R87–R90 restated, R91 added. Interpretation I2 corrected: a body-id 404 (unknown team) comes after the key step and is remembered. I7: integrity over canonical parsed JSON. A line is verified only with check evidence from V or R, never from the builder alone.

Work items: WI-1 = complete service per §1–§13 with the §14 starting policy as planner (B).
WI-2 = better planner than §14, starting policy kept selectable for measurement (B).
Independent checks written from the spec (V). Review of each committed revision (R). Second reading and final sign-off (A).

| # | § | Requirement | Owner | State |
|---|---|---|---|---|
| R1 | §1.1 | What a deployment runs is exactly its latest scan; no other request (plan, change, advisory) alters it | B | verified |
| R2 | §1.2 | Exposed exactly while running the advisory's package at a version inside one of its ranges | B | verified |
| R3 | §1.3 | Plan upgrades only deployments whose windows include the plan's day (as of that day, after changes) | B | verified |
| R4 | §1.3 | Plan upgrades only packages the deployment runs | B | verified |
| R5 | §1.3 | Plan upgrades only to a released version newer than the one running | B | verified |
| R6 | §1.3 | At most `slots` upgrades; at most one per (deployment, package) | B | verified |
| R7 | §1.4 | Fewer than `slots` only when no further upgrade allowed by R3–R6 would close an open exposure | B | verified |
| R8 | §1.5 | fix-by set when the exposure opens, never changes (not by changes, flags, rescans that keep it open) | B | verified |
| R9 | §1 | R1–R8 and every rule below hold under concurrent requests (up to 50 in flight) and retries | B | verified |
| R10 | §1 | Days are integers with no upper bound (2^63, 2^53+1 and opened_day+180 on them stay exact); all arithmetic exact, no floats | B | verified |
| R11 | §1 | Teams and deployments exist only from the reset; they are never created by other requests | B | verified |
| R12 | §2 | `stage-1/` holds Dockerfile, RUN.md (one command builds and starts, no manual setup) and source | B | verified |
| R13 | §2 | Service listens on `$PORT`; only HTTP behaviour is used | B | verified |
| R14 | §2 | No outbound network at run time: every dependency installed at `docker build` | B | verified |
| R15 | §2 | First healthy response within 60 s of start, on 2 vCPU / 3 GiB | B | verified |
| R16 | §2 | Every request answered within 1 s (10 s only for reset/import; GET /_test/export has 1 s) at the full data volume (20 teams, 300 deployments, 100 packages, 3,000 releases, 600 advisories, 30 packages/deployment, 180 days; worst case about 180,000 open exposures plus a quarter of remembered responses), with 50 in flight | B | verified |
| R17 | §2 | State survives a restart, including a kill with no shutdown: the state change, the highest day and the remembered response commit in one durable transaction before the reply, serialised with the stale and key checks | B | verified |
| R18 | §3 | Every state-changing request except /_test/* carries `day`, integer >= 0; otherwise 422 validation_failed | B | verified |
| R19 | §3 | The day comes from the request, never the clock | B | verified |
| R20 | §3 | `day` lower than the highest accepted day is 409 stale_time and changes nothing; an equal day is fine | B | verified |
| R21 | §3 | Highest accepted day rises only with a 200/201 response; a refused request never raises it | B | verified |
| R22 | §3 | Day d is in a deployment's windows when d mod 7 is one of `windows` | B | verified |
| R23 | §3 | Version = MAJOR.MINOR.PATCH, non-negative integers of at most 9 digits, no leading zero (`0` allowed), nothing else; anything else where a version is expected is 422 | B | verified |
| R24 | §3 | Versions compare numerically per component (1.10.0 newer than 1.9.0) | B | verified |
| R25 | §3 | Range: inside when (introduced null or v >= introduced) and (fixed null or v < fixed) | B | verified |
| R26 | §3 | When both bounds are versions, introduced must be older than fixed; otherwise 422 | B | verified |
| R27 | §3 | Package names match `^[a-z0-9][a-z0-9-]{0,63}$`; otherwise 422 | B | verified |
| R28 | §3 | team_id, deployment_id, advisory_id match `^[A-Za-z0-9_.:-]{1,64}$` wherever given in a body; otherwise 422 | B | verified |
| R29 | §3 | Ordering by names/ids is plain character-by-character string comparison | B | verified |
| R30 | §4 | GET /health returns 200 with JSON body {"status":"ok"} once ready, no token needed (the harness counts a start as healthy only with that body) | B | verified |
| R31 | §4 | Every error is `{"error":{"code","message"}}` with the status the spec gives | B | verified |
| R32 | §4 | Malformed body, missing field, wrong type (booleans and floats are not integers), out-of-range value: 422 validation_failed | B | verified |
| R33 | §4 | An unnamed field in the body or in any nested object: 422 | B | verified |
| R34 | §4 | Unknown id in a path: 404 not_found | B | verified |
| R35 | §4 | Check order: token (401), permission (403), path ids (404), body (422), repeated key (§12), stale_time (409), then state (404 unknown team in a body, 409s). Ids in a body or query are state, not path: GET /exposures answers 422 for a bad limit/after before 404 for an unknown deployment_id | B | verified |
| R36 | §4 | POST /_test/reset (no token) replaces all state with the body and returns 204 | B | verified |
| R37 | §4 | Reset validation: ids and tokens unique non-empty strings (tokens unique across all callers), criticality integer 1–5, windows non-empty distinct integers 0–6, every team_id a listed team, no unnamed fields; invalid body is 422 and changes nothing | B | verified |
| R38 | §4 | After reset: highest day 0, no releases, advisories, scans, plans, rotated tokens or remembered retries | B | verified |
| R39 | §5 | Every endpoint except /health and /_test/* needs `Authorization: Bearer <token>`; missing or unknown token is 401 unauthenticated | B | verified |
| R40 | §5 | Known token not allowed for the call: 403 forbidden | B | verified |
| R41 | §5 | Permissions: feed = releases, advisories, exploited; scanner = scans; team = its own deployments and their exposures; ops = plans, changes, tokens, read every deployment, exposure, advisory and the summary | B | verified |
| R42 | §5 | Another team's deployment is 404 to a team (GET deployment and the exposures filter) | B | verified |
| R43 | §5 | POST /tokens (ops): body has `token` (non-empty string, else 422), `day` and exactly one of `role` (`feed` or `scanner`) and `team_id`; anything else 422 | B | verified |
| R44 | §5 | Unknown team in POST /tokens: 404 not_found, decided after the key step and stale_time, and remembered for retries like any refusal | B | verified |
| R45 | §5 | A token any caller holds or has ever held (reset tokens, ops token, rotated-out tokens): 409 token_taken | B | verified |
| R46 | §5 | After rotation the old token is unknown (401) and the new one acts as that caller; 200 answer `{"token":{"team_id" or "role", "day"}}` never repeats the token | B | verified |
| R47 | §6 | POST /releases (feed) returns 201 `{"release":{package,version,day}}`; a package exists once it has a release | B | verified |
| R48 | §6 | Re-releasing an existing package+version: 409 already_released | B | verified |
| R49 | §7 | POST /advisories (feed) validation: id, package name, 1–10 ranges each with exactly `introduced` and `fixed`, severity integer 0–100, likelihood integer 0–1000 | B | verified |
| R50 | §7 | Advisory package need not be released yet | B | verified |
| R51 | §7 | Known advisory_id: 409 already_exists | B | verified |
| R52 | §7 | 201 answer shape with published_day = request day and exploited_day null | B | verified |
| R53 | §9 | Publication opens exposures on every deployment already running an affected version, opened_day = publication day | B | verified |
| R54 | §7 | POST /advisories/{id}/exploited (feed) returns 200 with exploited_day; already flagged 409 already_exploited; unknown id 404 | B | verified |
| R55 | §7 | GET /advisories/{id} (ops) returns `{"advisory":{...}}` | B | verified |
| R56 | §8 | POST /deployments/{id}/scans (scanner) returns 200 `{"deployment":{...}}`; the list replaces everything run; empty list = runs nothing | B | verified |
| R57 | §8 | A package listed twice in a scan: 422 | B | verified |
| R58 | §8 | An unreleased package+version in a scan: 409 unknown_release (nothing changes) | B | verified |
| R59 | §9 | A scan opens exposures that start to hold (opened_day = scan day) and closes ones that stop; one that keeps holding across a scan (version changed but still inside) stays open with its opened_day and fix_by, `version` showing what now runs | B | verified |
| R60 | §8 | GET /deployments/{id} (own team, ops): fields deployment_id, team_id, criticality, windows, packages (package order), last_scan_day (null before first scan) | B | verified |
| R61 | §8 | POST /deployments/{id}/changes (ops): `day` plus at least one of criticality, windows (validated as in reset); 200 deployment | B | verified |
| R62 | §8 | From the change day on, record, weights and later plans use the new values; open exposures keep their fix_by | B | verified |
| R63 | §9 | Exposure fields: deployment_id, advisory_id, package, version, opened_day, fix_by, exploited, overdue | B | verified |
| R64 | §9 | fix_by = opened_day + 7 (severity >= 90), +30 (70–89), +90 (40–69), +180 (< 40) | B | verified |
| R65 | §9 | exploited true once the advisory has exploited_day | B | verified |
| R66 | §9 | overdue true when the highest accepted day > fix_by | B | verified |
| R67 | §9 | An exposure that closes and later holds again is a new exposure (new opened_day, new fix_by) | B | verified |
| R68 | §9 | GET /exposures: open exposures only, ordered by the pair (deployment_id, advisory_id), never by a joined string; team sees own, ops all; `{"exposures","has_more"}` | B | verified |
| R69 | §9 | `deployment_id` filter; unknown, or another team's to a team: 404 | B | verified |
| R70 | §9 | `limit` 1–500, default 100; out of range or not an integer: 422 | B | verified |
| R71 | §9 | `after` = `<deployment_id>/<advisory_id>` continues strictly after that pair, compared as a pair (deployments d, d-1, d.1, d:1 page correctly at limit=1); key need not exist; not two ids joined by `/`: 422 | B | verified |
| R72 | §9 | has_more true exactly when more exposures follow the page | B | verified |
| R73 | §10 | POST /plans (ops) `{day, slots}`, slots integer 0–1000; 201 `{"plan":{day,slots,upgrades:[{deployment_id,package,version}]}}` | B | verified |
| R74 | §10 | One plan per day: a second plan for a day is 409 already_planned | B | verified |
| R75 | §10 | An upgrade closes an exposure when the advisory's ranges do not contain the upgrade version | B | verified |
| R76 | §10 | A plan changes nothing a deployment runs | B | verified |
| R77 | §11 | weight = criticality(on d) × severity × (10 if exploited_day <= d) × (5 if d > fix_by) | B | verified |
| R78 | §11 | GET /summary (ops) `{day, open_exposures, overdue, exploited_open, risk}` as of the highest accepted day | B | verified |
| R79 | §12 | Idempotency-Key header (1–200 characters) required on the seven POSTs; missing or invalid: 422 | B | verified |
| R80 | §12 | Keys are scoped to the caller, not the token; kept across token rotation | B | verified |
| R81 | §12 | Same key + same body on the same path replays the first response (status and body), changing nothing, including a first response that was a refusal | B | verified |
| R82 | §12 | Same key with a different body or a different path: 409 idempotency_key_reuse | B | verified |
| R83 | §12 | A repeat is recognised before stale_time | B | verified |
| R84 | §12 | Repeats are recognised after a restart, including a kill | B | verified |
| R85 | §12 | Concurrent requests with the same key execute once | B | verified |
| R86 | §13 | GET /_test/export returns a document holding teams, deployments, tokens, releases, advisories, scans, changes, new tokens, exposures, plans, highest day and completed responses | B | verified |
| R87 | §13 | POST /_test/import replaces all state with the document (204): keys, tokens, token history, exposures and plans the importer had and the document lacks are gone; afterwards behaves exactly as the exporter would. Reset and import are atomic and durable across a kill | B | verified |
| R88 | §13 | Import of a document the service did not produce (tampered, foreign, malformed): 422, nothing changes. A keyless seal over canonical parsed content (re-serialised JSON still imports; any build of the folder imports it), plus invariant cross-checks strong enough that any single-field edit is refused even with the seal recomputed (current records vs scan/change records vs remembered answers). Known limit: a fully consistent rewrite with a recomputed seal cannot be told apart without a secret, and a secret would break cross-build import | B | verified |
| R89 | §11/§14 | Planner beats the §14 starting policy on quarter loss on sample quarters; the R3–R7 oracle holds on every plan of every sample quarter played | B | verified |
| R90 | §14 | Starting policy implemented exactly as written and selectable only by environment variable (no endpoint, body field or header); the better planner is the default | B | verified |
| R91 | §0 | No source code, API documentation or schemas from existing products in this domain are used | B | verified |
| R92 | §13 | After an import and after a kill, restored state drives new work exactly as the exporter's would: a publication opens on a restored scan, a scan opens and closes on a restored advisory, and a plan for a new day equals the exporter's and passes R3–R7 | V | verified |
| R93 | §2 | A kill under load mid-publication (opening ~300 exposures), mid-scan, mid-rotation and mid-plan leaves each request all-or-nothing, including its remembered response | V | verified |
| R94 | §2 | Whatever was told to any caller before a kill (a GET that showed a release; already_released to a second key) still holds after it | V | verified |
| R95 | §13 | An export taken while writes are running imports cleanly, holds an effect iff it holds its remembered response, and answers within 1 s | V | verified |
| R96 | §1 | Plans raced against scans and window changes still satisfy R3–R7 against some serial order | V | verified |
| R97 | §12 | 50 concurrent requests on one key with two bodies, and again with two paths: one effect; the rest replay or 409 idempotency_key_reuse | V | verified |
| R98 | §5 | Rotation raced with writers on the old token: anything sent after the rotation's 200 arrived is 401 | V | verified |
| R99 | §2 | Worst plan search timed: 10 ranges per advisory, 3,000 releases on the 30 shared packages, deployments on different versions, no closing release; every request under 1 s | V | verified |
| R100 | §2 | Full-volume run against a container limited to 2 vCPU / 3 GiB, then a kill and a timed restart to first healthy response (< 60 s) | V | verified |
| R101 | §9 | A team's last page has has_more false when another team's exposures sort after it | V | verified |
| R102 | §9 | With 501 open exposures, limit=500 returns 500 and has_more true | V | verified |
| R103 | §9 | `?deployment_id=` (empty) is 404, not "no filter" | V | verified |
| R104 | §4 | Permission comes before query validation: feed on /exposures?limit=0 and scanner on /exposures?deployment_id=ghost are 403 | V | verified |
| R105 | §3 | A plan on a day above 2^53, and a huge day carried through export/import and a restart, stay exact | V | verified |
| R106 | §5 | A rotated-to token with spaces, + / = or non-ASCII characters works when answered 200 | V | verified |
| R107 | §3 | Reset refuses a bad team_id (space, 65 characters, trailing newline) on an unreferenced team | V | verified |
| R108 | §2 | An ordinary `docker restart` (SIGTERM) also keeps every answered response true | A | verified |
| R109 | §13 | A forgery that edits only a remembered response (status, body, caller or key) with the digest recomputed is 422 | V | verified |
| R110 | §13 | After a refused import, tokens, token history, keys and plans are unchanged, as well as summary, exposures and deployments | V | verified |
| R111 | §2 | RUN.md's command, executed as written in a clean environment, builds and starts the service | A | verified |
| R112 | §2 | A GET or write sent while a full-size import or reset is running still answers within its own 1 s limit | V | verified |
| R113 | §2 | 50 scans in flight, each opening or closing about 600 exposures, all answer within 1 s | V | verified |
| R114 | §2 | Memory stays under 3 GiB with 50 exports in flight and writes between them (several live export documents) | V | verified |
| R115 | §2 | A kill during recovery (the restart after a kill) still leaves every answered response true | V | verified |
| R116 | §12 | Idempotency-Key length 1–200 counts characters, not bytes: 200 non-ASCII characters accepted, 201 refused | V | verified |
| R117 | §1/§13 | Two imports, or an import and a reset, in flight at the same time: the final state is exactly one of the documents (never a mix), every answered 204 is consistent with that order, and nothing else is lost | V | verified |
