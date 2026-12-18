# Stage 4 — findings after the frozen ledger

One line per finding, with who found it.

- reviewer (0d16359, E21, open): a stage-2 document holding only stage-1 replies (a stage-1 export imported into stage 2 and exported again) sets the as_of floor at its highest day but not the scan floor: a scan dated one below its highest day answers 200 instead of 409 stale_time. transfer.py replay keys the scan floor on row era, the as_of floor on the document. Narrow case, no data loss. A second fix (82c2931) set the scan floor after replay and made a refused late scan apply on restart (state divergence, own export refused; reviewer e21restart.py); it was reverted, so this case stays open but consistent across restart and import. Probe: review/checks-s4/e21legacy.py.
- builder (1080f44): known exposure pages are not cached; only known summaries are. Measured within limits (50 known pages 0.16 s on the dense shape).
- lead: the verifier seat was unavailable for stage 4; the reviewer wrote the black-box checks (review/checks-s4/) and the auditor runs the final isolated harness.
