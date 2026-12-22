// Renders the shot plan with the host's headless Chrome over the DevTools protocol.
// Usage: node shoot.mjs <game-dir> <plan.json> <out-dir> <label>
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const [gameDir, planFile, outDir, label] = process.argv.slice(2);
const plan = JSON.parse(fs.readFileSync(planFile, 'utf8'));
const CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const SIZES = [{ w: 1280, h: 800, mobile: false }, { w: 375, h: 812, mobile: true }];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'tw-shots-'));
const chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
  '--no-first-run', '--no-default-browser-check', '--hide-scrollbars', '--allow-file-access-from-files', 'about:blank'],
  { stdio: 'ignore' });
let port;
for (let i = 0; i < 100 && !port; i++) {
  await sleep(100);
  try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {}
}
if (!port) { chrome.kill(); throw new Error('Chrome did not start'); }
const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
const page = targets.find((t) => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));
let nextId = 1; const waiting = new Map(); const listeners = [];
ws.addEventListener('message', (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && waiting.has(msg.id)) { const { ok, no } = waiting.get(msg.id); waiting.delete(msg.id); msg.error ? no(new Error(msg.error.message)) : ok(msg.result); }
  else if (msg.method) listeners.forEach((f) => f(msg));
});
const send = (method, params = {}) => new Promise((ok, no) => { const id = nextId++; waiting.set(id, { ok, no }); ws.send(JSON.stringify({ id, method, params })); });
const evaluate = async (expression) => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result.value;
const errors = [];
listeners.push((m) => {
  if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
  if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push(m.params.args.map((a) => a.value ?? a.description).join(' '));
});
await send('Page.enable'); await send('Runtime.enable');

const fileUrl = 'file://' + path.resolve(gameDir, 'index.html');
let visit = 0;
async function load(hash) {
  visit += 1;
  const loaded = new Promise((r) => { const f = (m) => { if (m.method === 'Page.loadEventFired') { listeners.splice(listeners.indexOf(f), 1); r(); } }; listeners.push(f); });
  await send('Page.navigate', { url: `${fileUrl}?visit=${visit}${hash}` });
  await loaded;
  await sleep(80);
}
// Fallback for a page without the shot hook: drive it through its controls.
const DRIVE = (s) => `(async () => {
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const input = document.getElementById('seed-input'); const form = document.getElementById('new-game');
  if (input && form) { input.value = '${s.seed}'; form.requestSubmit(); await wait(60); }
  const find = (re) => [...document.querySelectorAll('[aria-label]')].find((e) => re.test(e.getAttribute('aria-label')));
  let last = '';
  for (const t of '${s.moves}'.split(',').filter(Boolean)) {
    let el;
    if (t === 'x') el = document.getElementById('pass');
    else if (t[0] === 'b') el = find(new RegExp('^Beam column ' + t.slice(1) + '$'));
    else { const [r, c] = t.slice(1).split('.'); el = find(new RegExp('^Row ' + r + ', column ' + c + '\\\\b')); }
    if (!el) return 'no control for ' + t;
    if (el === last) await wait(450);
    el.click(); last = el; await wait(20);
  }
  ${s.help ? "document.getElementById('help-open')?.click();" : ''}
  return 'driven';
})()`;

const rows = [];
for (const size of SIZES) {
  await send('Emulation.setDeviceMetricsOverride', { width: size.w, height: size.h, deviceScaleFactor: 1, mobile: size.mobile });
  await send('Emulation.setTouchEmulationEnabled', { enabled: size.mobile });
  for (const s of plan) {
    errors.length = 0;
    const still = s.at ? '' : '&still=1';
    const hash = `#seed=${s.seed}&moves=${s.moves}${s.help ? '&help=1' : ''}${still}`;
    await load(hash);
    const hook = await evaluate("document.documentElement.dataset.shotHook === '1'");
    let how = 'hook';
    if (hook) {
      if (s.at) await sleep(s.at);
      else for (let i = 0; i < 40 && (await evaluate("document.documentElement.dataset.shot")) !== 'ready'; i++) await sleep(100);
    } else {
      how = 'controls (no shot hook yet)';
      const r = await evaluate(DRIVE(s));
      if (r !== 'driven') how += ': ' + r;
      await sleep(s.at || 600);
    }
    const scroll = await evaluate('JSON.stringify([document.documentElement.scrollWidth, document.documentElement.scrollHeight])');
    const shot = await send('Page.captureScreenshot', { format: 'png' });
    const file = `${s.name}-${size.w}x${size.h}.png`;
    fs.writeFileSync(path.join(outDir, file), Buffer.from(shot.data, 'base64'));
    const [sw, sh] = JSON.parse(scroll);
    rows.push(`| ${file} | ${s.what} | ${how}; page ${sw} by ${sh} px${sw > size.w ? ' (SIDEWAYS SCROLL)' : ''}${errors.length ? '; page errors: ' + errors.join(' / ').slice(0, 200) : ''} |`);
  }
}
const index = [`# Shots of ${label}`, '',
  `Made by the host's shots loop with headless Chrome, from the committed files opened as file://. Viewport pictures only (what the player sees without scrolling). Phone pictures emulate a 375 by 812 touch screen.`,
  `Each state is reached from a seed and a move list through the page's shot hook (index.html#seed=..&moves=..); see SPEC.md rule 31. Move list tokens: p<row>.<col> place, r<row>.<col> remove, b<col> beam, x pass.`, '',
  '| Picture | What it shows | How it was reached |', '|---|---|---|', ...rows, ''].join('\n');
fs.writeFileSync(path.join(outDir, 'INDEX.md'), index);
ws.close(); chrome.kill(); await sleep(500); try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); } catch {}
console.log(`wrote ${rows.length} pictures to ${outDir}`);
