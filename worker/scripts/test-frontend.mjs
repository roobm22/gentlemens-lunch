#!/usr/bin/env node
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..", "..");
const SITE_DIR = path.join(REPO_ROOT, "site");

const require = createRequire(import.meta.url);
const subApi = require(path.join(SITE_DIR, "submissions.js"));

async function checkHistoricalNavigation() {
  const location = { hash: "#history/GL16" };
  const season = { options: [], addEventListener() {} };
  const view = {};
  const elements = { "#season": season, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": view };
  const requests = [];
  const listeners = {};
  const errors = [];

  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_state, _title, hash) => { location.hash = hash; } },
    window: { addEventListener: (event, listener) => { listeners[event] = listener; } },
    document: {
      addEventListener() {},
      querySelector: (selector) => elements[selector] ?? null,
      body: { classList: { toggle() {} } },
    },
    fetch: async (url) => {
      requests.push(url);
      const data = JSON.parse(fs.readFileSync(path.join(SITE_DIR, url), "utf8"));
      return { ok: true, json: async () => data };
    },
    console: { error: (error) => errors.push(error) },
  });
  await new Promise((resolve) => setImmediate(resolve));

  assert.deepEqual(errors, []);
  assert.equal(location.hash, "#history");
  assert.equal(season.value, "GL27");
  assert.doesNotMatch(season.innerHTML, /GL16/);
  assert.match(season.innerHTML, /GL17/);
  assert.match(view.innerHTML, /Hall of Champions/);
  assert.doesNotMatch(view.innerHTML, /GL16/);
  assert.match(view.innerHTML, /<b>GL17<\/b>/);
  assert.match(view.innerHTML, /#standings\/GL17/);

  location.hash = "#standings/GL16";
  await listeners.hashchange();
  assert.equal(location.hash, "#standings");
  assert.equal(season.value, "GL27");
  assert.deepEqual(requests, ["data/index.json", "data/GL27.json"]);
}

// #19: a failed season load must not leave the previous season's standings under the new selection,
// and an obsolete failure must not replace a newer view. Uses the real built data with injected failures.
async function checkSeasonLoadFailure() {
  const location = { hash: "" };
  const seasonListeners = {};
  const season = { options: [], addEventListener: (event, listener) => { seasonListeners[event] = listener; } };
  const elements = { "#season": season, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": {} };
  const listeners = {};
  const docListeners = {};
  const errors = [];
  const failing = new Set();
  const held = {};
  const document = {
    title: "Gentlemen's Lunch",
    addEventListener: (event, listener) => { docListeners[event] = listener; },
    querySelector: (selector) => elements[selector] ?? null,
    body: { classList: { toggle() {} } },
  };
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_state, _title, hash) => { location.hash = hash; } },
    window: { addEventListener: (event, listener) => { listeners[event] = listener; }, scrollTo() {}, confirm: () => true },
    document,
    fetch: async (url) => {
      if (held[url]) await held[url].promise;
      if (failing.has(url)) return { ok: false, status: 503, json: async () => ({}) };
      const data = JSON.parse(fs.readFileSync(path.join(SITE_DIR, url), "utf8"));
      return { ok: true, json: async () => data };
    },
    console: { error: (error) => errors.push(error) },
  });
  const settle = async () => { for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setImmediate(resolve)); };
  const choose = (id) => { season.value = id; return seasonListeners.change({ target: season }); };
  const click = (dataset) => {
    const target = { dataset, hasAttribute: (name) => name.replace(/^data-/, "").replace(/-(\w)/g, (_m, c) => c.toUpperCase()) in dataset };
    target.closest = () => target;
    return docListeners.click({ target, preventDefault() {} });
  };
  await settle();
  assert.deepEqual(errors, []);
  assert.match(elements["#sub"].textContent, /^2027 season/);

  // A failed current load shows a recoverable error and drops the old season's standings and labels.
  failing.add("data/GL26.json");
  await choose("GL26");
  assert.equal(season.value, "GL26");
  assert.equal(location.hash, "#standings/GL26");
  const failedView = elements["#view"].innerHTML;
  assert.match(failedView, /role="alert"/);
  assert.match(failedView, /GL26/);
  assert.match(failedView, /data-retry-season="GL26"/);
  // The main region stays named by the section heading, and the title reports the error.
  assert.match(failedView, /^<h2 class="visually-hidden" id="section-heading">Standings<\/h2>/);
  assert.equal(document.title, "Couldn't load GL26 · Gentlemen's Lunch");
  assert.doesNotMatch(failedView, /GL27|2027/, "old standings must not stay under the new selection");
  assert.doesNotMatch(elements["#sub"].textContent, /2027/);
  assert.doesNotMatch(elements["#foot"].innerHTML, /Data last changed/);
  assert.equal(errors.length, 1);

  // Switching tabs while the season is unavailable keeps the error instead of throwing.
  await click({ tab: "markets" });
  assert.match(elements["#view"].innerHTML, /data-retry-season="GL26"/);
  assert.match(elements["#view"].innerHTML, /^<h2 class="visually-hidden" id="section-heading">Markets<\/h2>/);
  await click({ tab: "standings" });

  // Retry recovers once the data loads.
  failing.delete("data/GL26.json");
  await click({ retrySeason: "GL26" });
  assert.match(elements["#sub"].textContent, /^2026 season/);
  assert.equal(document.title, "Standings · Gentlemen's Lunch");
  assert.doesNotMatch(elements["#view"].innerHTML, /data-retry-season/);
  assert.match(elements["#foot"].innerHTML, /Data last changed/);

  // An obsolete failure (GL25, slow) cannot replace a newer successful selection (GL24).
  let release;
  held["data/GL25.json"] = { promise: new Promise((resolve) => { release = resolve; }) };
  failing.add("data/GL25.json");
  const slow = choose("GL25");
  await choose("GL24");
  release();
  await slow;
  await settle();
  assert.equal(season.value, "GL24");
  assert.equal(location.hash, "#standings/GL24");
  assert.match(elements["#sub"].textContent, /^2024 season/);
  assert.doesNotMatch(elements["#view"].innerHTML, /data-retry-season/);

  // A failed load through a season link in the page behaves the same way.
  failing.add("data/GL23.json");
  await click({ season: "GL23" });
  assert.equal(season.value, "GL23");
  assert.match(elements["#view"].innerHTML, /data-retry-season="GL23"/);
  assert.doesNotMatch(elements["#sub"].textContent, /2024/);
}

// GL27 is the active, revealed season: every public tab must render it from the real built data
// (no fixture overrides), and GL26 must stay reachable through the season selector.
async function checkActiveRevealedSeason() {
  const location = { hash: "" };
  const season = { options: [], addEventListener() {} };
  const view = {};
  const elements = { "#season": season, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": view };
  const listeners = {};
  const errors = [];
  const requests = [];
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_state, _title, hash) => { location.hash = hash; } },
    window: { addEventListener: (event, listener) => { listeners[event] = listener; } },
    document: {
      addEventListener() {},
      querySelector: (selector) => elements[selector] ?? null,
      body: { classList: { toggle() {} } },
    },
    fetch: async (url) => {
      requests.push(url);
      return { ok: true, json: async () => JSON.parse(fs.readFileSync(path.join(SITE_DIR, url), "utf8")) };
    },
    console: { error: (error) => errors.push(error) },
  });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(errors, []);
  assert.equal(season.value, "GL27");
  assert.match(season.innerHTML, /GL27 \(current\)/);
  for (const id of ["GL26", "GL25", "GL24", "GL23", "GL17"]) assert.match(season.innerHTML, new RegExp(`value="${id}"`));
  assert.match(elements["#sub"].textContent, /2027 season · settles/);

  const gl27 = JSON.parse(fs.readFileSync(path.join(SITE_DIR, "data", "GL27.json"), "utf8"));
  assert.equal(gl27.season.status, "revealed");
  assert.equal(gl27.categories.length, 23);
  for (const category of gl27.categories) {
    assert.equal(Object.keys(category.picks).length, 9, `${category.id} has a pick from all 9 players`);
  }
  assert(gl27.standings_current.every((row) => row.points === 0), "no category has settled yet");

  assert.match(view.innerHTML, /Leading \(projected\)/);
  assert.match(view.innerHTML, /Locked in/);
  assert.doesNotMatch(view.innerHTML, /picks due|under construction/i);

  for (const tab of ["picks", "schedule", "markets"]) {
    location.hash = `#${tab}`;
    await listeners.hashchange();
    assert.equal(location.hash, `#${tab}`);
    assert.equal(season.value, "GL27");
    assert.notEqual(view.innerHTML, "");
    assert.doesNotMatch(view.innerHTML, /Online picks unavailable|Private invitation|picks due/);
  }
  assert.match(view.innerHTML, /S&amp;P 500|S&P 500/);
  location.hash = "#picks";
  await listeners.hashchange();
  assert.match(view.innerHTML, /Super Bowl/);
  assert.match(view.innerHTML, /Mike/);
  for (const label of [
    "Georgia Bulldogs",
    "Texas Longhorns",
    "Miami Hurricanes",
    "Illinois Fighting Illini",
    "Houston Cougars",
    "Duke Blue Devils",
  ]) {
    assert.match(view.innerHTML, new RegExp(`<span class="pick">${label}<`), `GL27 Picks must show ${label}`);
  }
  assert.doesNotMatch(view.innerHTML, /Miami \(FL\) Hurricanes/);
  for (const bare of ["Georgia", "Texas", "Illinois", "Houston", "Duke"]) {
    assert.doesNotMatch(view.innerHTML, new RegExp(`<span class="pick">${bare}<`), `GL27 Picks must not show bare ${bare}`);
  }

  location.hash = "#standings/GL26";
  await listeners.hashchange();
  assert.equal(location.hash, "#standings/GL26");
  assert.equal(season.value, "GL26");
  assert.match(view.innerHTML, /Champion/);
  assert.deepEqual(requests, ["data/index.json", "data/GL27.json", "data/GL26.json"]);
}

const INVITE_TOKEN = "T".repeat(43);

// Mandatory private links (2026-12-04): drives the real site scripts with a fake API and checks
// that the GL27 ballot offers no contestant picker and no entry fields without a resolved invitation.
async function runPicksPage(hash) {
  const location = { hash, hostname: "molinagentlemen.us", search: "" };
  const elements = { "#season": { options: [], addEventListener() {} }, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": {} };
  const calls = [];
  const errors = [];
  const gl27 = JSON.parse(fs.readFileSync(path.join(SITE_DIR, "data", "GL27.json"), "utf8"));
  const roster = [{ participantId: "mike", displayName: "Mike" }, { participantId: "jack", displayName: "Jack" }];
  const detail = {
    competition: {
      id: "GL27", title: "GL27", year: 2027, acceptingSubmissions: true, lifecycleState: "open",
      exclusiveCutoffAt: "2026-12-09T05:00:00.000Z",
    },
    roster,
    questions: gl27.categories.map((c, i) => ({
      questionId: c.id, prompt: c.question, questionType: c.type, sortOrder: i + 1, acceptingSubmissions: true,
      config: { name: c.name, group: c.group, points: c.points, ...(c.choices ? { choices: c.choices } : {}),
        ...(c.unit ? { unit: c.unit } : {}), ...(c.items ? { items: c.items } : {}) },
    })),
  };
  const json = (status, body) => ({ ok: status < 400, status, json: async () => body });
  const sandbox = {
    location,
    history: { replaceState: (_state, _title, next) => { location.hash = next; } },
    document: {
      addEventListener() {},
      querySelector: (selector) => elements[selector] ?? null,
      body: { classList: { toggle() {} } },
    },
    fetch: async (url, init = {}) => {
      calls.push({ url: String(url), headers: init.headers ?? {}, method: init.method ?? "GET" });
      if (String(url).startsWith("data/")) {
        const data = JSON.parse(fs.readFileSync(path.join(SITE_DIR, String(url)), "utf8"));
        // GL27 is now revealed in the real site data. These ballot checks exercise the pre-reveal
        // ballot, so serve GL27 in its picks_open lifecycle state with no picks (fixture only).
        if (String(url) === "data/GL27.json") {
          data.season.status = "picks_open";
          for (const category of data.categories) category.picks = {};
        }
        return json(200, data);
      }
      if (String(url).endsWith("/api/invitations/resolve")) {
        return init.headers?.["X-GL-Invitation"] === INVITE_TOKEN
          ? json(200, { invitation: { competitionId: "GL27", participantId: "jack", displayName: "Jack", expiresAt: "2026-12-09T05:00:00.000Z" }, predictions: [] })
          : json(401, { error: "INVITATION_INVALID", message: "This invitation link is not valid." });
      }
      return json(200, detail);
    },
    console: { error: (error) => errors.push(error) },
  };
  sandbox.window = {
    location, GLSubmissions: subApi, GL_CONFIG: { apiBaseUrl: "https://api.molinagentlemen.us", nativeSubmissionSeasons: ["GL27"] },
    addEventListener() {}, confirm: () => true,
  };
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), sandbox);
  for (let i = 0; i < 8; i += 1) await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(errors, []);
  return { html: elements["#view"].innerHTML, calls, location };
}

