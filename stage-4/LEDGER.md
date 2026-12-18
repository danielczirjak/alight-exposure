# Stage 4 requirements ledger

Opened 13:50 UTC, December 18, 2026; budget ends 15:05 UTC. Source: `challenges/exposure/spec/stage-4.md` (named sections); §n = stage-1.md; "Reading the past" = stage-3.md.
Owners: B = builder, R = reviewer (also writes the black-box checks; the verifier seat is unavailable), A = auditor, L = lead. States: open, built, verified, rejected.
Frozen once the auditor's second reading is folded in; later findings go to GAPS.md.
stage-4/ starts as a copy of the final stage-3/ (128782b) without its LEDGER.md and GAPS.md. stage-1/ to stage-3/ are frozen.

| # | Section | Requirement | Owner | State |
|---|---|---|---|---|
| E1 | intro | Every requirement of stages 1–3 still holds; the supplied stage-1, -2 and -3 suites pass against stage-4/ | B | open |
| E2 | Amendments | POST /advisories/{id}/amendments (feed): `day` plus at least one of `ranges`, `severity`, each validated as §7 (and stage-2/3 range rules); 200 {"advisory":{...}}; Idempotency-Key as §12; unknown advisory 404 | B | open |
| E3 | Amendments | POST /advisories/{id}/withdrawal (feed): `day` only; 200 {"advisory":{...}}; Idempotency-Key; unknown advisory 404 | B | open |
| E4 | Amendments | Amending, withdrawing or flagging exploited a withdrawn advisory is 409 withdrawn | B | open |
| E5 | Amendments | The advisory record shows current `ranges` and `severity` and always carries `amended_day` (last amendment day or null) and `withdrawn_day` (or null); remembered replies from earlier eras replay unchanged | B | open |
| E6 | Exploits found late | A flag may carry `since`: integer 0 to the flag's `day`, else 422; `since` before `published_day` is 409 before_publication; exploited_day = since, or the flag's day without it | B | open |
| E7 | Exposures over time | Moments are ordered by `day`, then by acceptance order for the same day | B | open |
| E8 | Exposures over time | A deployment runs, at a moment, what its last scan up to that moment reported; an advisory has the ranges and severity of its last amendment up to that moment (or as published), covers nothing before publication or after withdrawal | B | open |
| E9 | Exposures over time | An exposure runs from the moment rule 2 starts to hold until it stops; opened_day is the day of its first moment; amendments and withdrawals open and close exposures at their moment | B | open |
| E10 | Exposures over time | fix_by = opened_day + §9 days for the advisory's severity on the day read: the highest accepted day for current reads, as_of for past reads | B | open |
| E11 | Exposures over time | An open exposure holds now; past reads show each day as known now, including what later-received late scans say about it | B | open |
| E12 | Late scans | A scan's day may be up to 14 below the highest accepted day; lower is 409 stale_time; every other request keeps §3's rule | B | open |
| E13 | Late scans | A late scan changes what the deployment runs only until that deployment's next later scan; last_scan_day is the highest scan day of the deployment | B | open |
| E14 | Reading what was known | GET /exposures and /summary accept `known` with `as_of`: a day from as_of to the highest accepted day; anything else, or `known` without `as_of`, is 422, checked after as_of | B | open |
| E15 | Reading what was known | With `known`, day as_of is shown as known at the end of day `known`: as if only the requests accepted before the first accepted request with a day greater than `known` had been made | B | open |
| E16 | Accepted risk | POST /acceptances (team for own deployments, ops) {deployment_id, advisory_id, until, day} → 201 {"acceptance":{deployment_id, advisory_id, from (= day), until}}; until >= day else 422; unknown or foreign deployment 404; no open exposure of the deployment to the advisory (unknown advisory included) 409 not_exposed; idempotent as §12 | B | open |
| E17 | Accepted risk | An exposure is accepted on a day when an acceptance of its deployment and advisory has from <= day <= until; every exposure record carries accepted_until (highest until among acceptances covering the day read, or null) | B | open |
| E18 | Accepted risk | On a day it is accepted an exposure is not overdue and its weight is 0 (summary risk, past and known reads included) | B | open |
| E19 | Accepted risk | Rule 4 does not count an exposure accepted on the plan's day | B | open |
| E20 | Upgrades that fail | A team may not carry out a planned upgrade; the deployment then runs what it ran before; the service relies only on scans, and later plans may plan it again | B | open |
| E21 | Upgrades | POST /_test/import accepts a stage-3 export: no amendments, withdrawals or acceptances; the quarter continues; completed responses repeat exactly; after it, a scan dated before the document's highest day is 409 stale_time and `known` below that day is 422 (with the stage-3 as_of floor kept) | B | open |
| E22 | §13 | A stage-4 export/import round-trips amendments, withdrawals, late flags, late scans, acceptances, history and known-views exactly, across restart; forged or inconsistent documents are 422 and replace nothing; stage-1, -2 and -3 documents still import | B | open |
| E23 | §12 | Amendments, withdrawals and acceptances are remembered like the other POSTs: replay, key reuse, before stale_time, across restart and import; check order as §4 | B | open |
| E24 | Starting policy | The stage-4 starting policy is stage 3's with every open exposure accepted on the plan's day left off the list, selectable only by EXPOSURE_PLANNER=starting | B | open |
| E25 | Starting policy | The default planner loses less than the stage-4 starting policy on world_4 sample quarters and keeps rules 3 and 4 on every plan | R | open |
| E26 | §2 | Every request within 1 s at full volume with stage-4 shapes (late scans, amendments, known reads, acceptances), 50 in flight; reset and import within 10 s | R | open |
| E27 | §2 | Dockerfile and RUN.md for stage 4; builds and starts without network; healthy within 60 s; state survives ordinary and abrupt restart | A | open |
