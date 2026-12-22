# Alight: Exposure, built by a five seat factory

![Team Alight: five AI agents build a working app from a written brief](after-the-run/images/cover.jpg)

[Watch the 4 minute video](https://youtu.be/XPRaHb7TrOI)

Entry of team Alight to the Dark Factory Hackathon (Starfield Labs and BAND, December 2026).

- Team: Taira Ribeiro, Daniel Czirjak
- Track: exposure
- Stages: 1 to 4, each in its own folder

## How to read this repository

| Path | What it is |
|---|---|
| `FACTORY.md` | The factory: seats, design choices, what failed, measured time and tokens, how bad work is caught, setup |
| `mandates/` | One instruction file per seat, named after the seat as the room shows it. `lead` to `auditor` ran on Claude Code, `lead2` to `auditor2` on Codex during part of stage 2 |
| `mandates-first-run/` | The Claude mandates as they were on 16 Dec, before the Pace section was added |
| `room.json` | The whole Band room "Exposure", as downloaded |
| `usage.json` | Tokens per model, from `harness usage` |
| `stage-1/` to `stage-4/` | One complete service per stage: `Dockerfile`, `RUN.md`, source, the requirements ledger (`LEDGER.md`) and, where lines stayed open, `GAPS.md` |
| `verification/` | The verifier's own checks for stages 1 and 2 |

## What to know before judging

- Stage 1 ran on one dispatch message. Stages 2 to 4 did not: there are nine human
  messages in the room, a switch to Codex seats and back, and two commits made on the
  host from files the seats had staged (`189835e`, `931d175`). `FACTORY.md`, "Measured
  cost and time", lists every one.
- Three requirement lines are open: two in `stage-2/GAPS.md`, one in `stage-4/GAPS.md`.
- To run a stage, follow the `RUN.md` in its folder.