async function checkPicksRequireInvitation() {
  const noLink = await runPicksPage("#picks/GL27");
  assert.match(noLink.html, /Private invitation link needed/);
  assert.match(noLink.html, /open the private link from your invitation email/);
  assert.match(noLink.html, /contact the commissioner/);
  assert.match(noLink.html, /Super Bowl/, "the public question list stays readable");
  for (const forbidden of [/data-change-player/, /data-choose-player/, /Choose your name/, /Change<\/button>/,
    /class="q-input/, /<input/, /data-sub-review/, /data-sub-submit/, /<textarea/, /<select/]) {
    assert.doesNotMatch(noLink.html, forbidden, `no-invitation ballot must not contain ${forbidden}`);
  }
  assert(!noLink.calls.some((c) => c.method === "POST"), "no write or resolve request without an invitation");

  const linked = await runPicksPage(`#invite/GL27/${INVITE_TOKEN}`);
  assert.equal(linked.location.hash, "#picks", "the token leaves the address bar (GL27 is the active season, so no season suffix)");
  const resolveCall = linked.calls.find((c) => c.url.endsWith("/api/invitations/resolve"));
  assert.equal(resolveCall?.headers["X-GL-Invitation"], INVITE_TOKEN);
  assert.match(linked.html, /Private invitation/);
  assert.match(linked.html, /<strong>Jack<\/strong>/);
  assert.doesNotMatch(linked.html, /Private invitation link needed/);
  assert.doesNotMatch(linked.html, /data-change-player|data-choose-player|Choose your name|Change<\/button>/);
  assert.match(linked.html, /data-sub-review/, "an invited contestant can enter picks");
  assert(!linked.html.includes(INVITE_TOKEN), "the token is never rendered");

  const badLink = await runPicksPage(`#invite/GL27/${"X".repeat(43)}`);
  assert.match(badLink.html, /not valid/);
  assert.match(badLink.html, /contact the commissioner/);
  assert.doesNotMatch(badLink.html, /data-sub-review|data-change-player|<input/);

  assert.match(subApi.friendlyErrorMessage(401, "INVITATION_REQUIRED"), /private invitation link/i);
}

// Markets tab (Phase 6.2): per-instrument source, time and freshness, judged at viewing time.
// All data here is synthetic.
async function runMarketsPage(schedule, extra = {}) {
  const hours = (n) => new Date(Date.now() + n * 3600e3).toISOString();
  const quote = (extra) => ({ available: true, observed_at: hours(-1), retrieved_at: hours(-1), source: "Synthetic Feed",
    backup: false, retained: false, stale_after: hours(1), closed_from: null, closed_until: null, ...extra });
  const closest = (id, market) => ({ id, name: id, group: "Markets", type: "closest", unit: "usd", status: "live",
    points: [5, 3, 1], result: market.latest === undefined ? {} : { value: market.latest }, picks: {}, points_awarded: {}, detail: {}, market });
  const season = {
    generated_at: hours(-1), prices_as_of: hours(-2),
    prices_refresh: { status: "partial", ...(schedule ? { schedule } : {}), retained: ["latest:CCC"], missing: ["latest:DDD"] },
    season: { id: "GL99", year: 2027, status: "active", settlement_date: "2027-12-23", players: [] },
    players: [], market_caps: { AAA: 2e12 }, today: {},
    categories: [
      closest("fresh-one", { latest: 10, observation: quote({}) }),
      closest("closed-one", { latest: 11, observation: quote({ stale_after: hours(30), closed_from: hours(-1), closed_until: hours(20) }) }),
      closest("unknown-one", { latest: 14, observation: quote({ stale_after: null }) }),
      closest("untimed-one", { latest: 15, observation: quote({ observed_at: null, stale_after: null }) }),
      closest("stale-one", { latest: 12, observation: quote({ stale_after: hours(-0.5), retained: true, backup: true, observed_at: null }) }),
      closest("missing-one", { observation: { available: false } }),
      { id: "caps", name: "caps", group: "Markets", type: "ranking", status: "live", points: [5, 3, 1], items: ["AAA", "BBB"],
        result: { order: ["AAA", "BBB"] }, picks: {}, points_awarded: {}, detail: {},
        market: { quotes: [{ symbol: "AAA", value: 2e12, ...quote({}) }, { symbol: "BBB", value: null, available: false }] } },
      { ...closest("rate", { reference_check: { ...quote({}), value: 4, effective_date: "2026-09-17" } }), unit: "rate", status: "pending" },
    ],
    standings_current: [], standings_projected: [], champions: [], ...extra,
  };
  const index = { active: "GL99", seasons: [{ id: "GL99", title: "GL99", status: "active", settlement_date: "2027-12-23" }], players: {}, history: [] };
  const location = { hash: "#markets" };
  const elements = { "#season": { options: [], addEventListener() {} }, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": {} };
  const docListeners = {};
  const errors = [];
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_state, _title, hash) => { location.hash = hash; } },
    window: { addEventListener() {} },
    document: {
      addEventListener: (event, fn) => { docListeners[event] = fn; },
      querySelector: (s) => elements[s] ?? null,
      querySelectorAll: () => [],
      getElementById: () => null,
      body: { classList: { toggle() {} } },
    },
    fetch: async (url) => ({ ok: true, json: async () => (url === "data/index.json" ? index : season) }),
    console: { error: (error) => errors.push(error) },
  });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(errors, []);
  return { html: elements["#view"].innerHTML, foot: elements["#foot"].innerHTML, docListeners };
}

