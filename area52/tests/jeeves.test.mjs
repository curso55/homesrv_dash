import { test } from "node:test";
import assert from "node:assert/strict";
import { jeevesView, when } from "../frontend/jeeves.js";

const NOW = Date.parse("2026-12-27T20:00:00Z");
const S = NOW / 1000;
const checks = (more) => ({ ts: S - 60, late: false, stood_down: false, open: [], closed: [], repairs: { ok: 0, failed: 0 },
  calls: { used: 6, cap: 60, keep: 24 }, ...more });
const view = (j, updated = new Date(NOW).toISOString()) => jeevesView({ status: "up", interval: 15, updated, reason: "",
  jeeves: { online: true, seen: S, started: S - 3700, doing: [], waiting: [], checks: checks(), host: null, ...j } }, NOW);

test("idle", () => {
  const v = view({});
  assert.deepEqual([v.head.word, v.head.sub, v.now.word], ["Online", "listening in Discord, up 1h 1m", "Idle"]);
  assert.deepEqual(v.tiles.map((t) => t.value), ["1m ago", "0", "0", "54 of 60"]);
  assert.equal(v.tiles[3].pct, 90);
});

test("busy: activity, request first, problems counted without watch jobs", () => {
  const v = view({ doing: [{ kind: "alert", about: "sonarr is down.", since: S - 14 }, { kind: "question", about: "", since: S }],
    waiting: [{ what: "Restart caddy", at: S, until: S + 660 }],
    checks: checks({ open: [{ kind: "watching", what: "w", at: S }, { kind: "repairing", what: "sonarr is down.", at: null }] }) });
  assert.deepEqual([v.now.word, v.now.sub], ["Looking into an alert", "sonarr is down, started 14s ago, 1 more at the same time"]);
  assert.deepEqual(v.open.map((t) => t.kind), ["Needs your yes", "Watching", "Repairing"]);
  assert.equal(v.open[0].note, "asked in Discord, expires in 11m");
  assert.equal(v.tiles[1].value, "1");
});

test("offline says whether the checks still run", () => {
  assert.match(view({ online: false, seen: S - 540 }).now.sub, /alerts still go out/);
  assert.match(view({ online: false, checks: checks({ late: true }) }).now.sub, /no alerts/);
  assert.equal(view({ online: false, seen: S - 540 }).head.sub, "last sign of life 9m ago");
});

test("thinking budget", () => {
  const sub = (used) => view({ checks: checks({ calls: { used, cap: 60, keep: 24 } }) }).tiles[3].sub;
  assert.deepEqual([sub(6), sub(36), sub(60)], ["24 kept for your questions", "only for your questions now", "used up, comes back within a day"]);
});

test("old checks are never shown as now", () => {
  const v = view({ checks: checks({ late: true }) });
  assert.equal(v.now.word, "Not known");
  for (const t of v.tiles.slice(1)) assert.match(t.sub, /^as of .*may have changed$/);
  assert.ok(v.asOf);
  assert.match(view({}, new Date(NOW - 60000).toISOString()).tiles[1].sub, /^as of/);
});

test("the checker repairing is not idle", () => {
  const v = view({ checks: checks({ open: [{ kind: "repairing", what: "sonarr is down.", note: "restarted it", at: S }] }) });
  assert.deepEqual([v.now.word, v.now.sub], ["Repairing", "sonarr is down, restarted it"]);
});

test("no run since a reboot is not green", () => {
  const r = view({ host: { versions: [], changes: 0, changed: S, routines: { updates: { last: 0, ok: true, on: true } } } }).routines[2];
  assert.deepEqual([r.known, r.bad], [false, false]);
  assert.match(r.sub, /^no run since/);
});

test("half-known is not fine", () => {
  assert.equal(view({}).tone, "--teal");
  for (const c of [{ stood_down: null }, { stood_down: true }, { late: true }]) assert.equal(view({ checks: checks(c) }).tone, "--warn");
  assert.equal(view({ checks: checks({ repairs: { ok: 2, failed: null } }) }).tiles[2].value, "—");
  assert.match(view({}).routines[0].sub, /^not known/);
  const versions = [{ number: "2.5", date: S, what: "a" }];
  assert.match(view({ host: { versions, changes: null, changed: S, routines: {} } }).line, /^Later changes not known/);
});

test("standing down", () => assert.equal(view({ checks: checks({ stood_down: true }) }).now.word, "Standing down"));

test("nothing known: no zeros made up", () => {
  for (const v of [view({ online: null, checks: null }), jeevesView({ status: "unknown", reason: "no data yet", updated: new Date(NOW).toISOString() }, NOW)]) {
    assert.equal(v.head.word, "Unknown");
    assert.deepEqual(v.tiles.map((t) => t.value), ["—", "—", "—", "—"]);
    assert.equal(v.tasksKnown, false);
    assert.deepEqual(v.versions, []);
  }
});

test("a dashboard that stopped reading does not say online", () => {
  assert.equal(view({}, new Date(NOW - 60000).toISOString()).head.word, "Unknown");
});

test("versions and routines", () => {
  const host = { versions: [{ number: "2.5", date: S, what: "a" }, { number: "2.4", date: S, what: "b" }], changes: 1, changed: S,
    routines: { checker: { last: S, ok: true, on: true }, watch: { last: S, ok: false, on: true }, updates: { last: S, ok: true, on: false } } };
  const v = view({ host });
  assert.deepEqual(v.versions.map((x) => x.what), ["Latest: a", "Previous: b"]);
  assert.match(v.line, /^1 change since 2\.5, last .*\. Running since .*\.$/);
  assert.deepEqual(v.routines.map((r) => r.bad), [false, true, true, false]);
  assert.match(v.routines[2].sub, /^switched off/);
});

test("when: time today, date before", () => {
  assert.match(when(S, NOW), /^\d\d:\d\d$/);
  assert.match(when(S - 3 * 86400, NOW), /^Dec 2\d, \d\d:\d\d$/);
  assert.equal(when(null, NOW), "—");
});
