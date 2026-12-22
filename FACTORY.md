# Factory


## Seats

Note for the judged run: the five seats below ran stage 1 and the first part of
stage 2 on Claude Code. From 17 Dec, 01:26 they were replaced by `lead2`, `builder2`,
`verifier2`, `reviewer2` and `auditor2`: the same mandates on Codex with
gpt-6.3-astra, plus a Pace section (`mandates/*2.md`). See "Measured cost and time".

Five seats, cut from seven after practice run 1. The critic's duty (an independent second
reading of each specification before any code) moved to the auditor, which is otherwise
idle until a deliverable is finished. The prober's duty (hostile conditions and
measurement against the baseline) moved to the verifier, which already writes checks from
the specification while the build runs. See "What we tried that failed" for why.

| Seat | Harness | Model | Owns | Never does | Why this model |
|---|---|---|---|---|---|
| lead | Claude Code | claude-opus-5-5 | The specification, the requirements ledger, sequencing, the final report | Write product code | Runs from first to last message; Opus has the most headroom, and the lead is no longer on the model that stopped it in run 1 |
| builder | Claude Code | claude-opus-5-5 | Product source, build file, run instructions | Change checks to make them pass | The longest, heaviest seat; Opus is the strongest model for sustained coding |
| verifier | Claude Code | claude-sonnet-5-5 | Checks of stated behaviour and of hostile conditions (load, restarts, limits), written from the specification only, and measurement against the baseline | Read the implementation to decide what to expect; edit product code | Many long check runs; Sonnet is cheap and differs from the builder's model, so its checks fail where the builder's thinking does |
| reviewer | Claude Code | claude-fable-5-2 | Accept or reject each revision against the full requirements | Change any file | The only Fable seat, so one Fable limit stops one seat; works at the same time as the builder and verifier, each on its own model |
| auditor | Claude Code | claude-sonnet-5-5 | The second reading of each specification before code; sign-off on the whole deliverable from a fresh clone | Change product code or checks | Light load at the start and end of each deliverable; differs from the lead's model, which keeps the second reading independent |

No model carries more than two seats. While a work item is being built, the three busy
seats (builder, verifier, reviewer) sit on three different models, so one usage limit
stops at most one of them. When a seat posts a usage-limit error the lead treats it as
silent at once and reassigns: review to the auditor; verification, second reading and
sign-off to the reviewer. Building is never covered by a checking seat.

Model ids are as configured on 15 Dec 2026 and are confirmed against what each harness
reports once the seats are live.

## How work flows

1. The human dispatches the specifications once. The lead opens one at a time.
2. The lead turns the current specification into a numbered requirements ledger and
   commits it (first of the few ledger commits; see below).
3. The auditor reads the same specification on its own, then compares its list with the
   ledger. The lead changes the ledger or answers each point.
4. For each work item the lead hands the full requirement text to the builder and, at the
   same moment, to the verifier.
5. The builder builds and commits. The verifier writes checks from the text, not from the
   code: for stated behaviour and for hostile conditions, plus the baseline measurement.
6. The builder posts the committed revision. The verifier runs its checks. The reviewer
   reads the code against the ledger and gives a verdict.
7. Failures go back to the builder with the requirement quoted and a way to reproduce.
   The lead commits the ledger once per batch of status changes, not per message.
8. When every ledger line is verified, the lead asks the verifier and the auditor what the
   specification requires that no check has exercised. Answers become ledger lines.
9. The auditor takes a fresh clone, follows the run instructions literally and signs the
   deliverable off or lists blockers. The lead commits the final ledger.
10. The next specification is opened only then. The finished folder is copied forward.

Every seat has standing permission, written in its mandate, to run its own check files,
the supplied checks, the build and the supplied check tool in the working paths the
dispatch names, with the container tool the build uses.

## Design choices and why

- **A ledger instead of "the checks pass".** Supplied checks cover a small part of a
  specification. The ledger makes every sentence of it someone's job.
- **A verifier that never reads the code.** Checks written from the implementation repeat
  its mistakes. Checks written from the text find them.
- **Second opinions on a different model.** The plan (lead on Opus, auditor on Sonnet),
  the code (builder on Opus, verifier on Sonnet, reviewer on Fable) and the acceptance
  (reviewer on Fable, auditor on Sonnet) are each judged by a model other than the one
  that made them. A second model disagrees in places the same model would not. A second
  model family would be better still; our Codex allowance did not last.
- **A second reading before any code.** A requirement missed in the plan is missed by
  every seat after it, so the auditor reads each specification on its own first. The cost:
  the auditor is no longer a stranger to the specification at sign-off, which the fresh
  clone and literal run instructions make up for.
- **Spread over models, not stacked.** At most two seats per model, and never two of the
  seats that work at the same time. A usage limit then stops one seat, which the lead
  covers at once, instead of stopping the team.