async function checkMarketsFreshness() {
  const { html, foot } = await runMarketsPage("hourly");
  const card = (name) => html.split('<div class="card mk-card">').find((part) => part.includes(`<h3>${name}</h3>`));
  assert.doesNotMatch(html, /class="quote"|class="quotes"/, "freshness details live in popovers, not extra inline rows");
  assert.match(card("fresh-one"), /<button type="button" class="quote-btn is-fresh" data-quote-pop="quote-pop-fresh-one" aria-expanded="false" aria-controls="quote-pop-fresh-one" aria-label="Price details: Fresh"/);
  assert.match(card("fresh-one"), /id="quote-pop-fresh-one"[\s\S]*hidden>[\s\S]*quote-badge fresh">Fresh<[\s\S]*Quoted .*Fetched .* · Synthetic Feed/);
  assert.doesNotMatch(card("fresh-one"), /backup source|missed/);
  assert.match(card("closed-one"), /quote-pill closed">Market closed<[\s\S]*id="quote-pop-closed-one"[\s\S]*hidden>[\s\S]*quote-badge closed">Market closed</);
  assert.match(card("unknown-one"), /quote-pill unknown">Age unknown<[\s\S]*Market hours aren&#39;t configured for this date/);
  assert.match(card("untimed-one"), /quote-pill unknown">Time unknown<[\s\S]*Synthetic Feed didn&#39;t include a quote time with this price/);
  assert.match(card("stale-one"), /quote-pill stale">Stale<[\s\S]*didn't include a quote time; age is measured from when it was fetched[\s\S]*Synthetic Feed \(backup source\)[\s\S]*The latest update missed this quote/);
  assert.match(card("missing-one"), /quote-pill unavailable">Unavailable<[\s\S]*mk-now">—<[\s\S]*id="quote-pop-missing-one"[\s\S]*No quote is available yet\./);
  assert.match(card("caps"), /order-head"><span class="meta">Current order by market cap:<\/span><button type="button" class="quote-btn" data-quote-pop="quote-pop-caps"[^>]*><span class="quote-pill unavailable">Unavailable<\/span><\/button>/);
  assert.match(card("caps"), /id="quote-pop-caps"[\s\S]*hidden>[\s\S]*<b>AAA<\/b><span>\$2\.00T<\/span><span class="quote-badge fresh">Fresh<\/span>[\s\S]*<b>BBB<\/b><span>—<\/span><span class="quote-badge unavailable">Unavailable<\/span>/);
  assert.match(card("rate"), /aria-label="Rate check details: Fresh"[\s\S]*upper bound of 4% \(since Sep 17, 2026\)[\s\S]*For information only/);
  assert.match(html, /The latest update was incomplete: 1 quote shows its last known value; 1 quote is unavailable\./);
  assert.match(html, /about once an hour; a check can run late or be skipped/);
  assert.doesNotMatch(html, /update automatically each day/);
  assert.match(foot, /oldest market price retrieved/);

  // Legacy snapshot (no refresh.schedule) explains that quote times weren't recorded yet.
  const legacy = await runMarketsPage(null);
  const legacyUntimed = legacy.html.split('<div class="card mk-card">').find((part) => part.includes("<h3>untimed-one</h3>"));
  assert.match(legacyUntimed, /quote-pill unknown">Time unknown<[\s\S]*fetched before quote times were recorded[\s\S]*next refresh will add quote times/);

  const failedNoAsOf = await runMarketsPage("daily", {
    prices_as_of: null,
    prices_refresh: { status: "failed", schedule: "daily", retained: [], missing: ["latest:AAA", "latest:BBB"] },
  });
  assert.match(failedNoAsOf.html, /The latest update was incomplete: 2 quotes are unavailable\./);
  const daily = await runMarketsPage("daily");
  assert.match(daily.html, /checked once a day, after the US market closes/);
  assert.doesNotMatch(daily.html, /once an hour/);
}

// Market odds outlook sheet & Picks chips (Phase 6.3). All data here is synthetic; the real build publishes none.
async function runProjectionsPage({ advertised = true, status = "active", expiresIn = 20, hash = "#standings", extra = {} } = {}) {
  const hours = (n) => new Date(Date.now() + n * 3600e3).toISOString();
  const cat = (id, name) => ({ id, name, group: "Sports", type: "winner_runnerup", points: [5, 3], status: "pending",
    result: {}, picks: { p1: "Ants", p2: "Bees" }, points_awarded: {}, detail: {}, market: {} });
  const season = {
    generated_at: hours(-1), ...(advertised ? { projections_file: "data/GL99-projections.json" } : {}),
    season: { id: "GL99", year: 2027, status, settlement_date: "2027-12-23", picks_close: "2026-11-01T05:00:00Z", players: ["p1", "p2"] },
    players: [{ id: "p1", name: "Synthetic One" }, { id: "p2", name: "Synthetic Two" }],
    categories: [cat("full", "Full Cup"), cat("part", "Part Cup"), cat("wait", "Waiting Cup"), cat("none", "Thin Cup")],
    standings_current: [{ player: "p1", points: 3, rank: 1 }, { player: "p2", points: 0, rank: 2 }],
    standings_projected: [{ player: "p1", points: 3, rank: 1 }, { player: "p2", points: 0, rank: 2 }],
    champions: [], market_caps: {}, today: {},
  };
  const rows = (full) => [{ id: "full", state: "full", expected: full, flags: ["stale"] },
    { id: "part", state: "partial", lower_bound: 1.15, unavailable_state: "missing_market", flags: ["eliminated_per_market"] },
    { id: "wait", state: "awaiting_certification" },
    { id: "none", state: "unavailable", unavailable_state: "wide_spread" }];
  const entry = (player, actual, full, rank) => ({ player, actual, expected_remaining: full, projected_total: actual + full,
    rank, covered_questions: 1, unsettled_questions: 4, oldest_observation: hours(-4), warnings: ["Some prices are stale."], questions: rows(full) });
  const projections = {
    season: "GL99", ranked: true, rank_note: "Ranked on 1 unsettled question(s).", covered_questions: ["full"],
    unsettled_questions: ["full", "part", "wait", "none"], oldest_observation: hours(-4), stale_after: hours(-1),
    expires_after: hours(expiresIn), warnings: ["Some prices are stale."],
    excluded_questions: [{ id: "part", name: "Part Cup", states: ["partial"] },
      { id: "wait", name: "Waiting Cup", states: ["awaiting_certification"] }],
    players: [entry("p1", 3, 1.5678, 1), entry("p2", 0, 3.5, 2)], ...extra,
  };
  const index = { active: "GL99", seasons: [{ id: "GL99", title: "GL99", status }], players: {}, history: [] };
  const location = { hash };
  const sheetBody = { innerHTML: "", querySelector: () => null };
  const elements = {
    "#season": { options: [], addEventListener() {} },
    "#tabs": { children: [] },
    "#sub": {},
    "#foot": {},
    "#view": {},
    "#proj-sheet-body": sheetBody,
  };
  const listeners = {};
  const errors = [];
  const requests = [];
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_state, _title, nextHash) => { location.hash = nextHash; } },
    window: { addEventListener() {}, scrollTo() {} },
    document: {
      addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
      querySelector: (s) => elements[s] ?? null,
      querySelectorAll: () => [],
      body: { classList: { toggle() {} } },
    },
    fetch: async (url) => {
      requests.push(url);
      const body = url === "data/index.json" ? index : url === "data/GL99.json" ? season : projections;
      return { ok: true, json: async () => structuredClone(body) };
    },
    console: { error: (error) => errors.push(error) },
  });
  for (let i = 0; i < 4; i += 1) await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(errors, []);
  const click = async (dataset, attrs = {}) => {
    const target = {
      dataset,
      closest: () => target,
      hasAttribute: (name) => Boolean(attrs[name]),
    };
    for (const fn of listeners.click || []) await fn({ target, preventDefault() {} });
  };
  return {
    get html() { return elements["#view"].innerHTML; },
    get sheetBodyHtml() { return sheetBody.innerHTML; },
    get tabs() { return elements["#tabs"].innerHTML; },
    get hash() { return location.hash; },
    requests,
    click,
  };
}

async function checkProjectionsView() {
  // No Projections tab; old #projections hash falls back to #standings.
  const routed = await runProjectionsPage({ hash: "#projections" });
  assert.equal(routed.hash, "#standings");
  assert.doesNotMatch(routed.tabs, /data-tab="projections"|Projections/i);

  // Standings: unified whole-number Projected == Market odds sheet total, plus defending-champion tiebreak.
  const page = await runProjectionsPage({ hash: "#standings" });
  assert.equal(page.hash, "#standings");
  assert.doesNotMatch(page.tabs, /projections/i);
  assert.match(page.html, /card leader has-odds-trigger/);
  assert.match(page.html, /data-proj-sheet-open[^>]*>.*Market odds ›/);
  assert.match(page.html, /<dialog class="team-dialog proj-dialog" id="proj-sheet-dialog"/);
  assert.match(page.html, /not official; points are awarded only from certified results\./);
  assert.doesNotMatch(page.html, /Separate from Standings' <b>Projected<\/b>/);
  assert.match(page.html, /Breakdown of Standings' <b>Projected<\/b> column/);
  assert.match(page.html, /1 of 4 unsettled questions/);
  // p1: actual 3 + 1.5678 = 4.5678 -> rounds to 5; p2: actual 0 + 3.5 = 3.5 -> rounds to 4.
  // Both Standings table and sheet total show the exact same whole numbers (5 and 4).
  assert.match(page.html, /<div class="pts-big">5 points<\/div>/);
  assert.match(page.html, /Synthetic One[\s\S]*?<td class="num">3<\/td>\s*<td class="num big">5<\/td>/);
  assert.match(page.html, /data-sheet-player="p1"[\s\S]*Synthetic One<\/span><\/button><\/td>\s*<td class="num">3<\/td>\s*<td class="num">1\.6<\/td>\s*<td class="num big">5<\/td>/);
  assert.match(page.html, /data-sheet-player="p2"[\s\S]*Synthetic Two<\/span><\/button><\/td>\s*<td class="num">0<\/td>\s*<td class="num">3\.5<\/td>\s*<td class="num big">4<\/td>/);
  assert.doesNotMatch(page.html, /1\.5678|4\.5678/, "fractions are shown with one decimal or rounded whole numbers");
  assert.match(page.html, /Oldest market price used: /);
  assert.match(page.html, /Some prices are stale\./);
  assert.doesNotMatch(page.html, /The prices behind these projections are stale\./, "do not duplicate stale warning");
  assert.match(page.html, /Not in the totals \(2\)[\s\S]*Waiting Cup[\s\S]*awaiting the official result/);
  assert.doesNotMatch(page.html, /kalshi|Source:/i, "no provider is named without permission");

  // Expanding a player row inside the sheet shows every question with one-decimal expected points and source.
  await page.click({ sheetPlayer: "p1" });
  assert.match(page.sheetBodyHtml, /Full Cup[\s\S]*Market odds[\s\S]*1\.6/);
  assert.match(page.sheetBodyHtml, /≥ 1\.1|≥ 1\.2/);
  assert.match(page.sheetBodyHtml, /Market odds · Lower bound from the winner price only · not in the total · uses a market settlement, not an official result/);
  assert.match(page.sheetBodyHtml, /Awaiting official result/);
  assert.match(page.sheetBodyHtml, /No odds yet · buy and sell prices too far apart/);

  // Uncovered / unranked projections fall back cleanly on Standings and hide sheet totals with rank_note.
  const uncovered = await runProjectionsPage({ extra: { covered_questions: [], ranked: false, rank_note: "No ranking: 0 unsettled question(s)." } });
  assert.match(uncovered.html, /market odds unavailable/);
  assert.match(uncovered.html, /Synthetic One<\/span><\/button><\/td>\s*<td class="num">3<\/td>\s*<td class="num">—<\/td>\s*<td class="num big">—<\/td>/);
  assert.match(uncovered.html, /No ranking: 0 unsettled question\(s\)\./);

  // Source attribution renders only when source_label is present.
  const attributed = await runProjectionsPage({ extra: { source_label: "Synthetic Exchange" } });
  assert.match(attributed.html, /Source: Synthetic Exchange/);

  // Expired projections hide sports estimates and fall back on Standings with visible label.
  const old = await runProjectionsPage({ expiresIn: -1 });
  assert.match(old.html, /out of date, so sports estimates are hidden/);
  assert.match(old.html, /market odds unavailable/);
  assert.doesNotMatch(old.html, />1\.6<|>4\.6<|≥ 1\./);

  // Picks tab: updated legend line, visible "Expected points" header, and one-decimal chips across views.
  const picksPage = await runProjectionsPage({ hash: "#picks" });
  assert.equal(picksPage.hash, "#picks");
  assert.match(picksPage.html, /picks-odds-legend[\s\S]*~pts<\/b> = expected points \(market odds, today's values, 50\/50 coin flip\) · [\s\S]*not official · [\s\S]*data-proj-sheet-open[^>]*>Market odds ›/);
  assert.match(picksPage.html, /<dialog class="team-dialog proj-dialog" id="proj-sheet-dialog"/);
  assert.match(picksPage.html, /<div class="rows-head"><span>Player<\/span><span>Pick<\/span><span class="num">Expected points<\/span><\/div>/);
  assert.match(picksPage.html, /<span class="proj-chip"[^>]*>~1\.6<\/span>/);
  assert.match(picksPage.html, /<span class="proj-chip is-partial"[^>]*>≥1\.[12]<\/span>/);
  assert.doesNotMatch(picksPage.html, /picks-odds-pop|proj-cat-note|proj-player-strip/, "no separate popover, per-card footer or player banner");

  await picksPage.click({ pv: "player" });
  assert.match(picksPage.html, /<div class="rows-head byplayer"><span>Category<\/span><span>Pick<\/span><span class="num">Expected points<\/span><\/div>/);
  assert.match(picksPage.html, /<span class="proj-chip"[^>]*>~1\.6<\/span>/);
  assert.match(picksPage.html, /<span class="proj-chip is-partial"[^>]*>≥1\.[12]<\/span>/);

  await picksPage.click({ pv: "grid" });
  assert.match(picksPage.html, /<span class="proj-chip"[^>]*>~1\.6<\/span>/);
  assert.match(picksPage.html, /<span class="proj-chip is-partial"[^>]*>≥1\.[12]<\/span>/);
  assert.match(picksPage.html, /proj-grid-total[\s\S]*Projected \(1\/4 unsettled\)[\s\S]*<td>5<div class="meta">\+1\.6 exp\.<\/div><\/td>/);

  // Expired projections on Picks hide sports numbers and show muted chips.
  const oldPicks = await runProjectionsPage({ hash: "#picks", expiresIn: -1 });
  assert.match(oldPicks.html, /Market odds are out of date/);
  assert.match(oldPicks.html, /proj-chip is-muted/);
  assert.doesNotMatch(oldPicks.html, /~1\.6|≥1\.[12]|\+1\.6/);

  // With projections disabled (not advertised) on a sports-only season, Standings shows fallback label
  // and no sheet/trigger renders. In preview (planning), nothing projection-related renders.
  const noProjStandings = await runProjectionsPage({ advertised: false, hash: "#projections" });
  assert.doesNotMatch(noProjStandings.tabs, /projections/i);
  assert.equal(noProjStandings.hash, "#standings");
  assert.match(noProjStandings.html, /market odds unavailable/);
  assert.doesNotMatch(noProjStandings.html, /proj-sheet-dialog|data-proj-sheet-open|Market odds ›|proj-chip/);
  assert(!noProjStandings.requests.some((url) => url.includes("projections")));

  const noProjPicks = await runProjectionsPage({ advertised: false, hash: "#picks" });
  assert.doesNotMatch(noProjPicks.html, /proj-sheet-dialog|data-proj-sheet-open|picks-odds-legend|proj-chip|proj-grid-total/);

  const planningStandings = await runProjectionsPage({ status: "planning", hash: "#projections" });
  assert.equal(planningStandings.hash, "#standings");
  assert.doesNotMatch(planningStandings.html, /proj-sheet-dialog|data-proj-sheet-open|Market odds|proj-chip|Expected points|market odds unavailable/);

  const planningPicks = await runProjectionsPage({ status: "planning", hash: "#picks" });
  assert.doesNotMatch(planningPicks.html, /proj-sheet-dialog|data-proj-sheet-open|picks-odds-legend|proj-chip|proj-grid-total/);

  // Unified Standings + Picks + fallback with money questions, coin flip, props, and runner-up estimate.
  await checkUnifiedStandingsAndFallback();
}

async function checkUnifiedStandingsAndFallback() {
  const hours = (n) => new Date(Date.now() + n * 3600e3).toISOString();
  const baseSeason = {
    generated_at: hours(-1),
    season: { id: "GL99", year: 2027, status: "revealed", settlement_date: "2027-12-23", players: ["p1", "p2"], defending_champion: "p1" },
    players: [{ id: "p1", name: "Alice" }, { id: "p2", name: "Bob" }],
    categories: [
      { id: "cfp", name: "CFP", group: "Sports", type: "winner_runnerup", points: [5, 3], status: "final",
        result: { winner: "Georgia", runner_up: "Texas" }, picks: { p1: "Georgia", p2: "Texas" },
        points_awarded: { p1: 5, p2: 3 }, detail: {}, market: {} },
      { id: "ucl", name: "Champions League", group: "Sports", type: "winner_runnerup", points: [5, 3], status: "pending",
        result: {}, picks: { p1: "Barcelona", p2: "Real Madrid" }, points_awarded: { p1: 0, p2: 0 }, detail: {}, market: {} },
      { id: "sb_coin_flip", name: "Super Bowl coin flip", group: "Sports", type: "exact", points: 1, choices: ["Heads", "Tails"],
        status: "pending", result: {}, picks: { p1: "Heads", p2: "Tails" }, points_awarded: { p1: 0, p2: 0 }, detail: {}, market: {} },
      { id: "sp500", name: "S&P 500", group: "Markets", type: "closest", points: [5, 3, 1], unit: "index", status: "live",
        result: { value: 7000 }, picks: { p1: 7000, p2: 7500 }, points_awarded: { p1: 5, p2: 3 }, detail: { p1: { distance: 0 }, p2: { distance: 500 } }, market: {} },
      { id: "scotus", name: "Supreme Court vacancy", group: "Props", type: "exact", points: 3, choices: ["Yes", "No"],
        status: "pending", result: {}, picks: { p1: "No", p2: "Yes" }, points_awarded: { p1: 0, p2: 0 }, detail: {}, market: {} },
    ],
    standings_current: [{ player: "p1", points: 5, rank: 1 }, { player: "p2", points: 3, rank: 2 }],
    standings_projected: [{ player: "p1", points: 10, rank: 1 }, { player: "p2", points: 6, rank: 2 }],
    projection_fallback: {
      tiebreak: null,
      covered_questions: ["sb_coin_flip", "sp500", "scotus"],
      players: [
        {
          player: "p1", actual: 5, expected_remaining: 8.5, projected_total: 13.5, projected_rounded: 14, rank: 1,
          questions: [
            { id: "cfp", state: "settled", points: 5 },
            { id: "ucl", state: "unavailable", source: "no_odds" },
            { id: "sb_coin_flip", state: "full", expected: 0.5, source: "fixed_odds" },
            { id: "sp500", state: "full", expected: 5.0, source: "todays_value" },
            { id: "scotus", state: "full", expected: 3.0, source: "todays_value" },
          ],
        },
        {
          player: "p2", actual: 3, expected_remaining: 3.5, projected_total: 6.5, projected_rounded: 7, rank: 2,
          questions: [
            { id: "cfp", state: "settled", points: 3 },
            { id: "ucl", state: "unavailable", source: "no_odds" },
            { id: "sb_coin_flip", state: "full", expected: 0.5, source: "fixed_odds" },
            { id: "sp500", state: "full", expected: 3.0, source: "todays_value" },
            { id: "scotus", state: "full", expected: 0.0, source: "todays_value" },
          ],
        },
      ],
    },
    champions: ["p1"], market_caps: {}, today: {},
  };
  const projections = {
    season: "GL99", ranked: true,
    tiebreak: { rule: "defending_champion", holder: "p1", tied: ["p1", "p2"], points: 15 },
    covered_questions: ["ucl", "sb_coin_flip", "sp500", "scotus"],
    unsettled_questions: ["ucl", "sb_coin_flip", "sp500", "scotus"],
    oldest_observation: hours(-1), stale_after: hours(2), expires_after: hours(20),
    warnings: [], excluded_questions: [],
    players: [
      {
        player: "p1", actual: 5, expected_remaining: 9.7, projected_total: 14.7, projected_rounded: 15, rank: 1,
        covered_questions: 4, unsettled_questions: 4, oldest_observation: hours(-1), warnings: [],
        questions: [
          { id: "cfp", state: "settled", points: 5 },
          { id: "ucl", state: "full", expected: 1.2, source: "market_odds", runner_up_note: "runner-up estimated from championship odds (4-round model)", flags: ["runner_up_estimated"] },
          { id: "sb_coin_flip", state: "full", expected: 0.5, source: "fixed_odds", flags: [] },
          { id: "sp500", state: "full", expected: 5.0, source: "todays_value", flags: [] },
          { id: "scotus", state: "full", expected: 3.0, source: "todays_value", flags: [] },
        ],
      },
      {
        player: "p2", actual: 3, expected_remaining: 11.6, projected_total: 14.6, projected_rounded: 15, rank: 2,
        covered_questions: 4, unsettled_questions: 4, oldest_observation: hours(-1), warnings: [],
        questions: [
          { id: "cfp", state: "settled", points: 3 },
          { id: "ucl", state: "full", expected: 8.1, source: "market_odds", runner_up_note: "runner-up estimated from championship odds (4-round model)", flags: ["runner_up_estimated"] },
          { id: "sb_coin_flip", state: "full", expected: 0.5, source: "fixed_odds", flags: [] },
          { id: "sp500", state: "full", expected: 3.0, source: "todays_value", flags: [] },
          { id: "scotus", state: "full", expected: 0.0, source: "todays_value", flags: [] },
        ],
      },
    ],
  };

  async function mount(withProj, hash) {
    const season = structuredClone(baseSeason);
    if (withProj) season.projections_file = "data/GL99-projections.json";
    const index = { active: "GL99", seasons: [{ id: "GL99", title: "GL99", status: "revealed" }], players: {}, history: [] };
    const location = { hash };
    const sheetBody = { innerHTML: "", querySelector: () => null };
    const elements = { "#season": { options: [], addEventListener() {} }, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": {}, "#proj-sheet-body": sheetBody };
    const clickListeners = [];
    const errors = [];
    vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
      location,
      history: { replaceState: (_s, _t, h) => { location.hash = h; } },
      window: { addEventListener() {}, scrollTo() {} },
      document: { addEventListener: (t, fn) => { if (t === "click") clickListeners.push(fn); }, querySelector: (s) => elements[s] ?? null, querySelectorAll: () => [], body: { classList: { toggle() {} } } },
      fetch: async (url) => ({ ok: true, json: async () => structuredClone(url === "data/index.json" ? index : url === "data/GL99.json" ? season : projections) }),
      console: { error: (e) => errors.push(e) },
    });
    for (let i = 0; i < 4; i += 1) await new Promise((r) => setImmediate(r));
    assert.deepEqual(errors, []);
    const click = async (dataset) => {
      const target = { dataset, closest: () => target, hasAttribute: () => false };
      for (const fn of clickListeners) await fn({ target, preventDefault() {} });
    };
    return { get html() { return elements["#view"].innerHTML; }, get sheet() { return sheetBody.innerHTML; }, click };
  }

  // 1. Unified Standings + Sheet agree on rounded total (15) & defending-champion tiebreak.
  const unified = await mount(true, "#standings");
  assert.match(unified.html, /<div class="who">Alice<\/div><div class="pts-big">15 points<\/div>/);
  assert.match(unified.html, /Alice and Bob are tied at 15\. Alice, the defending champion, holds the tiebreak\./);
  assert.match(unified.html, /data-sheet-player="p1"[\s\S]*<td class="num">5<\/td>\s*<td class="num">9\.7<\/td>\s*<td class="num big">15<\/td>/);
  assert.match(unified.html, /data-sheet-player="p2"[\s\S]*<td class="num">3<\/td>\s*<td class="num">11\.6<\/td>\s*<td class="num big">15<\/td>/);

  // Sheet breakdown lists every question with one-decimal expected points and source.
  await unified.click({ sheetPlayer: "p1" });
  assert.match(unified.sheet, /CFP[\s\S]*Certified result[\s\S]*\+5/);
  assert.match(unified.sheet, /Champions League[\s\S]*Market odds · runner-up estimated from championship odds \(4-round model\)[\s\S]*1\.2/);
  assert.match(unified.sheet, /Super Bowl coin flip[\s\S]*50\/50[\s\S]*0\.5/);
  assert.match(unified.sheet, /S&amp;P 500[\s\S]*Today&#39;s value[\s\S]*5\.0/);
  assert.match(unified.sheet, /Supreme Court vacancy[\s\S]*Today&#39;s value[\s\S]*3\.0/);

  // 2. Picks tab: settled CFP keeps +5/+3 badge; unsettled live S&P 500, coin flip, props show ~5.0, ~0.5, ~3.0, ~0.0.
  const picksUnified = await mount(true, "#picks");
  assert.match(picksUnified.html, /<span class="pts p5">\+5<\/span>/);
  assert.match(picksUnified.html, /<span class="proj-chip"[^>]*>~5\.0<\/span>/);
  assert.match(picksUnified.html, /<span class="proj-chip"[^>]*>~0\.5<\/span>/);
  assert.match(picksUnified.html, /<span class="proj-chip"[^>]*>~3\.0<\/span>/);
  assert.match(picksUnified.html, /<span class="proj-chip is-zero"[^>]*>~0\.0<\/span>/);

  // Rough estimate (thin market): labelled in the breakdown and on the pick chip, beside the
  // runner-up note; rows without the flag are unchanged.
  assert.doesNotMatch(unified.sheet, /Rough estimate/);
  assert.doesNotMatch(picksUnified.html, /Rough estimate/);
  for (const entry of projections.players) {
    const row = entry.questions.find((q) => q.id === "ucl");
    row.flags = ["rough_estimate_thin_market", "runner_up_estimated"];
    row.runner_up_note = "runner-up estimated from championship odds (7-round Grand Slam model)";
  }
  const rough = await mount(true, "#standings");
  await rough.click({ sheetPlayer: "p1" });
  assert.match(rough.sheet, /Champions League[\s\S]*Rough estimate: thin market odds · runner-up estimated from championship odds \(7-round Grand Slam model\)[\s\S]*1\.2/);
  const roughPicks = await mount(true, "#picks");
  assert.match(roughPicks.html, /title="Rough estimate: thin market odds \(runner-up estimated from championship odds \(7-round Grand Slam model\)\) · not official">~1\.2</);

  // 3. Fallback when projections file is absent: committed interim + coin flip + scotus, visible label.
  // p1: committed 10 + coin flip 0.5 + scotus 3 = 13.5 -> rounds half-up to 14
  // p2: committed 6 + coin flip 0.5 + scotus 0 = 6.5 -> rounds half-up to 7
  const fbStandings = await mount(false, "#standings");
  assert.match(fbStandings.html, /market odds unavailable/);
  assert.match(fbStandings.html, /<div class="who">Alice<\/div><div class="pts-big">14 points<\/div>/);
  assert.match(fbStandings.html, /Alice[\s\S]*?<td class="num">5<\/td>\s*<td class="num big">14<\/td>/);
  assert.match(fbStandings.html, /Bob[\s\S]*?<td class="num">3<\/td>\s*<td class="num big">7<\/td>/);
  assert.doesNotMatch(fbStandings.html, /proj-sheet-dialog/);

  const fbPicks = await mount(false, "#picks");
  assert.match(fbPicks.html, /market odds unavailable/);
  assert.match(fbPicks.html, /Expected points/);
  assert.match(fbPicks.html, /~0\.5/);
  assert.match(fbPicks.html, /~5\.0/);
  assert.match(fbPicks.html, /~3\.0/);

  // 4. Verify real GL27.json carries build-time projection_fallback and zero JS scorer helpers remain.
  const gl27 = JSON.parse(fs.readFileSync(path.join(SITE_DIR, "data", "GL27.json"), "utf8"));
  assert.ok(gl27.projection_fallback, "GL27.json must include build-time projection_fallback");
  assert.equal(gl27.projection_fallback.players.length, 9);
  const appSource = fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8");
  for (const removed of ["parseClosestNumber", "denseTierAwards", "defendingChampionOf", "applyTiebreakClient", "function fallbackProjection("]) {
    assert.ok(!appSource.includes(removed), `site/app.js must not re-implement ${removed}`);
  }
}

// Schedule & Results (Phase 6.4): event states judged at viewing time, and candidates that are
// never shown as results. All data here is synthetic.
async function runSchedulePage() {
  const days = (n) => new Date(Date.now() + n * 86400e3).toISOString();
  const cat = (id, event, extra = {}) => ({ id, name: id, group: "Sports", type: "winner_runnerup", points: [5, 3],
    status: "pending", date: "2027-01-25", result: {}, picks: {}, points_awarded: {}, detail: {}, market: {},
    ...(event ? { event: { date: "2027-01-25", date_status: "confirmed", completes_at: days(30), state: "scheduled",
      checked_at: null, source_url: "https://example.test/dates", ...event } } : {}), ...extra });
  const reported = { winner: "Reported <Winner>", runner_up: ["Second A", "Second B"], score: "31-24",
    source: "Synthetic Scores", source_url: "https://example.test/scores", retrieved_at: days(-1),
    attribution: "Data by Synthetic", corrected: true, needs_ruling: true };
  const season = {
    generated_at: days(-1),
    season: { id: "GL99", year: 2027, status: "planning", picks_close: "2026-12-09T00:00:00-05:00", players: [] },
    players: [], standings_current: [], standings_projected: [], champions: [],
    categories: [
      cat("upcoming-one", {}),
      cat("running-one", { state: "in_progress", checked_at: days(-1) }),
      cat("past-one", { completes_at: days(-2) }),
      cat("reported-one", { state: "final_available", candidate: reported }),
      cat("disputed-one", { state: "disputed" }),
      cat("official-one", { state: "final_available", candidate: reported },
        { status: "final", result: { winner: "Certified Team", runner_up: "Other Team" } }),
      cat("postponed-one", { state: "postponed", completes_at: days(-2) }),
      cat("cancelled-one", {}, { status: "cancelled" }),
      cat("calledoff-one", { state: "cancelled" }),
      cat("undated-one", { date_status: "unconfirmed", completes_at: days(-2), source_url: "https://example.test/none" }),
      cat("moved-one", { date: "2027-06-05", source_url: "javascript:alert(1)" }),
      cat("plain-one", null),
    ],
  };
  const index = { active: "GL99", seasons: [{ id: "GL99", title: "GL99", status: "planning" }], players: {}, history: [] };
  const location = { hash: "#schedule" };
  const elements = { "#season": { options: [], addEventListener() {} }, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": {} };
  const errors = [];
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_state, _title, hash) => { location.hash = hash; } },
    window: { addEventListener() {} },
    document: { addEventListener() {}, querySelector: (s) => elements[s] ?? null, body: { classList: { toggle() {} } } },
    fetch: async (url) => ({ ok: true, json: async () => (url === "data/index.json" ? index : season) }),
    console: { error: (error) => errors.push(error) },
  });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(errors, []);
  return elements["#view"].innerHTML;
}

async function checkScheduleView() {
  const html = await runSchedulePage();
  const item = (name) => html.split("<li>").find((part) => part.includes(`<h3>${name}</h3>`));
  const label = (name) => /<span class="chip [^"]*">([^<]*)</.exec(item(name))[1];
  assert.deepEqual(Object.fromEntries(["upcoming-one", "running-one", "past-one", "reported-one", "disputed-one",
    "official-one", "postponed-one", "cancelled-one", "calledoff-one", "undated-one", "plain-one"].map((n) => [n, label(n)])), {
    "upcoming-one": "Upcoming", "running-one": "In progress", "past-one": "Awaiting certification",
    "reported-one": "Awaiting certification", "disputed-one": "Awaiting certification",
    "official-one": "Official result", "postponed-one": "Postponed", "cancelled-one": "Cancelled",
    "calledoff-one": "Cancellation reported", "undated-one": "Date unconfirmed", "plain-one": "Upcoming",
  });
  const shown = item("reported-one");
  assert.match(shown, /Reported, awaiting Robert's certification[\s\S]*<b>Reported &lt;Winner&gt;<\/b> over Second A, Second B[\s\S]*\(31-24\)/);
  assert.match(shown, /href="https:\/\/example\.test\/scores"[\s\S]*Not official; no points are awarded\.[\s\S]*corrected[\s\S]*Data by Synthetic/);
  // A certified result replaces the report entirely.
  assert.match(item("official-one"), /<b>Certified Team<\/b> over Other Team/);
  assert.doesNotMatch(item("official-one"), /Reported/);
  assert.equal((html.match(/class="reported"/g) || []).length, 1);
  assert.match(item("disputed-one"), /Reports disagree/);
  assert.match(item("running-one"), /Result source checked /);
  assert.doesNotMatch(item("upcoming-one"), /source checked/);
  assert.match(item("undated-one"), /has not announced this date/);
  assert.match(item("undated-one"), /2027 est\./);
  assert.doesNotMatch(item("undated-one"), /Date source/);
  assert.match(item("moved-one"), /<span class="m">Jun<\/span><span class="d">5<\/span>[\s\S]*question sheet says Jan 25, 2027/);
  assert.doesNotMatch(html, /javascript:/);
  assert.doesNotMatch(item("plain-one"), /event-note|Date source/);
  assert.match(html, /A result counts only when Robert certifies it/);

  const css = fs.readFileSync(path.join(SITE_DIR, "style.css"), "utf8");
  for (const state of ["upcoming", "progress", "awaiting", "official", "postponed", "cancelled", "reportedcancel", "unconfirmed"]) {
    assert(css.includes(`.chip.ev-${state}`), `no style for ${state}`);
  }
}

// College pick and result labels (GL27 cfp and march_madness): verify one consistent label
// across By category, By player, Full grid, Market odds breakdown, settled results and candidates.
async function checkCollegePickDisplayLabels() {
  const days = (n) => new Date(Date.now() + n * 86400e3).toISOString();
  const season = {
    generated_at: days(-1),
    season: { id: "GL99", year: 2027, status: "revealed", players: ["p1", "p2"] },
    players: [{ id: "p1", name: "Player One" }, { id: "p2", name: "Player Two" }],
    standings_current: [{ player: "p1", points: 5, rank: 1 }, { player: "p2", points: 0, rank: 2 }],
    standings_projected: [{ player: "p1", points: 5, rank: 1 }, { player: "p2", points: 0, rank: 2 }],
    champions: ["p1"],
    projections_file: "data/GL99-projections.json",
    categories: [
      {
        id: "cfp",
        name: "College Football Playoff",
        group: "Sports",
        type: "winner_runnerup",
        points: [5, 3],
        status: "final",
        date: "2027-01-25",
        picks: { p1: "Georgia", p2: "Miami Hurricanes" },
        points_awarded: { p1: 5, p2: 0 },
        detail: {},
        market: {},
        result: { winner: "Georgia", runner_up: "Miami (FL)" },
        result_meta: { score: "27-20" },
        pick_labels: {
          Georgia: "Georgia Bulldogs",
          "Miami (FL)": "Miami Hurricanes",
          "Miami Hurricanes": "Miami Hurricanes",
        },
      },
      {
        id: "march_madness",
        name: "March Madness",
        group: "Sports",
        type: "winner_runnerup",
        points: [5, 3],
        status: "pending",
        date: "2027-04-05",
        picks: { p1: "Illinois", p2: "Illinois Fighting Illini" },
        points_awarded: { p1: 0, p2: 0 },
        detail: {},
        market: {},
        result: { winner: null, runner_up: null },
        event: {
          date: "2027-04-05",
          date_status: "confirmed",
          completes_at: days(-1),
          state: "final_available",
          checked_at: days(-1),
          source_url: "https://example.test/mm",
          candidate: {
            winner: "Houston",
            runner_up: "Duke",
            source: "Synthetic Scores",
            source_url: "https://example.test/mm",
            retrieved_at: days(-1),
          },
        },
        pick_labels: {
          Duke: "Duke Blue Devils",
          Houston: "Houston Cougars",
          Illinois: "Illinois Fighting Illini",
          "Illinois Fighting Illini": "Illinois Fighting Illini",
        },
      },
    ],
  };
  const projections = {
    season: "GL99",
    generated_at: days(-1),
    oldest_observation: days(-1),
    stale_after: days(2),
    expires_after: days(5),
    unsettled_questions: ["march_madness"],
    covered_questions: ["march_madness"],
    ranked: true,
    warnings: [],
    excluded_questions: [],
    players: [
      {
        player: "p1",
        rank: 1,
        current_points: 5,
        official_points: 5,
        expected_remaining: 1.5,
        projected_total: 6.5,
        covered_questions: 1,
        unsettled_questions: 1,
        oldest_observation: days(-1),
        warnings: [],
        questions: [{ id: "march_madness", state: "full", expected: 1.5, flags: [] }],
      },
      {
        player: "p2",
        rank: 2,
        current_points: 0,
        official_points: 0,
        expected_remaining: 1.5,
        projected_total: 1.5,
        covered_questions: 1,
        unsettled_questions: 1,
        oldest_observation: days(-1),
        warnings: [],
        questions: [{ id: "march_madness", state: "full", expected: 1.5, flags: [] }],
      },
    ],
  };
  const index = { active: "GL99", seasons: [{ id: "GL99", title: "GL99", status: "revealed" }], players: {}, history: [] };
  const location = { hash: "#picks" };
  const sheetBody = { innerHTML: "", querySelector: () => null };
  const elements = {
    "#season": { options: [], addEventListener() {} },
    "#tabs": { children: [] },
    "#sub": {},
    "#foot": {},
    "#view": {},
    "#proj-sheet-body": sheetBody,
  };
  const clickListeners = [];
  const hashListeners = [];
  const errors = [];
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_state, _title, nextHash) => { location.hash = nextHash; } },
    window: { addEventListener: (event, fn) => { if (event === "hashchange") hashListeners.push(fn); }, scrollTo() {} },
    document: {
      addEventListener: (type, fn) => { if (type === "click") clickListeners.push(fn); },
      querySelector: (s) => elements[s] ?? null,
      querySelectorAll: () => [],
      body: { classList: { toggle() {} } },
    },
    fetch: async (url) => ({
      ok: true,
      json: async () => structuredClone(url === "data/index.json" ? index : url === "data/GL99.json" ? season : projections),
    }),
    console: { error: (error) => errors.push(error) },
  });
  for (let i = 0; i < 4; i += 1) await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(errors, []);

  const click = async (dataset) => {
    const target = { dataset, closest: () => target, hasAttribute: () => false };
    for (const fn of clickListeners) await fn({ target, preventDefault() {} });
  };

  // By category: picks and final result use mascot labels
  assert.match(elements["#view"].innerHTML, /<b>Georgia Bulldogs<\/b> over Miami Hurricanes \(27-20\)/);
  assert.match(elements["#view"].innerHTML, /<span class="pick">Georgia Bulldogs<\/span>/);
  assert.match(elements["#view"].innerHTML, /<span class="pick">Miami Hurricanes<\/span>/);
  assert.equal((elements["#view"].innerHTML.match(/<span class="pick">Illinois Fighting Illini<\/span>/g) || []).length, 2);
  assert.doesNotMatch(elements["#view"].innerHTML, /Miami \(FL\)/);

  // By player: pick and result subtitle use mascot labels
  await click({ pv: "player" });
  assert.match(elements["#view"].innerHTML, /<span class="pick">Georgia Bulldogs<span class="sub2">result: Georgia Bulldogs over Miami Hurricanes \(27-20\)<\/span><\/span>/);
  assert.match(elements["#view"].innerHTML, /<span class="pick">Illinois Fighting Illini<\/span>/);

  // Full grid: cells and Result column use mascot labels
  await click({ pv: "grid" });
  assert.match(elements["#view"].innerHTML, /<td class="hit">Georgia Bulldogs/);
  assert.match(elements["#view"].innerHTML, /<td class="">Miami Hurricanes<\/td>/);
  assert.match(elements["#view"].innerHTML, /<b>Georgia Bulldogs<\/b> over Miami Hurricanes \(27-20\)/);
  assert.equal((elements["#view"].innerHTML.match(/<td class="">Illinois Fighting Illini /g) || []).length, 2);

  // Market odds sheet breakdown uses mascot labels
  await click({ sheetPlayer: "p1" });
  assert.match(sheetBody.innerHTML, /<span class="pick">Illinois Fighting Illini<span class="sub2">Market odds<\/span><\/span>/);

  // Schedule & Results: certified result and reported candidate result both use mascot labels
  location.hash = "#schedule";
  for (const fn of hashListeners) await fn();
  assert.match(elements["#view"].innerHTML, /<b>Georgia Bulldogs<\/b> over Miami Hurricanes \(27-20\)/);
  assert.match(elements["#view"].innerHTML, /<b>Houston Cougars<\/b> over Duke Blue Devils/);
}

