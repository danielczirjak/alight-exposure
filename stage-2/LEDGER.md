# Stage 2 requirements ledger

Source: `starfield-buildathon-2026/challenges/exposure/spec/stage-2.md` (sections cited by name; §n means stage-1.md).
Owner: B = builder, V = verifier (checks), R = reviewer, A = auditor, L = lead.
States: open, built, verified, rejected. A line is verified only with check evidence from V or R.
stage-2/ starts as a copy of the final stage-1/ (46d5a61), without stage-1/LEDGER.md. stage-1/ is frozen.
Gap question (auditor, on 763afac): 17 unexercised requirements opened as T43–T59.
327a380 (WI-3+WI-4+crane fix), reviewer: T9/T18 cleared (0 crane differences on 404,550 pairs); dashboard T27–T33, T35, T42 accepted in Chromium (plus verifier dashboard_checks 31/31); harness stage 1 8/8, stage 2 12/12. Rejected: T34 (Refresh before any Open shows the fleet), T25/T26 (a version-2 document with an added era-1 row carrying ecosystem, a heron release, a yank or a freeze imports: era-1 rows are not held to stage-1 requests).
WI-3 at 22e360e (verifier, checks c2e2be8): accepted T1–T8, T10–T17, T19–T26, T36, T38–T41 and the format-3 replay condition (T38: 9,000-upgrade plans max 0.182 s, 50 in flight 0.350 s, import 2.43 s, peak 987 MiB). Rejected T9/T18: crane `~` after an all-zero part compares backwards (2:0~rc1 treated newer than 2:0; 1-0~ newer than 1). Reviewer pending.
Revision 2 (auditor second reading): T1, T6, T21, T22, T24, T25, T28, T29, T31, T32, T38, T39 restated; T40, T41 added. J2 corrected (plain upgrades never share); J3 corrected (ops token is never rotated; stale ops token means one from before a reset or import). T42 added from the reviewer's checklist; T25 clarified by reviewer: a remembered stage-1 answer replays without gaining ecosystem.

Work items: WI-3 = copy forward, then ecosystems, versions, slots, yanks, freezes, stage-1 import and the stage-2 starting policy (B).
WI-4 = dashboard (B). WI-5 = planner beating the stage-2 starting policy with shared slots (B).