- **A light ledger.** The ledger is committed when a specification opens, when its
  deliverable is final, and when a batch of lines changes state. In run 1 the lead spent
  many commits and tokens on bookkeeping after every message.
- **Standing permission for checks.** Each seat may run its own checks, the build and the
  supplied check tool without asking. In run 1 one seat asked permission 60+ times.
- **Full text in every handoff.** A seat sees only the message that mentions it, so a
  handoff that points elsewhere loses the task.
- **One build-and-check run at a time.** Parallel runs on one machine time out and
  produce false failures.
- **Baseline first, then improve.** Where requirements describe a measurable outcome and
  a baseline, the builder reproduces the baseline before trying to beat it.

## What we tried that failed

- **Practice run 1, 14 Dec 2026 (toy task, seven seats).** Stage 1 went as designed for
  19 minutes: ledger of 25 lines, critic round added 3, builder's first revision rejected
  by the reviewer (chunked request bodies not read), fixed and accepted, 309 verifier
  checks and the prober's load and restart runs all passing, supplied check "claimed
  stage: 1". Then the run froze. The lead asked the critic a closing question and waited.
  The critic never answered: the Codex account behind critic, prober and reviewer had hit
  its usage limit, and the error appeared only in that seat's own log line, not as a reply.
  The lead had no rule for a silent seat, so nothing moved for 20 minutes and the auditor
  was never called.
- **What we changed.** The lead no longer blocks on a question that is not needed for the
  next step, re-sends once, then reassigns the silent seat's duty and continues.
- **Practice run 1, part 2 (same evening).** Critic, prober and reviewer were moved to
  Claude Sonnet and the run went on: stage 1 and 2 accepted by the auditor, stage 3 built,
  reviewed, probed and verified. At 21:03 the Fable usage limit stopped the lead and the
  verifier together in stage 3; with the lead silent no seat could reassign anything and
  the run ended there. Two toy stages took about two hours with seven seats, the lead
  committed the ledger after nearly every message, and the prober asked permission for
  60+ commands. Band estimated about $94 of model use for 2.5 hours.
- **What we changed after part 2.** Five seats instead of seven; the lead and builder on
  Opus, the checking seats spread over Sonnet and Fable with no model on more than two
  seats; a usage-limit error counts as a silent seat at once; a lighter ledger; standing
  permission for each seat's own checks.
- **Practice run 1, part 3 (15 Dec).** With the new model mix the run finished: stage 3
  accepted, stage 4 built, rejected once by the reviewer, fixed and accepted by the
  auditor at 21:01. One more stall showed a hole in the silent-seat rule. The reviewer
  hit its usage limit at 15:53. The error was posted in the room but addressed to no
  one, and a seat only sees messages that mention it, so the lead never saw it. The lead
  ended its turn waiting for the review, every other seat finished what it could, and
  the room sat quiet for 3 h 42 min until a human woke the lead.
- **What we changed after part 3.** The lead no longer ends its turn while the
  deliverable waits on a seat. It waits in short steps, looks for evidence of work (a
  reply, a commit, changed files), re-sends after twenty minutes and reassigns after
  thirty. Ledger commits are cut further: none for an answer that changes no line.
  Seats now run in sandboxes without permission prompts, which removes the other stall
  of the run (a seat waiting overnight on a prompt nobody answered).
- **Still open.** Lead and builder share Opus, so an Opus limit would stop both and no
  other seat can take over building. Opus had headroom through all of practice run 1;
  this is checked again in the sandboxed practice run.

## Measured cost and time

Judged run (Exposure track, 16 to 17 Dec 2026), from the room log, the result
repository and `usage.json`:

| Stage | Outcome | Working time | Commits | Seats |
|---|---|---|---|---|
| 1 | final, 117 of 117 ledger lines, supplied check 8 of 8 | 1 h 52 min | 44 | Claude |
| 2 | final, 67 lines verified, 2 open in `stage-2/GAPS.md`, supplied check 8 of 8 inherited and 12 of 12 | about 3 h awake, spread over 21 h | 37 | Claude, then Codex |
| 3 | final, 47 of 47 lines, supplied check 6 of 6 plus all inherited | about 50 min | 20 | Claude, pace rules |
| 4 | final, 26 of 27 lines, 1 open in `stage-4/GAPS.md`, supplied check 6 of 6 plus all inherited | 36 min | 19 | Claude, pace rules |

Stages 3 and 4 are the second run, on 18 Dec, after the factory was changed: the five
Claude seats came back with a Pace section in every mandate (`mandates/`; the
mandates of the first run are kept in `mandates-first-run/`). The same team that
needed 1 h 52 min for stage 1 without a brake closed stage 4 in 36 minutes with one.

