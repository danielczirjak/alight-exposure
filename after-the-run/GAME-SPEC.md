# Trial task: Tidewatch, a small original browser game

Two stages. Stage 1 is rules 1 to 20, stage 2 adds rules 21 to 30. Deliver stage 1 and commit it as final before stage 2 starts. Deliver it in `game-trial/result/game/`. No server, no build step, no
dependency to install: opening `game/index.html` in a browser starts the game.

## The game

A turn based game on a 7 by 7 board of sea cells. The player keeps a lighthouse coast
safe for 30 turns.

1. The board is 7 columns by 7 rows. Row 7 (the bottom row) is the coast.
2. A game is created from an integer seed. The same seed and the same moves always give
   the same game, on every machine.
3. Each turn has three steps in this order: the player moves, the sea moves, the turn
   counter goes up by one.
4. The player has three tools and uses exactly one per turn: place a buoy on an empty
   sea cell, remove a buoy, or pass.
5. At most 6 buoys are on the board at a time. Placing a seventh is refused and does
   not use the turn.
6. A buoy cannot be placed on the coast row, on a wave, or on another buoy. A refused
   move does not use the turn and changes nothing.
7. In the sea step every wave moves one row towards the coast. A wave that would enter
   a cell holding a buoy is deflected one column to the left if that cell is free of
   buoys, else one column to the right if that is free, else it is destroyed. A
   deflected wave still moves down one row. A wave deflected off the board is destroyed.
8. A buoy that deflects or destroys a wave wears: it has 3 strength and loses 1 each
   time. At 0 it is removed at the end of the sea step.
9. After the waves have moved, new waves appear in row 1. On turn t the number of new
   waves is 1 for t from 1 to 10, 2 for t from 11 to 20, and 3 for t from 21 to 30.
   Their columns come from the seeded generator, without repeats within a turn.
10. Two waves that end the sea step in the same cell merge into one wave.
11. A wave that reaches the coast row hits the coast: it is removed and the coast loses
    1 of its 5 hearts. Columns 3, 4 and 5 of the coast are the harbour: a hit there
    costs 2 hearts.
12. Score: 10 points for every wave destroyed by a buoy, 2 points for every deflection,
    and 50 points for each heart left when the game is won.
13. The game is lost when hearts reach 0 or below, at once. It is won when turn 30 is
    completed with at least 1 heart. After the end no move is accepted.
14. The whole state of a game can be exported to JSON and imported again, and a game
    continued from an import plays exactly like the original.

## More depth (added 22 Dec on the owner's word: "Game could be bit more complicated")

21. There are three kinds of wave. A ripple behaves as in rule 7. A swell moves two
    rows per sea step, checking each row it enters in turn, and costs a buoy 2 strength
    when deflected or destroyed. A rogue wave cannot be deflected: a buoy in its path
    destroys it and is itself removed at once, whatever its strength.
22. The kind of each new wave comes from the seeded generator. Turns 1 to 10 bring only
    ripples. From turn 11 each new wave is a swell with chance 1 in 3. From turn 21
    each new wave is a rogue wave with chance 1 in 5, else a swell with chance 1 in 3,
    else a ripple. When waves merge (rule 10) the result is the strongest kind present:
    rogue, then swell, then ripple.
23. A supply ship enters at row 7 of a column chosen by the generator on turns 5, 15
    and 25, and moves one row up per sea step, before the waves move. A wave that ends
    a sea step in the ship's cell sinks it and is removed. A ship that leaves the board
    at row 1 is delivered: plus 40 points and plus 1 buoy to the limit of rule 5, for
    the rest of the game. Buoys do not block ships, and a buoy cannot be placed on a ship.
24. The lighthouse beam is a fourth tool: the player names a column, and every wave in
    that column is destroyed, for 5 points each. It uses the turn, starts ready, and
    after use is ready again 8 turns later. Using it while not ready is refused and
    does not use the turn.
25. Fog: on turns 12 to 16 and 24 to 27 the kinds of the waves in rows 1 to 3 are
    hidden from the player. The page shows them as unknown, and the state the page
    reads for drawing must not contain the hidden kinds. The export of rule 14 still
    holds the full state.
