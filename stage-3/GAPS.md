# Stage 3 — findings after the frozen ledger

One line per finding, with who found it. None of these adds a ledger line.

- builder (9f2092b): under `EXPOSURE_PLANNER=starting` only, the starting policy's fewest-upgrade search can take 15.6 s on one plan when every client release has its own distinct requirements (`tools/deepjoint.py 5 30 --distinct`). The default planner answers the same shape in 0.001 s. The starting policy is a measurement reference (D44–D46), not the served default.
- reviewer (e3859d4, advice): the default planner's fill stops when every slot is used, so joint sets that would cost no further slot (shared targets) are not added. Loss quality only (D47), not a rule breach.
