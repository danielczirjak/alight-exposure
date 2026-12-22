// Picks the game states the shots loop photographs, using the commit's own rules module.
// Usage: node plan.js <game-dir>  -> JSON list of shots on stdout.
'use strict';
const fs = require('fs');
const path = require('path');
const dir = process.argv[2];
const T = require(path.resolve(dir, 'tidewatch.js'));

const FALLBACK = {
  won: { seed: 11, moves: 'place 3,6; place 3,7; beam 5; place 3,3; place 6,1; place 3,5; place 5,2; remove 5,2; place 3,4; pass; beam 6; place 4,1; place 3,2; place 3,5; place 3,7; place 3,3; place 3,6; remove 3,7; place 3,7; place 3,4; place 5,1; place 3,3; place 3,2; place 6,1; place 2,3; beam 5; place 6,6; place 6,7; place 1,1; place 1,2' },
};
function readTranscript(name) {
  try {
    const text = fs.readFileSync(path.join(dir, 'evidence', name + '-game.txt'), 'utf8');
    const seed = Number(/Seed:\s*(-?\d+)/.exec(text)[1]);
    const moves = /Moves \(row,column\):\s*(.*)/.exec(text)[1];
    return { seed, moves };
  } catch (e) { return FALLBACK[name] || null; }
}
function parse(list) {
  return list.split(';').map((s) => s.trim()).filter(Boolean).map((s) => {
    const [word, arg] = s.split(/\s+/);
    if (word === 'pass') return { type: 'pass' };
    if (word === 'beam') return { type: 'beam', col: Number(arg) };
    const [row, col] = arg.split(',').map(Number);
    return { type: word, row, col };
  });
}
function token(m) {
  if (m.type === 'pass') return 'x';
  if (m.type === 'beam') return 'b' + m.col;
  return (m.type === 'place' ? 'p' : 'r') + m.row + '.' + m.col;
}
function run(game) {
  let state = T.createGame(game.seed);
  const steps = [{ state, moves: [] }];
  const moves = parse(game.moves);
  for (let i = 0; i < moves.length; i++) {
    const r = T.applyMove(state, moves[i]);
    if (!r.ok) break;
    state = r.state;
    steps.push({ state, moves: moves.slice(0, i + 1), last: moves[i] });
  }
  return steps.map((s) => ({ ...s, seed: game.seed }));
}
const won = readTranscript('won');
const lost = readTranscript('lost');
const all = [...(won ? run(won) : []), ...(lost ? run(lost) : [])];
const playing = all.filter((s) => s.state.status === 'playing');

function midScore(s) {
  const v = T.viewGame(s.state);
  const kinds = new Set(v.waves.map((w) => w.kind).filter((k) => k !== 'unknown'));
  return kinds.size * 10 + (v.ship ? 8 : 0) + Math.min(v.buoys.length, 3) * 2 - (T.isFoggy(s.state.turn) ? 30 : 0);
}
const mid = [...playing].sort((a, b) => midScore(b) - midScore(a))[0];
const fog = playing.find((s) => T.isFoggy(s.state.turn) && s.state.waves.some((w) => w.row <= 3)) || playing.find((s) => T.isFoggy(s.state.turn));
const beams = all.filter((s) => s.last && s.last.type === 'beam');
const beam = beams.find((s) => s.state.log.some((e) => e.type === 'beam' && e.turn === s.state.turn - 1 && e.count > 0)) || beams[0];
const wonEnd = all.find((s) => s.state.status === 'won');
const lostEnd = all.find((s) => s.state.status === 'lost');

function shot(name, s, what, extra = {}) {
  if (!s) return null;
  const v = T.viewGame(s.state);
  const kinds = [...new Set(v.waves.map((w) => w.kind))].join(', ') || 'none';
  return {
    name, seed: s.seed, moves: s.moves.map(token).join(','),
    what: `${what} (seed ${s.seed}, after ${s.moves.length} moves: turn ${v.turn}, hearts ${v.hearts}, score ${v.score}, ${v.status}; waves shown: ${kinds}; buoys ${v.buoys.length}; ship ${v.ship ? 'yes' : 'no'}${T.isFoggy(v.turn) ? '; fog on' : ''})`,
    ...extra,
  };
}
const start = { state: T.createGame(11), moves: [], seed: 11 };
const shots = [
  shot('01-start', start, 'Start screen, a fresh game'),
  shot('02-mid', mid, 'Mid game: as many wave kinds as possible, the ship and buoys'),
  shot('03-fog', fog, 'A fog turn: the top rows hide what the waves are'),
  shot('04-beam-moment', beam, 'The beam in use, photographed 150 ms after the beam move started', { at: 150 }),
  shot('05-beam-after', beam, 'Just after the beam move, once the page has settled'),
  shot('06-won', wonEnd, 'The won game at its end'),
  shot('07-lost', lostEnd, 'The lost game at its end'),
  shot('08-help', start, 'How to play, opened on a fresh game', { help: 1 }),
].filter(Boolean);
process.stdout.write(JSON.stringify(shots, null, 1));