// #17: the section bar is plain navigation, not a half-built tablist. Buttons persist across renders
// (so keyboard focus stays put), exactly one carries aria-current="page", and each view opens with a
// heading naming the section. Uses the real built data.
async function checkSectionNavigation() {
  const location = { hash: "" };
  const buttons = [];
  const tabsEl = {
    children: buttons,
    querySelectorAll: () => buttons,
    set innerHTML(html) {
      this.html = html;
      buttons.length = 0;
      for (const [tag, attrs] of html.matchAll(/<button ([^>]*)>/g)) {
        const map = Object.fromEntries([...attrs.matchAll(/([\w-]+)="([^"]*)"/g)].map((m) => [m[1], m[2]]));
        buttons.push({ tag, attrs: map, dataset: { tab: map["data-tab"] },
          setAttribute(name, value) { this.attrs[name] = String(value); },
          removeAttribute(name) { delete this.attrs[name]; } });
      }
    },
    get innerHTML() { return this.html; },
  };
  const elements = { "#season": { options: [], addEventListener() {} }, "#tabs": tabsEl, "#sub": {}, "#foot": {}, "#view": {} };
  const docListeners = {};
  const errors = [];
  const document = {
    title: "Gentlemen's Lunch",
    addEventListener: (event, listener) => { docListeners[event] = listener; },
    querySelector: (selector) => elements[selector] ?? null,
    body: { classList: { toggle() {} } },
  };
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location, document,
    history: { replaceState: (_state, _title, hash) => { location.hash = hash; } },
    window: { addEventListener() {}, scrollTo() {}, confirm: () => true },
    fetch: async (url) => {
      const data = JSON.parse(fs.readFileSync(path.join(SITE_DIR, url), "utf8"));
      return { ok: true, json: async () => data };
    },
    console: { error: (error) => errors.push(error) },
  });
  for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(errors, []);

  assert.doesNotMatch(tabsEl.innerHTML, /role="tab"|aria-selected/, "no tab roles without tab keyboard behaviour");
  assert.equal(buttons.length, 6);
  for (const b of buttons) assert.equal(b.attrs.type, "button");
  const current = () => buttons.filter((b) => b.attrs["aria-current"] === "page").map((b) => b.dataset.tab);
  assert.deepEqual(current(), ["standings"]);
  const heading = /^<h2 class="visually-hidden" id="section-heading">Standings<\/h2>/;
  assert.match(elements["#view"].innerHTML, heading);
  assert.equal(document.title, "Standings · Gentlemen's Lunch");

  const htmlSrc = fs.readFileSync(path.join(SITE_DIR, "index.html"), "utf8");
  assert.doesNotMatch(htmlSrc, /role="tablist"/);
  assert.match(htmlSrc, /<main [^>]*aria-labelledby="section-heading"/);

  const firstButtons = [...buttons];
  for (const [tab, label] of [["markets", "Markets"], ["rules", "Background &amp; Rules"], ["schedule", "Schedule &amp; Results"]]) {
    const target = buttons.find((b) => b.dataset.tab === tab);
    target.closest = () => target;
    target.hasAttribute = () => false;
    await docListeners.click({ target, preventDefault() {} });
    assert.deepEqual(current(), [tab]);
    assert.deepEqual(buttons, firstButtons, "buttons are updated in place, so focus stays on the activated one");
    assert.match(elements["#view"].innerHTML, new RegExp(`^<h2 class="visually-hidden" id="section-heading">${label}</h2>`));
    assert.equal(document.title, `${label.replace("&amp;", "&")} · Gentlemen's Lunch`);
  }
  const css = fs.readFileSync(path.join(SITE_DIR, "style.css"), "utf8");
  assert.match(css, /\.tab\[aria-current="page"\]/);
  assert.doesNotMatch(css, /\.tab\[aria-selected/);
}

