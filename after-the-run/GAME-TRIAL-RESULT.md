# Game trial result: Tidewatch (22 Dec 2026)

Question: does the factory that built the exposure services also build an original
browser game? **Yes.** Both stages were final in 45 minutes from the dispatch, with one
human message, and the game plays in a real browser. The operator checked it independently
and found no rule broken.

Task: `~/alight-run/game-trial/SPEC.md` (30 rules, two stages). Result repo:
`~/alight-run/game-trial/result` (local only, not pushed). Room: "Tidewatch game trial",
`63529bcb-b2f8-4117-af5c-96539e82538b`. The judged room, `band-work/result` and
`alight-exposure` were not touched.

## Team and models

| Seat | Model | Role in the trial |
|---|---|---|
| lead | claude-opus-5-6 | ledger, order of work, final commits |
| builder | claude-opus-5-6 | all game code |
| reviewer | claude-opus-5-6 (moved from Fable 5.2: Daniel, "Move to 5.6", no Fable) | review, and the rule checks since there was no verifier |
| auditor2 | Codex gpt-6.3-astra | second reading, rejections, sign-off of each stage |

No verifier seat (broken, `provider_state_mismatch`). No Fable used. No usage limit was hit,
so no seat was switched to Codex. The operator (this chat) ran on Opus 5.5.

## Time

| Step | Paris time | Took |
|---|---|---|
| Dispatch | 11:59:26 | |
| Stage 1 ledger opened / frozen | 12:04 / 12:10 | |
| **game stage-1 final** `d8e500a` | 12:20:48 | 21 min (budget 60) |
| Stage 2 ledger opened / frozen | 12:22 / 12:26 | |
| **game stage-2 final** `31699f2` | 12:44 | 24 min (budget 60) |
| Lead's report to the owner | 12:44:55 | |

Compared with the exposure track's 75 minute stages (several overran), this was much quicker.
The task is smaller and needs no containers or supplied harness, and the seats ran on Opus 5.6.

## Commits

25 commits: 9 in stage 1, 16 in stage 2. By sandbox: builder 11, lead 10, reviewer 3.
There were no operator commits: auditor2 staged nothing that needed committing from the host.

## Tokens (from the seats' session logs, approximate)

- Opus 5.6, three seats together: 188 replies, 0.30 M output, 32.7 M cache read,
  0.82 M cache write, under 1 k fresh input.
- Codex auditor2: about 11.6 M total tokens by its own counter, mostly cached input.
- Band's `usage` command was not used. Per-seat split not reliable: the log folders do not
  name their seat.

## Rejections and fixes (all closed in one round)

- Reviewer, stage 1: a double click on a cell used two turns (place, then remove). Fixed in stage 2 (`3b81add`).
- auditor2, stage 1: RUN.md wording ("cannot stand on a wave"), and the seed limit given wrongly as 15 digits. Fixed (`d682462`, `3b81add`).
- L57 (help covers every rule) was rejected twice in stage 2. The reviewer found strength 0 buoys missing (`1e18e6b`). auditor2 found missing that the wave that sinks a ship is removed too (`4344d73`).

## What the seats could not check

- They had no browser. The sandbox has no Node either: the builder ran `node:20-alpine` through Docker.
- They checked the page with a stand-in for the document (`tools/page-check.js`, 23 checks). Layout at both sizes, `file://`, real focus and the help fitting one screen stayed open (4 of 62 ledger lines; `GAPS.md`).
- How hard the game is for a person: their search player won 12 of 12 seeds, but it sees future waves.

## Operator's own verification (22 Dec, 12:45 to 12:55)

- `node --test` in `game/`: 102 of 102 pass (Node 24 on the Mac). Their tools: page-check 23 ok,
  replay-check ok, play-seeds 400 of 400 games finish (all lost), make-evidence writes both
  transcripts back unchanged.
- `opcheck.js` (written from the spec, in `notes/game-trial-shots/`):
  - Both evidence transcripts replayed move by move, with the exported state matching at every turn. Won: seed 11, 5 hearts, 765 points. Lost: seed 1, turn 13.
  - Rule 28 replayed with my own players: first legal move and seeded random, seeds 1 to 200. No error; every move is also replayed through export and import.
  - Fog checked in 68 foggy states (282 hidden waves).
  - 15,001 checks, 0 failed.