- The operator re-ran the supplied check in isolated mode on 18 Dec from an untouched
  copy of the harness: and again after the second run: stages 1, 2, 3 and 4 all pass
  (`highest contiguous stage: 4`). These are the shipped checks, a part of the full set.
- Output tokens by model, both runs: Opus 929,458 (lead, builder); Sonnet 588,967
  (verifier, auditor); Fable 565,859 (reviewer); gpt-6.3-astra 396,498 (five Codex seats).
- The room holds 10,040 events, 367 of them text messages.
- **The first run was not hands off after stage 1.** Stage 1 ran on one dispatch message
  and nothing else. After that the owner stopped the Claude seats to save usage
  (16 Dec, 22:10), replaced them with five Codex seats on gpt-6.3-astra under the same
  mandates (17 Dec, 01:26), and sent five more room messages: handover, resume with a
  new Pace section in the Codex mandates, an unblock, a wake after the laptop slept,
  and a commit protocol. He also answered three permission requests and set the Codex
  seats to run without asking.
- **Commits by the operator.** Codex seats under Band would not commit: Band points
  them to a managed commit tool that this workspace mode does not have. Commits
  `189835e` and `931d175` were made on the host from files the seats had staged, and
  say so in their messages. The 31 commits by author `agent` are the Claude verifier.
- **Second run inputs.** The owner started the second run with one dispatch, sent a
  wake message after the laptop slept (08:40 to 13:54), and one message saying the
  verifier seat could not be started and its duties should be reassigned. He also
  signed in to Docker again when the sandbox service had signed out. Nine human
  messages in the room in total.
- **The verifier seat did not run on 18 Dec.** Band refused to start it
  (`provider_state_mismatch`). The lead reassigned its work as the mandate allows: the
  reviewer wrote the black-box checks for stage 4 and the auditor ran the final
  isolated check for both stages. So stages 3 and 4 have one independent check fewer
  than stages 1 and 2, and both gaps files say so.
- **Stalls.** The laptop slept on battery four times (16 Dec 19:02 to 21:43, the
  night of 17 Dec, 17 Dec 16:39 to 17:40, 18 Dec 08:40 to 13:54). Seats wake only on a
  message, so each sleep stopped the run until a human wrote.

What the second run changed, and what we would still change: every mandate has the
Pace rules (ledger frozen after the second reading, 75 minutes per stage, one fix
round per rejection, later findings go to a gaps file), and one harness is kept for
the whole run, because a seat that cannot commit breaks the evidence chain. Still
open: run on a machine that does not sleep, and check that every seat answers before
the dispatch.

Practice run 1 (toy task, four stages, seven seats, measured from its room log and
`usage.json`):

| Stage | Active time | Commits | Of which lead (ledger) |
|---|---|---|---|
| 1 | 51 min | 20 | 11 |
| 2 | 72 min | 19 | 9 |
| 3 | about 90 min | 13 | 6 |
| 4 | about 90 min | 26 | 15 |
| all | about 5 h | 78 | 41 |

- Output tokens by model: Fable 589,932; Sonnet 419,769; Opus 271,158; a Codex model
  30,708 (first evening only).
- Band's estimate at list prices: $193.17, of which the lead $98.09. The lead is half
  the spend and half the commits, nearly all ledger bookkeeping.
- Stalls cost far more than work: about 17.5 hours on one usage limit, 3 h 42 min on
  another, and an overnight wait on a permission prompt. Each one is answered by a
  change listed above.

## How the factory catches and recovers from bad work

From the judged run, stage 1 (times in UTC, 16 Dec):

- **The bad work.** The builder posted revision `01d590a` as ready.
- **The rejection.** At 16:41 the verifier, on a clean checkout, reported that a token
  containing a lone surrogate answered 500 where the ledger asks for 422 (lines R31,
  R36, R43). At 16:44 the reviewer rejected the revision on four ledger lines; the
  verifier's new forged import check had found a second fault on R88.
- **The fix did not hold the first time.** The builder answered with `cffffcc`. The
  reviewer read the diff and found R31 unchanged; the verifier rejected it on R31 and
  R16. A third revision, `e2d365e`, was rejected by both on the same two lines.
- **Accepted.** `71540d2` was accepted by the verifier at 17:39 and by the reviewer at
  17:42, each from a clean clone. The auditor signed stage 1 off at 17:51 after its own
  isolated run of the supplied check.
- **Why it was caught.** The verifier and the reviewer never see each other's work or
  the builder's reasoning, only the ledger and the revision, and the lead cannot close
  a line the two of them have not both passed.

From practice run 1, stage 4:

- **The bad work.** The builder posted revision `4fdcbc8` with all its own checks and
  the supplied check passing ("claimed stage: 4"). To keep large numbers printable it had
  lifted the interpreter's limit on integer length.