// #102: Background & Rules follows the selected season (tie rule and settlement rules).
async function checkHistoricalSeasonRules() {
  const location = { hash: "#rules" };
  const seasonListeners = {};
  const season = { options: [], addEventListener: (event, fn) => { seasonListeners[event] = fn; } };
  const elements = { "#season": season, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": {} };
  const listeners = {};
  const errors = [];
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_s, _t, hash) => { location.hash = hash; } },
    window: { addEventListener: (event, fn) => { listeners[event] = fn; }, scrollTo() {}, confirm: () => true },
    document: {
      title: "Gentlemen's Lunch",
      addEventListener() {},
      querySelector: (sel) => elements[sel] ?? null,
      body: { classList: { toggle() {} } },
    },
    fetch: async (url) => ({ ok: true, json: async () => JSON.parse(fs.readFileSync(path.join(SITE_DIR, url), "utf8")) }),
    console: { error: (err) => errors.push(err) },
  });
  const settle = async () => { for (let i = 0; i < 6; i += 1) await new Promise((r) => setImmediate(r)); };
  const choose = async (id) => { season.value = id; await seasonListeners.change({ target: season }); await settle(); };
  await settle();
  assert.deepEqual(errors, []);

  // GL27: standing split-pot tie rule and GL27 per-category settlement table.
  const gl27Html = elements["#view"].innerHTML;
  assert.match(gl27Html, /How each GL27 category settles/);
  assert.match(gl27Html, /split the pot evenly/);
  assert.match(gl27Html, /MLB Opening Day/);

  // GL26: defending-champion tie rule and GL26 settlement note — never GL27's category table.
  await choose("GL26");
  const gl26Html = elements["#view"].innerHTML;
  assert.doesNotMatch(gl26Html, /How each GL27 category settles/, "GL26 rules must not show GL27 category settlement table");
  assert.doesNotMatch(gl26Html, /<table class="settle">|SpaceX \(SPCX\)|Anthropic \(ANT\)/, "GL26 rules must not list GL27 settlement table rows");
  assert.match(gl26Html, /GL26 settlement notes/);
  assert.match(gl26Html, /11:59 pm ET/, "GL26 rules must show the 2026-11-28 Bitcoin settlement ruling");
  assert.match(gl26Html, /Bob and Pablo tied at 45/, "GL26 rules must show the 2026-11-28 tiebreak ruling");
  assert.match(gl26Html, /In GL26:.*defending champion/i);

  // Earlier historical seasons (GL25, GL17): no GL27 category table; GL17 shows archive scoring rule.
  await choose("GL25");
  const gl25Html = elements["#view"].innerHTML;
  assert.doesNotMatch(gl25Html, /How each GL27 category settles/);
  assert.match(gl25Html, /GL25 settlement notes/);
  assert.match(gl25Html, /GL25 finished without a first-place tie/);

  await choose("GL17");
  const gl17Html = elements["#view"].innerHTML;
  assert.doesNotMatch(gl17Html, /How each GL27 category settles/);
  assert.match(gl17Html, /GL17 settlement notes/);
  assert.match(gl17Html, /Standard competition ranking/);

  // Switching back to GL27 restores GL27's tie rule and settlement table.
  await choose("GL27");
  assert.match(elements["#view"].innerHTML, /How each GL27 category settles/);
  assert.match(elements["#view"].innerHTML, /split the pot evenly/);
}

