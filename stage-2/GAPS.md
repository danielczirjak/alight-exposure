# Stage 2 — open evidence and optional coverage

Scope frozen December 17, 2026. The review baseline is tree `461aa1a4`, with the same product as `a9399132`. This file separates optional follow-up experiments from the service guarantees. It does not waive the §2 deadlines or §13 state-safety requirements.

## Open frozen requirements

Moved verbatim from the [ledger](LEDGER.md) for checked tree `7a5245ba`. B = builder2; V = verifier2. The supplied isolated check passed, but does not establish either full-volume bound.

| # | Section | Requirement | Owner | State |
|---|---|---|---|---|
| T38 | §2 | Every request within 1 s at the full volume with stage-2 shapes (64-character versions, four ecosystems, many freezes and yanks), 50 in flight; including plans that share slots (30 slots carrying up to 9,000 upgrades, recurring on all 180 days) against export 1 s, import 10 s, restart 60 s and 3 GiB | B | open |
| T69 | §2/§13 | Overlapping valid full-volume POST /_test/import requests within the 50-in-flight limit each return 204 within 10 s under 2 vCPU and 3 GiB. Restore a complete snapshot including prior replies; record observed overlap and memory without extrapolating. | V | open |

- T38 — verifier2 identified the resource risk. `verifier2-13dd1e24-report/verdict.md` records 45,240 samples per policy with no overruns. Builder2 measured a peak of 1,781,596,160 bytes for 50 identical uploads (`builder2-t69-a086863d/focused.log`), not 50 distinct restores. Full-width memory and latency remain unverified.
- T69 — reviewer2 identified the shared-history limitation. In `builder2-t69-a086863d/queue16.log` and `daily8.log`, all uploads completed sending before the first reply. All returned 204 with one complete winning state. The respective maxima were 9.728 s and 6.191 s. Only late scans differed within each wave. The 10 s queue-inclusive deadline for 50 unrelated histories remains open. Verifier2 did not run the additional independent probe on `a9399132`.

## Optional follow-ups

| Related line / finder | Follow-up not included in the final check | Evidence and limits |
|---|---|---|
| T38, T69 / reviewer2 | Repeat the import matrix at every width up to 50 using unrelated 180-day histories, including changing installations before every plan. | On `a086863d`, 50 identical snapshots took at most 1.9903 s; 16 with late differences took 9.728 s and eight with daily rescans took 6.191 s. The last two groups share plan histories. The 16-way margin was only 0.272 s. No inference to 50 distinct histories. |
| T38, T69 / builder2 | Combine the maximum identifier length with a 50-way upload wave and measure temporary storage pressure. | Two identical 127,959,830-byte snapshots passed in 1.408 s. A pair does not establish a bound for 50. Do not deliberately exhaust memory or disk. |
| T38, T66 / verifier2 | Force 50 newly successful plans on separate connections regardless of arrival order. | The specification limits in-flight requests, not fresh successes. Separate connections reached 50 outstanding and produced legal stale-time replies. Ordered pipelines completed 50 fresh successes. |

Evidence relative to `band-work/checks/`: `builder2-t69-a086863d/RESULTS.md`, `verifier2-13dd1e24-report/verdict.md`. The subsequent `a9399132` change concerns invalid-document handling only. No timing run on an earlier tree is a measurement of a later commit.
