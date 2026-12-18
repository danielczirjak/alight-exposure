# Stage 3 — findings after the frozen ledger

One line per finding, with who found it. None of these adds a ledger line.

- builder (9f2092b): under `EXPOSURE_PLANNER=starting` only, the starting policy's fewest-upgrade search can take 15.6 s on one plan when every client release has its own distinct requirements (`tools/deepjoint.py 5 30 --distinct`). The default planner answers the same shape in 0.001 s. The starting policy is a measurement reference (D44–D46), not the served default.
- reviewer (e3859d4, advice): the default planner's fill stops when every slot is used, so joint sets that would cost no further slot (shared targets) are not added. Loss quality only (D47), not a rule breach.
- reviewer (9f2092b, D3): default planner, no closing set exists and every client release has distinct requires: the rule-4 existence search is exhaustive while holding the lock. libz + N clients x 30 releases + one client that never accepts the fix: N=3 0.151 s, N=4 6.56 s, N=5 ~200 s (`deepjoint4.py`). Inside the stated volume; the supplied simulator's own search is exhaustive on the same shape. CLOSED at 128782b (fail-first pruning): reviewer measured N=3–20 at 0.001 s, deepjoint3 27/27.
- lead (13:48 UTC): the verifier seat could not be started for this run (Band provider_state_mismatch, reported by the owner) and produced no checks for stage 3. Its lines were covered by the reviewer (D3, D25, D47 evidence from its probes and world_3 runs) and the auditor (final isolated harness, restart, RUN.md). No verifier-authored stage-3 check files exist.