// #102 / #19: switching to GL26 and clicking Standings right away while GL26 is still fetching
// must never render GL27's projected standings under the GL26 selection/header.
async function checkSeasonSwitchStandingsRace() {
  const location = { hash: "#rules" };
  const seasonListeners = {};
  const season = { options: [], addEventListener: (event, fn) => { seasonListeners[event] = fn; } };
  const elements = { "#season": season, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": {} };
  const docListeners = {};
  const errors = [];
  const held = {};
  const document = {
    title: "Gentlemen's Lunch",
    addEventListener: (event, fn) => { docListeners[event] = fn; },
    querySelector: (sel) => elements[sel] ?? null,
    body: { classList: { toggle() {} } },
  };
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location,
    history: { replaceState: (_s, _t, hash) => { location.hash = hash; } },
    window: { addEventListener() {}, scrollTo() {}, confirm: () => true },
    document,
    fetch: async (url) => {
      if (held[url]) await held[url].promise;
      const data = JSON.parse(fs.readFileSync(path.join(SITE_DIR, url), "utf8"));
      return { ok: true, json: async () => data };
    },
    console: { error: (err) => errors.push(err) },
  });
  const settle = async () => { for (let i = 0; i < 6; i += 1) await new Promise((r) => setImmediate(r)); };
  const click = (dataset) => {
    const target = {
      dataset,
      hasAttribute: (name) => name.replace(/^data-/, "").replace(/-(\w)/g, (_m, c) => c.toUpperCase()) in dataset,
      closest: () => target,
    };
    return docListeners.click({ target, preventDefault() {} });
  };
  await settle();
  assert.deepEqual(errors, []);
  assert.equal(season.value, "GL27");
  assert.match(elements["#sub"].textContent, /^2027 season/);

  // Hold data/GL26.json so the fetch stays in flight when Standings is clicked immediately.
  let releaseGl26;
  held["data/GL26.json"] = { promise: new Promise((resolve) => { releaseGl26 = resolve; }) };
  season.value = "GL26";
  const switching = seasonListeners.change({ target: season });
  await click({ tab: "standings" });

  // While GL26 is loading, the view must NOT show GL27's projected standings or 2027 subtitle.
  assert.equal(season.value, "GL26");
  assert.equal(location.hash, "#standings/GL26");
  assert.doesNotMatch(elements["#sub"].textContent, /2027/, "subtitle must not show GL27 while loading GL26");
  assert.doesNotMatch(elements["#view"].innerHTML, /Leading \(projected\)|Locked in|Projected/, "must not render stale GL27 projected standings under GL26");
  assert.match(elements["#view"].innerHTML, /Loading GL26/);

  // Once GL26 arrives, Standings renders GL26's final standings cleanly.
  releaseGl26();
  await switching;
  await settle();
  assert.equal(season.value, "GL26");
  assert.equal(location.hash, "#standings/GL26");
  assert.match(elements["#sub"].textContent, /^2026 season/);
  assert.match(elements["#view"].innerHTML, /Champion/);
  assert.match(elements["#view"].innerHTML, /Bob/);
  assert.doesNotMatch(elements["#view"].innerHTML, /Leading \(projected\)|Locked in/);
  assert.deepEqual(errors, []);

  // Reverse-order multi-fetch race: GL27 advertises projections_file that resolves slowly;
  // switching to GL26 and clicking Standings before projections return must keep GL26 intact.
  const location2 = { hash: "#rules" };
  const seasonListeners2 = {};
  const season2 = { options: [], addEventListener: (event, fn) => { seasonListeners2[event] = fn; } };
  const elements2 = { "#season": season2, "#tabs": { children: [] }, "#sub": {}, "#foot": {}, "#view": {} };
  const docListeners2 = {};
  const errors2 = [];
  let releaseProj;
  const projHeld = new Promise((resolve) => { releaseProj = resolve; });
  vm.runInNewContext(fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8"), {
    location: location2,
    history: { replaceState: (_s, _t, hash) => { location2.hash = hash; } },
    window: { addEventListener() {}, scrollTo() {}, confirm: () => true },
    document: {
      title: "Gentlemen's Lunch",
      addEventListener: (event, fn) => { docListeners2[event] = fn; },
      querySelector: (sel) => elements2[sel] ?? null,
      body: { classList: { toggle() {} } },
    },
    fetch: async (url) => {
      if (url === "data/GL27-projections.json") {
        await projHeld;
        return {
          ok: true,
          json: async () => ({
            season: "GL27",
            ranked: true,
            covered_questions: ["cfp"],
            unsettled_questions: ["cfp"],
            players: [{ player: "jose", actual: 0, expected_remaining: 41, projected_total: 41, projected_rounded: 41, rank: 1, questions: [] }],
          }),
        };
      }
      const data = JSON.parse(fs.readFileSync(path.join(SITE_DIR, url), "utf8"));
      if (url === "data/GL27.json") data.projections_file = "data/GL27-projections.json";
      return { ok: true, json: async () => data };
    },
    console: { error: (err) => errors2.push(err) },
  });
  await settle();
  // GL27 is still waiting on GL27-projections.json; switch to GL26 and click Standings right away.
  season2.value = "GL26";
  await seasonListeners2.change({ target: season2 });
  const target2 = { dataset: { tab: "standings" }, hasAttribute: () => false, closest: () => target2 };
  await docListeners2.click({ target: target2, preventDefault() {} });
  await settle();
  // Now let the obsolete GL27 projections request finish late.
  releaseProj();
  await settle();
  assert.equal(season2.value, "GL26");
  assert.equal(location2.hash, "#standings/GL26");
  assert.match(elements2["#sub"].textContent, /^2026 season/);
  assert.match(elements2["#view"].innerHTML, /Champion/);
  assert.match(elements2["#view"].innerHTML, /Bob/);
  assert.doesNotMatch(elements2["#view"].innerHTML, /Leading \(projected\)|Locked in|Market odds/);
  assert.deepEqual(errors2, []);
}