- **The rejection.** The reviewer read the code against the ledger and rejected it on
  line 80, quoting the specification: "no request ever produces a 5xx or a hang". The
  reset route now parsed and stored integers of any length, which stage 3 had refused.
  It measured the cost: a 1,000,000-digit value took 0.61 s to parse, which
  extrapolates to about 25 s for a 10 MB body against a 10 s limit. It also found a
  second miss, on line 64: bodies made of characters that are not JSON whitespace were
  accepted.
- **The fix.** One minute later the builder committed `b357c24`, 8 lines added and 3
  removed in one file, with a script reproducing the fault before and after. The
  reviewer re-read it, ran 102 checks of its own inside the container and accepted it;
  the verifier's 1,382 checks then passed on the same revision.
- **Why it was caught.** Every supplied check passed on the faulty revision. It was
  caught because the reviewer works from the requirements line by line, not from the
  check results, and runs on a different model from the builder.

Practice run 2 (16 Dec, toy stages 1 and 2, five seats, each in its own sandbox, one
dispatch and no other human message):

| Stage | Practice 1 | Practice 2 | Commits in practice 2 (lead) |
|---|---|---|---|
| 1 | 51 min | 20 min | 7 (5) |
| 2 | 72 min | 20 min | 5 (4) |

- 940 room messages, no error message, no permission request, no stall. Both stages
  pass the isolated check from a fresh clone, rerun by us outside the sandboxes (8 of 8
  and 4 of 4).
- Band's estimate at list prices: $8.91 for both stages (lead $4.32), with the Fable
  seat shown as $0.00, so the true figure is somewhat higher.
- What made the difference: no permission prompts in a sandbox, checks and reviews
  prepared while the builder builds, one Docker slot handed from seat to seat, and a
  ledger committed per batch instead of per message.
- The reviewer still earned its seat: on stage 1 it rejected a build that passed every
  supplied check because chunked request bodies were refused, and the builder fixed it
  in two minutes.

## Setting it up

1. Install BAND Desktop and switch on the Claude Code integration (and Codex, if a seat
   runs it).
2. Install Docker Desktop and Docker Sandboxes (`sbx`), and keep Docker running.
3. `setup/make-run-folder.sh` makes the run folder: a fresh clone of the kickoff
   repository, an empty result repository, and a `.claude/settings.json` that stops
   Claude Code from loading the instruction file Docker ships in every sandbox.
4. `setup/create-sandboxed-seats.sh` creates one agent per file in `mandates/`, named
   after the file, with its model, the file as its instructions, its own Docker Sandbox
   that sees only the run folder, and Band's library skills switched off. A seat that
   runs on the host instead loads the owner's global instruction file and skills, which
   the rules count as part of its mandate.
   Inside a sandbox there is no permission prompt, so nobody has to answer one during a
   run (a human answering prompts would count as steering).
5. Create one room, add every seat, and send the dispatch to the lead.
6. `setup/check-seat-isolation.sh` (read only, any time after the first turns) shows per
   seat that it loaded no instruction file and no owner skill, and that its sandbox sees
   only the run folder.

## After the judged run: does the factory carry over? (22 Dec)

Nothing above was changed after the judged run. This section and the folder
`after-the-run/` were added on 22 Dec and are not part of the judged evidence.

To test whether the factory only works for the task it was tuned on, we gave the same
seats and the same mandates a different kind of job: an original browser game
("Tidewatch", 30 numbered rules, two stages, spec in `after-the-run/GAME-SPEC.md`).

| | Result |
|---|---|
| Time from dispatch to last final commit | 45 minutes (stage 1: 21, stage 2: 24; budget 60 each) |
| Human messages | 1, the dispatch |
| Seats | lead, builder, reviewer on claude-opus-5-6; auditor on Codex gpt-6.3-astra |
| Checks | 102 of 102 of the team's own tests pass on the operator's machine; the operator's own 23 rule cases and 200 seed playthroughs pass |
| Rejections | all closed in one fix round each; the Codex auditor rejected twice with evidence |

What carried over unchanged: the requirements ledger, the frozen second reading, one fix
round per rejection, and a sign-off by a seat on another vendor's model.

What did not: the seats have no browser, so they could not see the page they built. The
rules were right and the game looked like a form. The owner said so after playing it.

The workflow change that follows from that, built the same day and not yet run to a
final commit: `after-the-run/shots-loop.sh`. After every commit the host renders the
committed page in headless Chrome in eight game states at two sizes and writes the
pictures where the seats can read them. The trial mandates in `after-the-run/mandates/`
add: the builder reads the newest pictures before claiming a visual rule, and the
reviewer accepts or rejects a visual rule only by naming the picture that shows it.
Full account, including what the operator could not check: `after-the-run/GAME-TRIAL-RESULT.md`.