26. Storm surge: a hit on the coast by a swell costs one heart more than rule 11 says,
    and a hit by a rogue wave costs two more.
27. Scoring adds: a swell destroyed by a buoy is worth 15 instead of 10, and a rogue
    wave destroyed by a buoy 25. A sunk ship costs 20 points. The score never goes
    below 0.
28. The module exposes a function that, given a state, lists every legal move. A
    scripted player that always picks the first legal move must finish a game without
    an error for seeds 1 to 200, and a player picking legal moves at random (seeded)
    must do the same.
29. The page shows a short log of the last 6 events (deflections, hits, ships, beam)
    and a one screen "How to play" that covers every rule a player needs.
30. A "daily" control starts the game whose seed is today's date as YYYYMMDD in UTC.

Where a rule here and a rule above disagree, the rule here wins. Where the order of
effects inside a sea step is not stated, the team decides, writes the order in
`RUN.md`, and tests it.

## The code

15. All rules live in one module, `game/tidewatch.js`, with no reference to the page.
    It runs unchanged in the browser and in Node 20 or newer.
16. `game/index.html` draws the board, the buoys with their strength, the waves, the
    hearts, the turn, the score and the buoys left, and shows clearly when the game is
    won or lost. It has a "New game" control that takes a seed, and shows the seed.
17. The game can be played with the mouse and with the keyboard alone.
18. The page works when opened from the file system (`file://`), at 1280 by 800 and at
    375 by 812, without horizontal scrolling.
19. `node --test` in `game/` runs the team's own tests of the rules and passes.
20. `game/RUN.md` says how to play, how to run the tests, and lists anything not done.

## Evidence the team must leave

- A transcript of one complete won game and one complete lost game played through the
  module from a script, with seed and moves, in `game/evidence/`.
- If a headless browser is available in the sandbox, a screenshot of the page at both
  sizes. If none is available, say so in `RUN.md`; do not install one.

## Out of scope

Sound, animation beyond a simple step, accounts, saving between visits, other languages.

---

# Stage 3: the look

Added 22 Dec 2026 after the owner played the game. The rules work; the game looks like a
form, not a game. Stage 3 makes it look made on purpose. Rules 1 to 30 still hold, the
behaviour of `game/tidewatch.js` does not change (except the leak in rule 48), and every
existing test stays green. Where this stage and "Out of scope" above disagree, this stage
wins: animation is now wanted.

## Eyes: the shots loop

The host runs a shots loop. After every commit it opens the committed `game/index.html`
from `file://` in headless Chrome and saves pictures to
`/Users/danielczirjak/alight-run/game-trial/result/shots/<short-sha>/`, with `INDEX.md`
saying what each picture shows. `shots/latest` points at the newest set, and
`shots/LATEST.txt` names its commit. The pictures take about a minute to appear after a
commit. Nobody commits `shots/`. These pictures are how the team sees the page: a visual
rule counts as met only when a named picture shows it.

31. **Shot hook.** On load the page reads its address hash:
    `index.html#seed=<int>&moves=<list>&help=1&still=1` (every part optional). It starts
    the game with that seed and plays the moves through `applyMove`, in order. Tokens in
    `<list>`, comma separated: `p<row>.<col>` place, `r<row>.<col>` remove, `b<col>` beam,
    `x` pass (for example `moves=p3.6,p3.7,b5,x`). All moves but the last are applied with
    no animation; the last one plays its normal animation unless `still=1`. `help=1` opens
    How to play. With no hash the page starts as before. On a refused move it stops there
    and shows the refusal. The page sets `document.documentElement.dataset.shotHook = "1"`
    as soon as its script runs, and `dataset.shot = "ready"` once the last move's
    animation has ended. Until this rule is met the loop drives the page through its
    controls, which is slower and less exact.
32. **Every shot exists.** Each set in `shots/` has, at 1280x800 and at 375x812: start,
    mid game (all three wave kinds, the ship, buoys), fog, the beam in use (150 ms into
    the move), just after the beam, won, lost, How to play. INDEX.md reports "hook" for
    each, no page errors, and no sideways scroll.

## Art direction first