async function main() {
  await checkScheduleView();
  await checkCollegePickDisplayLabels();
  await checkProjectionsView();
  await checkMarketsFreshness();
  await checkHistoricalNavigation();
  await checkSeasonLoadFailure();
  await checkHistoricalSeasonRules();
  await checkSeasonSwitchStandingsRace();
  await checkActiveRevealedSeason();
  await checkSectionNavigation();
  await checkPicksRequireInvitation();
  // 1. Verify production runtime config points to the authorized HTTPS API custom domain.
  const cfgSrc = fs.readFileSync(path.join(SITE_DIR, "config.js"), "utf8");
  const cfgSandbox = { window: {} };
  vm.runInNewContext(cfgSrc, cfgSandbox);
  assert.equal(cfgSandbox.window.GL_CONFIG.apiBaseUrl, "https://api.molinagentlemen.us");
  assert.deepEqual([...cfgSandbox.window.GL_CONFIG.nativeSubmissionSeasons], ["GL27"]);

  // 2. Verify resolveApiBaseUrl origin lockdown (?api= allowed ONLY on loopback or RFC-1918 private LAN).
  const nullConfig = { apiBaseUrl: null, nativeSubmissionSeasons: ["GL27"] };
  assert.equal(subApi.isPrivateLanIpv4("10.0.0.5"), true);
  assert.equal(subApi.isPrivateLanIpv4("172.16.0.1"), true);
  assert.equal(subApi.isPrivateLanIpv4("172.31.255.254"), true);
  assert.equal(subApi.isPrivateLanIpv4("192.168.0.56"), true);
  assert.equal(subApi.isPrivateLanIpv4("172.15.0.1"), false);
  assert.equal(subApi.isPrivateLanIpv4("172.32.0.1"), false);
  assert.equal(subApi.isPrivateLanIpv4("100.64.0.1"), false);
  assert.equal(subApi.isPrivateLanIpv4("169.254.1.1"), false);
  assert.equal(subApi.isPrivateLanIpv4("8.8.8.8"), false);
  assert.equal(subApi.isPrivateLanIpv4("127.0.0.1"), false);
  assert.equal(subApi.isPrivateLanIpv4("molinagentlemen.us"), false);

  assert.equal(
    subApi.resolveApiBaseUrl(cfgSandbox.window.GL_CONFIG, {
      hostname: "molinagentlemen.us",
      search: "?api=http://127.0.0.1:8787",
    }),
    "https://api.molinagentlemen.us",
  );
  assert.equal(
    subApi.resolveApiBaseUrl(cfgSandbox.window.GL_CONFIG, {
      hostname: "molinagentlemen.us",
      search: "?api=http://192.168.0.56:8788",
    }),
    "https://api.molinagentlemen.us",
  );
  assert.equal(
    subApi.resolveApiBaseUrl(nullConfig, {
      hostname: "molinagentlemen.us",
      search: "?api=http://127.0.0.1:8787",
    }),
    null,
  );
  assert.equal(
    subApi.resolveApiBaseUrl(cfgSandbox.window.GL_CONFIG, {
      hostname: "127.0.0.1",
      search: "?api=http://127.0.0.1:8787/",
    }),
    "http://127.0.0.1:8787",
  );
  assert.equal(
    subApi.resolveApiBaseUrl(cfgSandbox.window.GL_CONFIG, {
      hostname: "192.168.0.56",
      search: "?api=http://192.168.0.56:8788/",
    }),
    "http://192.168.0.56:8788",
  );
  assert.equal(
    subApi.resolveApiBaseUrl(cfgSandbox.window.GL_CONFIG, {
      hostname: "10.0.1.15",
      search: "?api=http://10.0.1.15:8788",
    }),
    "http://10.0.1.15:8788",
  );
  assert.equal(
    subApi.resolveApiBaseUrl(nullConfig, {
      hostname: "192.168.0.56",
      search: "?api=http://100.121.42.3:8788",
    }),
    null,
  );
  assert.equal(
    subApi.resolveApiBaseUrl(nullConfig, {
      hostname: "192.168.0.56",
      search: "?api=https://evil.example",
    }),
    null,
  );
  assert.equal(
    subApi.resolveApiBaseUrl(nullConfig, {
      hostname: "localhost",
      search: "?api=http://evil.example:8787",
    }),
    null,
  );
  assert.equal(
    subApi.resolveApiBaseUrl(
      { apiBaseUrl: "https://api.molinagentlemen.us/" },
      { hostname: "molinagentlemen.us", search: "" },
    ),
    "https://api.molinagentlemen.us",
  );

  // 3. Verify ET cutoff formatting for both 23:59:00-05:00 and exclusive midnight 00:00:00-05:00.
  assert.equal(
    subApi.formatCutoffDisplayET("2026-12-04T23:59:00-05:00"),
    "Fri, Dec 4, 2026 at 11:59 pm ET",
  );
  assert.equal(
    subApi.formatCutoffDisplayET("2026-12-05T04:59:00.000Z"),
    "Fri, Dec 4, 2026 at 11:59 pm ET",
  );
  assert.equal(
    subApi.formatCutoffDisplayET("2026-12-05T05:00:00.000Z"),
    "Fri, Dec 4, 2026 at 11:59 pm ET",
  );

  // 4. Load real GL27 competition questions and test every question type cleanly.
  const gl27Season = JSON.parse(
    fs.readFileSync(path.join(REPO_ROOT, "seasons/GL27/season.json"), "utf8"),
  );
  assert.equal(gl27Season.players.length, 9);
  assert(gl27Season.players.includes("mike"));
  assert.equal(gl27Season.categories.length, 23);

  const apiQuestions = gl27Season.categories.map((c, idx) => ({
    questionId: c.id,
    prompt: c.question,
    questionType: c.type,
    config: {
      name: c.name,
      group: c.group,
      ...(c.choices ? { choices: c.choices } : {}),
      ...(c.unit ? { unit: c.unit } : {}),
      ...(c.items ? { items: c.items } : {}),
      points: c.points,
      settles: c.settles,
      ...(c.reference !== undefined ? { reference: c.reference } : {}),
      ...(c.reference_text ? { referenceText: c.reference_text } : {}),
      ...(c.date ? { date: c.date } : {}),
    },
    acceptingSubmissions: true,
    sortOrder: idx + 1,
  }));

  const sampleValidAnswers = {
    cfp: "Ohio State",
    super_bowl: "Buffalo Bills",
    sb_coin_flip: "Heads",
    march_madness: "Duke",
    masters: "Scottie Scheffler",
    ucl: "Arsenal",
    stanley_cup: "Colorado Avalanche",
    nba: "Oklahoma City Thunder",
    wimbledon: "Carlos Alcaraz",
    ryder_cup: "USA",
    world_series: "Los Angeles Dodgers",
    sp500: "6,250.5",
    gold: "$2,950",
    oil: "71.25",
    bitcoin: "$115,000",
    aapl: "255",
    spcx: "420",
    ant: "195",
    nvda: "165",
    mag7: ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"],
    fed_rate: "4.25%",
    mlb_opening: "2027-03-25",
    scotus: "No",
  };
  const validAnswers23 = Object.fromEntries(
    apiQuestions.map((q) => [q.questionId, sampleValidAnswers[q.questionId]]),
  );

  // Verify rate unit NEVER divides by 100
  const fedQ = apiQuestions.find((q) => q.questionId === "fed_rate");
  assert(fedQ);
  const fedParsed = subApi.parseAndValidateAnswer(fedQ, "4.25%");
  assert.equal(fedParsed.status, "valid");
  assert.deepEqual(fedParsed.answer, { kind: "number", value: 4.25 });

  for (const invalid of ["4,25%", "4 25", "1e3", "4$25", "2.3.4", "$4.25", "1,00"]) {
    assert.equal(subApi.parseAndValidateAnswer(fedQ, invalid).status, "invalid");
  }
  assert.equal(subApi.parseAndValidateAnswer(fedQ, "-0.25").answer.value, -0.25);
  for (const [unit, raw, display, editing, numeric] of [
    ["usd", "2950", "$2,950.00", "2950", 2950],
    ["usd", "-0.25", "-$0.25", "-0.25", -0.25],
    ["usd", "$1,234.123456789", "$1,234.123456789", "1234.123456789", 1234.123456789],
    ["index", "6250.5", "6,250.5", "6250.5", 6250.5],
    ["rate", "4.25%", "4.25%", "4.25", 4.25],
  ]) {
    assert.equal(subApi.formatNumericEntry(unit, raw), display);
    assert.equal(subApi.formatNumericEntry(unit, display, true), editing);
    assert.equal(subApi.parseAndValidateAnswer({ type: "closest", unit }, display).answer.value, numeric);
  }
  for (const [raw, display] of [["-80", "-$80.00"], ["3456.5", "$3,456.50"]]) {
    assert.equal(subApi.parseAndValidateAnswer({ type: "closest", unit: "usd" }, raw).display, display);
  }
  assert.equal(subApi.formatNumericEntry("index", "1e3"), "1e3");

  // Verify S&P 500 currency presentation preserves exact numeric value and index unit
  const sp500Q = apiQuestions.find((q) => q.questionId === "sp500");
  assert(sp500Q);
  assert.equal(subApi.resolveNumericDisplayUnit(sp500Q), "usd");
  for (const [raw, expectedVal, expectedDisplay] of [
    ["6500", 6500, "$6,500.00"],
    ["$6,500.00", 6500, "$6,500.00"],
    ["6250.5", 6250.5, "$6,250.50"],
  ]) {
    const parsedSp = subApi.parseAndValidateAnswer(sp500Q, raw);
    assert.equal(parsedSp.status, "valid");
    assert.deepEqual(parsedSp.answer, { kind: "number", value: expectedVal });
    assert.equal(parsedSp.display, expectedDisplay);
  }

  const options = JSON.parse(fs.readFileSync(path.join(SITE_DIR, "data/GL27-inputs.json"), "utf8"));
  for (const [id, count] of Object.entries({ cfp: 138, march_madness: 365, ucl: 36 })) {
    assert.equal(new Set(options[id].options).size, count);
  }
  assert(options.cfp.options.includes("Ohio State"));
  assert(options.march_madness.options.includes("Mount St. Mary's"));
  assert(options.ucl.options.includes("Paris Saint-Germain"));

  const nicknames = options.collegeTeamNicknames;
  const displayOverrides = options.collegeTeamDisplayOverrides;
  assert.deepEqual(new Set(Object.keys(nicknames)), new Set([...options.cfp.options, ...options.march_madness.options]));
  assert(Object.values(nicknames).every((name) => typeof name === "string" && name.trim().length > 0));
  assert.equal(displayOverrides["Miami (FL)"], "Miami Hurricanes");
  for (const [id, school, nickname, expectedDisplay] of [
    ["cfp", "Ohio State", "Buckeyes", "Ohio State Buckeyes"],
    ["cfp", "Georgia", "Bulldogs", "Georgia Bulldogs"],
    ["march_madness", "Duke", "Blue Devils", "Duke Blue Devils"],
    ["march_madness", "North Carolina", "Tar Heels", "North Carolina Tar Heels"],
    ["march_madness", "Miami (OH)", "RedHawks", "Miami (OH) RedHawks"],
    ["cfp", "Miami (FL)", "Hurricanes", "Miami Hurricanes"],
    ["march_madness", "Miami (FL)", "Hurricanes", "Miami Hurricanes"],
  ]) {
    assert.equal(subApi.teamDisplayName(id, school, nicknames, displayOverrides), expectedDisplay);
    assert(subApi.teamMatchesSearch(school, options.teamAliases[school] || [], nickname, nicknames[school]));
    const question = apiQuestions.find((q) => q.questionId === id);
    assert.deepEqual(subApi.parseAndValidateAnswer(question, school).answer, { kind: "text", value: school });
  }
  assert(subApi.teamMatchesSearch("North Carolina", options.teamAliases["North Carolina"], "UNC tar heels", nicknames["North Carolina"]));
  assert(!subApi.teamMatchesSearch("Miami (FL)", [], "redhawks", nicknames["Miami (FL)"]));
  assert.equal(subApi.teamDisplayName("cfp", "Another school", nicknames, displayOverrides), "Another school");
  assert.equal(subApi.teamDisplayName("ucl", "Duke", nicknames, displayOverrides), "Duke");
  assert.equal(subApi.teamDisplayName("ucl", "Miami (FL)", nicknames, displayOverrides), "Miami (FL)");

  // Verify Masters (OWGR) and Wimbledon (ATP) Top 40 ranked player selectors & metadata
  for (const id of ["masters", "wimbledon"]) {
    const cfg = options[id];
    assert.equal(cfg.kind, "player");
    assert.equal(cfg.ranked, true);
    assert.equal(cfg.writeIn, true);
    assert(typeof cfg.source === "string" && cfg.source.length > 0);
    assert(typeof cfg.observed === "string" && /^\d{4}-\d{2}-\d{2}$/.test(cfg.observed));
    assert.equal(cfg.options.length, 40);
    assert.equal(new Set(cfg.options.map((o) => o.name)).size, 40);
    assert.deepEqual(
      cfg.options.map((o) => o.rank),
      Array.from({ length: 40 }, (_, i) => i + 1),
    );
  }
  assert.equal(options.sp500.displayUnit, "usd");
  for (const q of apiQuestions) {
    const d = options.questionDetails[q.questionId];
    assert(d && d.settlement && d.officialSource, `Missing structured details for ${q.questionId}`);
  }

  for (const [name, query] of [
    ["North Carolina", "UNC"], ["Southern California", "USC"], ["UConn", "Connecticut"],
    ["Fla. Atlantic", "Florida Atlantic"], ["Saint Mary's (CA)", "St Mary"],
    ["Manchester City", "man city"], ["Los Angeles Lakers", "la lakers"], ["Paris Saint-Germain", "PSG"],
    ["Scottie Scheffler", "Scheffler"], ["Scottie Scheffler", "scottie"],
    ["Ludvig Aberg", "Åberg"], ["Carlos Alcaraz", "Alcaraz"], ["Jiri Lehecka", "Jiří"],
  ]) {
    assert(subApi.teamMatchesSearch(name, options.teamAliases[name] || [], query));
  }
  assert(!subApi.teamMatchesSearch("Manchester City", ["Man City"], "man united"));

  const rankItems = apiQuestions.find((question) => question.questionId === "mag7").config.items;
  const marketCaps = { AAPL: 4e12, NVDA: 3e12, TSLA: NaN };
  const suggested = subApi.rankingStarter(rankItems, marketCaps);
  assert.deepEqual(suggested, ["AAPL", "NVDA", "AMZN", "GOOG", "META", "MSFT", "TSLA"]);
  const savedRanking = [...suggested].reverse();
  assert.deepEqual(subApi.rankingStarter(rankItems, marketCaps, savedRanking), savedRanking);
  assert.deepEqual(subApi.rankingStarter(rankItems, marketCaps, Array(7).fill("TSLA")), suggested);
  assert.equal(subApi.evaluateSheetState(apiQuestions, {}, "revise").validCount, 0);

  // Verify full sheet complete vs incomplete detection
  const evalFull = subApi.evaluateSheetState(apiQuestions, validAnswers23, "full");
  assert.equal(evalFull.canReview, true, `Incomplete IDs: ${evalFull.incompleteIds}, Invalid: ${evalFull.invalidIds}`);
  assert.equal(evalFull.validCount, 23);
  assert.equal(evalFull.incompleteIds.length, 0);

  const partialAnswers = { ...validAnswers23 };
  delete partialAnswers.masters;
  const evalIncomplete = subApi.evaluateSheetState(apiQuestions, partialAnswers, "full");
  assert.equal(evalIncomplete.canReview, false);
  assert.deepEqual(evalIncomplete.incompleteIds, ["masters"]);

  // Verify revise mode omits blanks cleanly and permits partial submission
  const evalRevise = subApi.evaluateSheetState(apiQuestions, { sp500: "6400" }, "revise");
  assert.equal(evalRevise.canReview, true);
  assert.equal(evalRevise.readyEntries.length, 1);
  assert.equal(evalRevise.omittedCount, 22);

  // Verify invalid inputs caught client-side cleanly
  assert.equal(
    subApi.parseAndValidateAnswer(
      apiQuestions.find((q) => q.questionId === "mlb_opening"),
      "2027-02-30",
    ).status,
    "invalid",
  );
  assert.equal(
    subApi.parseAndValidateAnswer(
      apiQuestions.find((q) => q.questionId === "mag7"),
      ["NVDA", "NVDA", "MSFT", "GOOG", "AMZN", "META", "TSLA"],
    ).status,
    "invalid",
  );
  assert.equal(
    subApi.parseAndValidateAnswer(
      apiQuestions.find((q) => q.questionId === "super_bowl"),
      "Not A Real NFL Team",
    ).status,
    "invalid",
  );
  assert.equal(
    subApi.parseAndValidateAnswer(
      apiQuestions.find((q) => q.questionId === "cfp"),
      "player@example.com",
    ).status,
    "invalid",
  );

  // 5. Verify idempotency signature and request endpoint routing
  const sig1 = subApi.payloadSignature({
    competitionId: "GL27",
    participantId: "mike",
    mode: "revise",
    entries: evalRevise.readyEntries,
  });
  const sig2 = subApi.payloadSignature({
    competitionId: "GL27",
    participantId: "mike",
    mode: "revise",
    entries: evalRevise.readyEntries,
  });
  assert.equal(sig1, sig2);

  const singleReq = subApi.buildSubmissionRequest({
    apiBaseUrl: "http://127.0.0.1:8787/",
    competitionId: "GL27",
    participantId: "mike",
    mode: "revise",
    entries: evalRevise.readyEntries,
    idempotencyKey: "k-single-1",
  });
  assert.equal(singleReq.url, "http://127.0.0.1:8787/api/competitions/GL27/predictions");
  assert.equal(singleReq.headers["Idempotency-Key"], "k-single-1");
  assert.equal(singleReq.body.idempotencyKey, "k-single-1");

  const batchReq = subApi.buildSubmissionRequest({
    apiBaseUrl: "http://127.0.0.1:8787",
    competitionId: "GL27",
    participantId: "mike",
    mode: "full",
    entries: evalFull.readyEntries,
    idempotencyKey: "k-batch-1",
  });
  assert.equal(batchReq.url, "http://127.0.0.1:8787/api/competitions/GL27/submissions");
  assert.equal(batchReq.body.submissions.length, 23);

  // 6. Verify friendly error mappings
  assert(subApi.friendlyErrorMessage(409, "DEADLINE_PASSED").toLowerCase().includes("deadline"));
  assert(subApi.friendlyErrorMessage(429, "RAPID_DUPLICATE_SUBMISSION").toLowerCase().includes("wait"));
  assert(subApi.friendlyErrorMessage(0, "NETWORK_ERROR").toLowerCase().includes("retry"));

  // 7. Static security audit of frontend scripts and script load order in index.html
  const appSrc = fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8");
  const subSrc = fs.readFileSync(path.join(SITE_DIR, "submissions.js"), "utf8");
  const htmlSrc = fs.readFileSync(path.join(SITE_DIR, "index.html"), "utf8");
  assert(!/localStorage|sessionStorage/.test(appSrc), "app.js must not use Web Storage for picks");
  assert(!/localStorage|sessionStorage/.test(subSrc), "submissions.js must not use Web Storage");
  assert(!/\/predictions\b/.test(appSrc), "app.js must never call /predictions GET pre-reveal");
  const idxCfg = htmlSrc.search(/<script src="config\.js(?:\?[^"]*)?">/);
  const idxSub = htmlSrc.search(/<script src="submissions\.js(?:\?[^"]*)?">/);
  const idxApp = htmlSrc.search(/<script src="app\.js(?:\?[^"]*)?">/);
  assert(idxCfg !== -1 && idxSub > idxCfg && idxApp > idxSub, "index.html script order invalid");

  process.stdout.write(
    `${JSON.stringify(
      {
        ok: true,
        checks: [
          "config-default-null",
          "origin-api-override-lockdown",
          "et-cutoff-display",
          "gl27-23-question-validation",
          "full-vs-revise-evaluation",
          "idempotency-routing",
          "error-mapping",
          "privacy-and-script-order",
          "historical-navigation",
          "season-load-failure",
          "historical-season-rules",
          "season-switch-standings-race",
          "active-revealed-season",
          "picks-require-invitation",
          "markets-freshness",
          "projections-view",
          "schedule-view",
          "college-pick-display-labels",
          "section-navigation",
        ],
      },
      null,
      2,
    )}\n`,
  );
}

await main();
