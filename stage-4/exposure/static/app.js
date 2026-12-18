// Exposure operations dashboard (stage-2 spec, "Dashboard").
//
// Reads the fleet with the token typed into the page: GET /summary decides whether the token
// is the ops token (a team token can read /exposures, never /summary), then GET /exposures
// gives the first 50 rows of the chosen ecosystem. Everything is drawn once, after both reads
// finish, and only if no newer read has started since (a late answer never draws over a newer
// token or filter). JSON numbers are kept as their text, so days and risk stay exact at any
// size. Nothing here loads from another host.
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const view = {
    form: $("access"), token: $("token"), open: $("open"), refresh: $("refresh"),
    status: $("status"), error: $("error"), failure: $("failure"), fleet: $("fleet"),
    ecosystem: $("ecosystem"), rows: $("exposures"), empty: $("empty"), cut: $("cut"),
    summary: {
      day: $("summary-day"), open_exposures: $("summary-open-exposures"),
      overdue: $("summary-overdue"), exploited_open: $("summary-exploited-open"),
      risk: $("summary-risk"),
    },
  };
  const LIMIT = 50;
  let latest = 0;          // sequence number of the newest read; older answers are dropped
  let opened = false;      // whether the fleet has been shown once (a filter change re-reads)

  // ---- JSON with numbers kept as text ----------------------------------------------------
  function parseJSON(text) {
    let at = 0;
    const fail = () => { throw new Error("malformed JSON from the service"); };
    const space = () => { while (/\s/.test(text[at] || "")) at += 1; };
    function value() {
      space();
      const c = text[at];
      if (c === "{") {
        at += 1; const out = {}; space();
        if (text[at] === "}") { at += 1; return out; }
        for (;;) {
          space(); const key = string(); space();
          if (text[at] !== ":") fail();
          at += 1; out[key] = value(); space();
          if (text[at] === ",") { at += 1; continue; }
          if (text[at] === "}") { at += 1; return out; }
          fail();
        }
      }
      if (c === "[") {
        at += 1; const out = []; space();
        if (text[at] === "]") { at += 1; return out; }
        for (;;) {
          out.push(value()); space();
          if (text[at] === ",") { at += 1; continue; }
          if (text[at] === "]") { at += 1; return out; }
          fail();
        }
      }
      if (c === '"') return string();
      const word = /^(true|false|null)/.exec(text.slice(at, at + 5));
      if (word) { at += word[1].length; return word[1] === "true" ? true : word[1] === "false" ? false : null; }
      const number = /^-?\d+(\.\d+)?([eE][+-]?\d+)?/.exec(text.slice(at));
      if (!number) fail();
      at += number[0].length;
      return { number: number[0] };      // a number, kept exactly as the service wrote it
    }
    function string() {
      if (text[at] !== '"') fail();
      let end = at + 1;
      while (text[end] !== '"') { if (text[end] === "\\") end += 1; end += 1; if (end > text.length) fail(); }
      const out = JSON.parse(text.slice(at, end + 1));
      at = end + 1;
      return out;
    }
    const out = value(); space();
    if (at !== text.length) fail();
    return out;
  }
  const digits = (v) => (v && typeof v === "object" && "number" in v ? v.number : String(v));

  // ---- reading -------------------------------------------------------------------------
  // fetch takes header values as bytes 0-255: send the token's UTF-8 bytes, untrimmed.
  function bearer(token) {
    let out = "Bearer ";
    for (const byte of new TextEncoder().encode(token)) out += String.fromCharCode(byte);
    return out;
  }

  async function get(path, token) {
    const response = await fetch(path, { headers: { Authorization: bearer(token) }, cache: "no-store" });
    const text = await response.text();
    return { status: response.status, body: text ? parseJSON(text) : null };
  }

  async function read(token, ecosystem) {
    const summary = await get("/summary", token);
    if (summary.status === 401 || summary.status === 403) return { refused: summary.status };
    if (summary.status !== 200) throw new Error(`GET /summary answered ${summary.status}`);
    const query = new URLSearchParams({ limit: String(LIMIT) });
    if (ecosystem) query.set("ecosystem", ecosystem);
    const exposures = await get(`/exposures?${query}`, token);
    if (exposures.status !== 200) throw new Error(`GET /exposures answered ${exposures.status}`);
    return { summary: summary.body, exposures: exposures.body };
  }

  async function load(token, reason) {
    latest += 1;
    const mine = latest;
    const ecosystem = view.ecosystem.value;
    busy(reason);
    let outcome;
    try {
      outcome = await read(token, ecosystem);
    } catch (problem) {
      outcome = { failed: problem.message || "the service could not be reached" };
    }
    if (mine !== latest) return;          // a newer read started: this answer is stale
    render(outcome);
  }

  // ---- drawing: one render per read, all parts together ----------------------------------
  function busy(reason) {
    view.status.textContent = reason;
    view.status.classList.add("busy");
  }

  function render(outcome) {
    view.status.classList.remove("busy");
    view.error.hidden = true;
    view.failure.hidden = true;
    if (outcome.refused) {
      view.fleet.hidden = true;
      clearFleet();
      view.error.textContent = outcome.refused === 401
        ? "This token is not known to the service. Enter the current ops token."
        : "This token belongs to another caller. Only the ops token opens the dashboard.";
      view.error.hidden = false;
      view.status.textContent = "Not opened.";
      return;
    }
    if (outcome.failed) {
      view.fleet.hidden = true;
      clearFleet();
      view.failure.textContent = `Could not read the fleet: ${outcome.failed}. Try Refresh.`;
      view.failure.hidden = false;
      view.status.textContent = "Read failed.";
      return;
    }
    opened = true;
    for (const [name, node] of Object.entries(view.summary)) node.textContent = digits(outcome.summary[name]);
    const list = outcome.exposures.exposures;
    view.rows.replaceChildren(...list.map(row));
    view.empty.hidden = list.length !== 0;
    view.cut.hidden = !outcome.exposures.has_more;
    view.fleet.hidden = false;
    const chosen = view.ecosystem.value || "all ecosystems";
    view.status.textContent = `Fleet as of day ${digits(outcome.summary.day)} · ${list.length} exposure${list.length === 1 ? "" : "s"} shown (${chosen}).`;
  }

  function clearFleet() {
    for (const node of Object.values(view.summary)) node.textContent = "";
    view.rows.replaceChildren();
    view.empty.hidden = true;
    view.cut.hidden = true;
  }

  function cell(testid, text, label, className) {
    const span = document.createElement("span");
    if (testid) span.dataset.testid = testid;
    span.dataset.label = label;
    span.setAttribute("role", "cell");
    if (className) span.className = className;
    span.textContent = text;
    return span;
  }

  function row(e) {
    const id = `exposure-${e.deployment_id}/${e.advisory_id}`;
    const state = e.exploited === true ? "exploited" : e.overdue === true ? "overdue" : "open";
    const line = document.createElement("div");
    line.className = "row";
    line.dataset.testid = id;
    line.setAttribute("role", "row");
    line.append(
      cell(null, e.deployment_id, "Deployment", "mono"),
      cell(null, e.advisory_id, "Advisory", "mono"),
      cell(`${id}-package`, `${e.ecosystem} ${e.package}`, "Package"),
      cell(`${id}-version`, e.version, "Version", "mono"),
      cell(`${id}-due`, digits(e.fix_by), "Fix by", "mono"),
      cell(`${id}-state`, state, "State", `state ${state}`),
    );
    return line;
  }

  // ---- wiring --------------------------------------------------------------------------
  view.form.addEventListener("submit", (event) => {
    event.preventDefault();
    load(view.token.value, "Opening the dashboard…");       // the token exactly as typed
  });
  // After a successful Open, Refresh and a filter change read with the token now in the field;
  // neither changes the field or the filter. Before it, both do nothing (the filter choice is
  // kept for the Open).
  view.refresh.addEventListener("click", () => {
    if (opened) load(view.token.value, "Refreshing…");     // nothing before a successful Open
  });
  view.ecosystem.addEventListener("change", () => {
    if (opened) load(view.token.value, "Loading exposures…");
  });
})();