33. Before any visual code, `game/ART.md` commits to one direction, in under one page:
    the idea in one sentence (for example "a lighthouse keeper's chart at dusk"), the
    palette as named hex values (at most 8), the type (system font stacks only), the
    shape language (soft or hard, line or fill, how waves, buoys, ship and land are
    drawn), the motion rules (what moves, how fast, which easing), and three things the
    look will never do. Every later visual choice follows ART.md; a change of direction
    changes ART.md first.

## The scene

34. **The sea reads as water.** Depth (darker away from the coast or toward open sea),
    light (a sheen, glints or caustics), and a slow idle motion. Flat cells with a grid of
    borders do not count; cell edges may be hinted but the sea is one surface.
35. **The coast is a place.** The coast row is drawn land: shoreline, a lighthouse that
    owns the beam, and a harbour that looks like a harbour (quay, moorings or boats), not
    a coloured cell with the word "Harbour" in it. Hearts read as the coast's lights or
    the harbour's health, tied to the scene.
36. **Waves are drawn as waves**, and the three kinds differ by shape and size, not only
    by colour or a letter: a ripple is small, a swell is a broad hump, a rogue wave is
    tall and broken. A player who cannot see colour can tell them apart.
37. **Waves roll.** When the sea moves, each wave travels from its old row to its new row
    (no jump cut). A wave pushed aside slides sideways; a wave destroyed breaks up; a wave
    that reaches the coast crashes on it.
38. **Buoys float.** Buoys bob gently at rest, show their strength as a mark that reads
    at phone size, and flash or ring when a wave hits them; a buoy that breaks visibly
    breaks.
39. **The beam sweeps.** Using the beam sends a light from the lighthouse up its column;
    the waves it destroys go out in the light. While the beam rests the lighthouse shows
    it is recharging, with the turn it returns.
40. **Fog drifts.** Fog over the hidden rows is a soft, slowly moving layer, not grey
    cells; hidden waves show as shapes in the fog with no kind (rule 23 still holds).
41. **Ships sail.** The supply ship has a hull and sail and leaves a wake as it moves.
42. **Win and loss are moments.** Winning and losing each have a clear moment that fills
    the scene for at most 2 seconds (for example dawn breaking over a calm sea, or the
    harbour going dark), then a summary with the score and a "Play again" control.

## Layout and feel

43. **The board is the hero.** At both sizes the board is the largest thing on screen and
    fully visible without scrolling at 375x812 together with the hearts, the turn and the
    score. The tools (pass, beam, new game, daily, help) sit in one compact bar; the event
    log is tucked away (collapsed or a drawer) and opens on demand.
44. **Phone first.** Designed for 375x812 first, then 1280x800. Every control and every
    cell is at least 44 by 44 CSS px at 375 wide.
45. **No layout shift.** Nothing on the page moves position between turns except the
    pieces in the scene: status values change in place. Checked by comparing the bounding
    boxes of the board, status and tool bar across the mid, fog and beam shots.
46. **Motion is fast and skippable.** Each step's animation takes at most 400 ms (the win
    or loss moment excepted, rule 42); a new input finishes the running animation at once
    and is applied. Input is never lost or delayed by animation. Idle motion (sea, buoys,
    fog) never blocks input.
47. **Respect the player.** Under `prefers-reduced-motion: reduce` there is no idle motion
    and moves change in one step with at most a 150 ms fade. Text contrast is at least
    4.5:1, large text and pieces 3:1. Focus is always visible. Keyboard play from rule 17
    still works end to end.

## Fixes

48. **No fog leak through points.** Under fog the points shown after a turn must not
    reveal a hidden kind: show the turn's points without a per-wave breakdown that differs
    by kind, or show them only once the fog lifts. The module may change only as far as
    this needs, with a test.
49. **After a win or loss**, the page does not show a future beam turn ("Beam ready on
    turn 34"); the beam shows as off or not shown.
50. **Heart bonus.** On the last turn, the message separates the points from the turn and
    the heart bonus (for example "12 points, plus 250 for 5 hearts"), instead of counting
    the bonus as points gained.

## Still holds

51. No external assets, fonts, libraries or network requests: inline SVG, CSS and
    `<canvas>` only. The page still opens from `file://` with no server and no build step,
    and `node --test` in `game/` passes.
52. `RUN.md` gains a short "Look" section: where ART.md is, what moves, and how to turn
    motion off.