- `rulecheck.js`: 23 targeted cases from rules 7 to 27 (deflection, wear, harbour, storm surge, swell two rows, rogue, merge, beam, ship delivered and sunk, fog view, win bonus). All ok.
- Browser:
  - **`file://`:** headless Chrome on the Mac opened `game/index.html` from the file system, the scripts ran (turn 1 of 30, seed 11) and drew at 1280 by 800.
  - **Built-in browser:** the same four files served on 127.0.0.1.
  - **375 by 812:** no horizontal scroll (scrollWidth 375). The How to play dialog fits one screen (712 of 712 px).
  - **1280 by 800:** no horizontal scroll (scrollWidth 1280).
  - **Mouse game (375 by 812):** buoys, beam and Pass all work. Lost on turn 11. Later moves are refused with "This game has ended".
  - **Keyboard game (1280 by 800):** N, the seed and Enter, then arrows, Enter, B and P only. Won, 5 hearts, 765, the same as the transcript.
  - **Daily:** gives 20261222 (the UTC date).
  - **Fog in the page:** in fog no wave kind appears in the top three rows' HTML, aria labels or the log. The full state lives only inside the page's closure (nothing on `window`), and `viewGame` drops the generator state.
- Screenshots are in `notes/game-trial-shots/`.

## Verdict per rule

| Rule | Verdict | Note |
|---|---|---|
| 1 board 7x7, coast row 7 | met | |
| 2 same seed and moves, same game | met | replays and import replays identical |
| 3 order player, sea, counter | met | order written in RUN.md |
| 4 one tool per turn | met | |
| 5 at most 6 buoys, 7th refused, no turn used | met | |
| 6 placement refusals use no turn | met | |
| 7 deflect left, then right, else destroyed; off board destroyed | met | a wave off the board scores 2 plus 10 (team's reading) |
| 8 strength 3, removed at end of sea step | met | |
| 9 1, 2, 3 new waves, no repeated column | met | |
| 10 merge | met | |
| 11 coast 1, harbour 2 | met | |
| 12 score 10, 2, 50 per heart | met | |
| 13 lost at 0 at once; won after 30; no move after the end | met | hearts are checked after the whole wave step, not between waves; the outcome is the same |
| 14 export and import continue exactly | met | |
| 15 rules in one module, no page, Node and browser | met | |
| 16 page draws everything, won or lost shown, New game with seed | met | |
| 17 mouse and keyboard alone | met | both games played to the end |
| 18 file://, 1280x800 and 375x812, no horizontal scroll | met | 375 checked over 127.0.0.1 (headless Chrome cannot go below about 500 px wide) |
| 19 node --test passes | met | 102/102 |
| 20 RUN.md | met | |
| 21 ripple, swell, rogue | met | |
| 22 kinds by turn, merge to strongest | met | |
| 23 supply ships | met | |
| 24 beam, 8 turn rest | met | |
| 25 fog, page state without hidden kinds | met | small leak: the score gain (10 or 15) can give a hidden kind away; the team noted it in GAPS |
| 26 storm surge | met | |
| 27 scoring additions, floor at 0 | met | |
| 28 legal moves, 200 seeds, two players | met | |
| 29 log of 6, one screen How to play | met | |
| 30 daily UTC seed | met | |

Small cosmetic points, not rule breaks: after a win the page still shows "Beam ready on
turn 34"; the last turn's message counts the heart bonus as "262 points gained".

## Human inputs

- 1 message in the room: the dispatch (sent by the start script, 11:59).
- Setup, not messages: the operator and the parent chat added the seats and Daniel to the room. The script's own adds got 404, so they were done again with `band chat add --session df5-lead`. Before that, the model change to 5.6, and the start script was run from the parent chat, because Band refused it from this chat at first.
- No wake message, no permission decision, no seat switch.

## Is it any fun?

Partly. It reads well and it is tense: the fog, the swell that jumps two rows and the
rogue that eats a buoy make each turn a real choice, and the beam is a good panic button.
But it is hard and a little punishing. Naive play loses on turns 11 to 15 (my mouse game
lost on turn 11), and 400 of 400 scripted games lost. A win needs looking a turn or two
ahead. A person will probably lose the first few games, then learn to wall the harbour.
Worth a playtest by a person before anyone calls it fun; two cheap tuning knobs are 6 or 7
starting hearts, or harbour hits costing 1.

## What carried over and what did not

- Carried over: the ledger, the frozen second reading, one fix round per rejection, the
  auditor's sign-off and the "stage-N final" commits all worked unchanged for a game.
  The Codex auditor rejected twice with exact evidence and signed off in its own words.
- Did not carry over: nobody in the factory can see the page. Layout, look and feel need
  a browser outside the sandboxes, which here was the operator. A headless browser image
  (for example a Playwright container through Docker, which the builder already uses for Node)
  would close that gap.
- Setup friction, as before: `provider_state_mismatch` on restarts (harmless: the new room
  got fresh sandboxes), Band refusing commands from this chat for a while, and the
  room-add 404 in the start script (fixed in `setup/run-game-trial.sh`).

All four seats were stopped at 12:56 (agents and records kept).