| # | Section | Requirement | Owner | State |
|---|---|---|---|---|
| T1 | intro | Every stage-1 requirement (stage-1 ledger R1–R117) still holds, with "package" meaning a package in its ecosystem and records carrying ecosystem. The supplied stage-1 suite passes unchanged against stage-2/; our stage-1 checks are carried into verification/stage-2 with the ecosystem field added | B | verified |
| T2 | Ecosystems | Every package belongs to one ecosystem: plain, wren, heron or crane. A package is ecosystem + name: `wren libz` and `crane libz` are two packages with their own releases and advisories; a deployment may run both | B | verified |
| T3 | Ecosystems | A release, an advisory and each scan entry may carry `ecosystem`; without it the package is plain; any other value (other string, null, wrong type) is 422 | B | verified |
| T4 | Ecosystems | Every record that names a package carries its ecosystem beside it, plain included: release, advisory, deployment packages, exposure, plan upgrade, yank | B | verified |
| T5 | Ecosystems | A deployment's packages are ordered by ecosystem name, then package name, as strings | B | verified |
| T6 | Ecosystems | GET /exposures takes optional `ecosystem` (only that ecosystem's exposures); any other value, the empty string included, is 422, checked with limit/after before a 404 for deployment_id | B | verified |
| T7 | Ecosystems | A scan listing the same ecosystem+package twice is 422; the same name in two ecosystems is allowed | B | verified |
| T8 | Versions | Where a version is expected (release, range bound, scan entry, yank), text that is not a version of the package's ecosystem, or is longer than 64 characters, is 422. A range's bounds are in its advisory's ecosystem | B | verified |
| T9 | Versions | Two versions are the same version when neither is older; every rule uses this order. Re-releasing a same version written differently is 409 already_released; a scan of a same version written differently is not unknown_release; a range whose introduced is not older than fixed (by order) is 422 | B | verified |
| T10 | Versions | Records keep version text as written by the request that gave it: release as released, ranges as published, deployment packages and exposure version as the latest scan wrote them, upgrades as the plan wrote them | B | verified |
| T11 | Versions | A number is a non-negative decimal integer of at most 9 digits with no leading zero (0 allowed) wherever the text says "number" | B | verified |
| T12 | plain | plain versions as stage-1 §3 | B | verified |
| T13 | wren | Syntax MAJOR.MINOR.PATCH[-pre][+build]; pre and build are dot-separated identifiers of [0-9A-Za-z-]+; a numeric pre-release identifier must be a number (no leading zero, at most 9 digits) | B | verified |
| T14 | wren | Order: core numerically; no pre-release newer than with; pre-release identifiers left to right (numeric as numbers, alphanumeric as strings, numeric newer than alphanumeric, shorter prefix older); build metadata ignored (1.0.0+a is the same version as 1.0.0+b) | B | verified |
| T15 | heron | Syntax [epoch!]release[suffix]: epoch a number; release 1–5 numbers separated by dots; at most one suffix: aN, bN, rcN, .postN or .devN (N a number); nothing else | B | verified |
| T16 | heron | Order: epoch; release component-wise, shorter padded with zeros (2.0 same as 2.0.0); suffix .dev < a < b < rc < none < .post; same kind by number | B | verified |
| T17 | crane | Syntax [epoch:]upstream[-revision]: epoch a number; upstream starts with a digit; upstream and revision use [0-9A-Za-z.+~]; digit runs at most 9 digits, leading zeros allowed; no revision means revision 0 | B | verified |
| T18 | crane | Order: epoch, upstream, revision; each part split into alternating non-digit/digit runs; digit runs as numbers (empty = 0); non-digit runs character by character with ~ < end of run < letters < . < +, letters as strings | B | verified |
| T19 | Plans | Upgrades of one wren/heron/crane package to the same version share one slot across deployments; each plain upgrade takes its own slot; at most `slots` slots, at most one upgrade per deployment and package | B | verified |
| T20 | Plans | Fewer than `slots` slots used only when no further upgrade allowed by rule 3 would close an open exposure | B | verified |
| T21 | Yanks | POST /yanks (feed) {ecosystem?, package, version, day} → 200 {"yank":{ecosystem, package, version as released, day}}; unreleased version 409 unknown_release; already yanked 409 already_yanked, also when the yank names the same version in another text (2.0.0 after 2.0); Idempotency-Key as §12; validation, check order and stale_time as stage 1 | B | verified |
| T22 | Yanks | From the yank on, no plan upgrades to the yanked release; a scan may still report a yanked release; a yanked release is still released, so re-releasing it (in any text) is 409 already_released | B | verified |
| T23 | Freezes | POST /freezes (team for own deployments, ops) {deployment_id, from, until, day} → 201 {"freeze":{...}}; from >= day and until >= from else 422; unknown or another team's deployment 404 (a body id: decided at the state step and remembered); Idempotency-Key as §12 | B | verified |
| T24 | Freezes | A deployment is frozen every day from `from` to `until` of each freeze; a plan on a frozen day has no upgrade of it, whatever its windows. Bounds are compared, never enumerated: a freeze until 2^70 answers in 1 s and plans stay fast | B | verified |
| T25 | Upgrades | POST /_test/import accepts a document exported by the stage-1 service (stage-1/ at 46d5a61): every package plain, the quarter continues where the export left it, and every response completed before the export is repeated exactly as it was (stage-1 shape). This still holds after stage-2 writes on top, a kill and restart, a re-export, and an import of that re-export into a fresh container: a key from each era replays its own era's answer | B | rejected |
| T26 | Upgrades | Stage-2 export/import round-trips everything stage 2 adds (ecosystems, version texts, yanks, freezes) and still refuses documents the service did not produce, including single-field edits with a recomputed seal | B | rejected |
| T27 | Dashboard | GET /dashboard serves a page with no token, from the service itself, loading nothing from any other host | B | verified |
| T28 | Dashboard | dashboard-token text input; dashboard-open reads the fleet with that token and shows it; dashboard-refresh reads it again keeping token and ecosystem filter. A non-ASCII ops token (e.g. tökén-🔑) works: the page sends its UTF-8 bytes | B | verified |
| T29 | Dashboard | dashboard-error is visible with a message when the token is not the ops token (team, feed, scanner, unknown, or an ops token from before a reset or import), with no part of the fleet shown; the page gates on GET /summary because a team token gets 200 from GET /exposures. A network failure or 5xx shows its own error element, not dashboard-error. Absent or hidden otherwise | B | verified |
| T30 | Dashboard | summary-day, summary-open-exposures, summary-overdue, summary-exploited-open, summary-risk show the five GET /summary fields as plain decimal integers, exact for any size (days beyond 2^53) | B | verified |
| T31 | Dashboard | exposures-ecosystem is a select with five options, values "", plain, wren, heron, crane; choosing one shows the matching exposures; for "" the page omits the ecosystem parameter | B | verified |
| T32 | Dashboard | exposures container: its only children are the rows of the first 50 exposures of GET /exposures in the chosen ecosystem, in that order; headers, loading and empty-state elements live outside it | B | verified |
| T33 | Dashboard | Row exposure-{deployment_id}/{advisory_id} with -package ("heron libz"), -version (the exposure's version text), -due (fix_by as plain decimal integer), -state (exploited, else overdue, else open) | B | verified |
| T34 | Dashboard | Before dashboard-open succeeds, no summary-* or exposure-* element is visible | B | rejected |
| T35 | Dashboard | App quality (rubric): coherent, presentation-ready, responsive layout, clear loading, empty and error states, maintainable code | B | verified |
| T36 | Starting policy | Stage-2 starting policy implemented exactly: §14 with ecosystems, ecosystem order, slots counted as in Plans, no frozen deployment, no yanked release; target = oldest version that closes the exposure and keeps the plan within `slots` slots; an exposure no such version closes is passed over and the walk continues to the end; the upgrade names the release as released. Selectable only by EXPOSURE_PLANNER=starting | B | verified |
| T37 | Starting policy | The default planner beats the stage-2 starting policy on world_2 sample quarters, with rules 3/4 (slots, freezes, yanks) holding on every plan | B | open |
| T38 | §2 | Every request within 1 s at the full volume with stage-2 shapes (64-character versions, four ecosystems, many freezes and yanks), 50 in flight; including plans that share slots (30 slots carrying up to 9,000 upgrades, recurring on all 180 days) against export 1 s, import 10 s, restart 60 s and 3 GiB | B | verified |
| T39 | §12 | POST /yanks and POST /freezes join the remembered set: replay, key reuse, before stale_time, across restarts and imports. Keys are per caller: the same key string from t1, t2 and ops is three keys; t1 replays after its token is rotated | B | verified |
| T40 | §4/§13 | Reset and import replace yanks and freezes too: after a reset there are none, and importing a stage-1 document removes the importer's | B | verified |
| T41 | §12 | The repeated-key body comparison uses the body as sent: no ecosystem versus "ecosystem":"plain", and 2.0 versus 2.0.0, are different bodies (409 idempotency_key_reuse, never a replay); no defaulting or normalising before the body comparison | B | verified |
| T42 | Dashboard | After open or refresh, summary, rows and error state change together once every read has finished (one render), and a late answer for an older token or filter never renders over a newer one; the token input is not trimmed | B | verified |
| T43 | Dashboard | Choosing a filter before any successful Open (fresh page, or after a refused Open) shows no summary-* or exposure-* element | V | open |
| T44 | Dashboard | A filter change after the ops token stopped being the ops token (reset to a new token, then choose heron) shows dashboard-error with no fleet | V | open |
| T45 | Dashboard | The filter is the API's: with 60 plain rows sorting before 3 heron rows, choosing heron shows the 3 | V | open |
| T46 | §1 | Plans raced against yanks and freezes: a plan sent after a yank's 200 or a freeze's 201 arrived honours it; a racing plan matches the state before or after | V | open |
| T47 | Versions | 50 concurrent releases of one heron version in different texts and keys give one 201; the same with yanks gives one 200; 50 freezes on one key give one freeze | V | open |
| T48 | §2 | SIGKILL with yanks, freezes and plans in flight, plus an export during them: each effect is present if and only if its remembered response is | V | open |
| T49 | Starting policy | Deterministic check of "oldest that closes and keeps the plan within slots": wren 0.9.0/1.0.0/2.0.0/3.0.0, A1 (95) [1.0.0,1.0.1)+[2.0.0,3.0.0) on d1@1.0.0, A2 (50) [0.9.0,1.0.0) on d2@0.9.0: slots 1 sends both to 3.0.0; slots 2 sends d2 to 1.0.0 | V | open |
| T50 | §2 | Full-volume timings on the sign-off revision with the final planner, both clean and no-clean shapes (scale.py --no-clean committed), including the first plan after a yank | V | open |
| T51 | Ecosystems | ?ecosystem=plain with 180,000 open exposures and none plain answers within 1 s | V | open |
| T52 | Upgrades | A stage-1 feed key sent to /yanks and a stage-1 ops key sent to /freezes are 409 idempotency_key_reuse | V | open |
| T53 | Upgrades | A stage-1 export holding a day of 2^70, a rotated token tökén and a non-ASCII key imports and replays exactly | V | open |
| T54 | Upgrades | Work on imported stage-1 state: a rescan keeps opened_day and fix_by, a fixing scan closes, a new advisory opens on an imported deployment (committed check) | V | open |
| T55 | Freezes | A freeze from 2^53+1 to 2^53+1 survives export and import; plans on 2^53, +1, +2 honour it | V | open |
| T56 | Yanks | Release 2.0, yank it as 2.0.0, then plan: the plan takes the next closing release | V | open |
| T57 | Dashboard | After dashboard-error from a bad token, Open with the ops token against a 503 hides dashboard-error and shows dashboard-failure | V | open |
| T58 | Dashboard | Rows keep API order with deployments B1, a1, 10, 2 (no locale or numeric re-sort) | V | open |
| T59 | intro | The stage-2 image passes the stage-1 suite with no outbound network, and keeps every answered response across an ordinary docker restart (restart and RUN.md by auditor at sign-off) | V | open |
