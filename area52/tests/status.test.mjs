import { test } from "node:test";
import assert from "node:assert/strict";
import {
  TAB_NAMES, resolveTab, ageSeconds, effectiveStatus, ageText, formatValue, nextFailures, bannerVisible, bannerText,
  cardKey, seriesData, statusMark, statusText, statusTone, attentionTotal, titleText, faviconFor, dataAge, durationText, sinceText,
  sparkPath, sparkLast, sparkDelta, deltaText, dayLabel, groupEvents, eventTone, keyToTab,
  TAB_TITLES, dayTicks, historyNote, kioskStep, isKiosk, kioskNext, kioskRemainingMs,
} from "../frontend/status.js";

const NOW = Date.parse("2026-09-26T20:00:00Z");

test("tabs match the spec", () => {
  assert.deepEqual(TAB_NAMES, ["dashboard", "network", "homelab", "media", "pihole", "jeeves"]);
  assert.deepEqual(TAB_NAMES.map((t) => TAB_TITLES[t]), ["Overview", "Network", "Server", "Media", "Pi-hole", "Jeeves"]);
});

test("resolveTab normalizes and falls back", () => {
  assert.equal(resolveTab("#network"), "network");
  assert.equal(resolveTab("#HOMELAB"), "homelab");
  assert.equal(resolveTab("#bogus"), "dashboard");
  assert.equal(resolveTab("#ai"), "dashboard");
  assert.equal(resolveTab(""), "dashboard");
  assert.equal(resolveTab(undefined), "dashboard");
});

test("ageSeconds basic, future-clamped, invalid", () => {
  assert.equal(ageSeconds("2026-09-26T19:59:30Z", NOW), 30);
  assert.equal(ageSeconds("2026-09-26T20:05:00Z", NOW), 0);
  assert.equal(ageSeconds("not a date", NOW), null);
});

test("effectiveStatus stale rule", () => {
  const up = (updated, interval = 60) => ({ status: "up", updated, interval });
  assert.equal(effectiveStatus(up("2026-09-26T19:57:01Z"), NOW), "up");      // 179s < 180s
  assert.equal(effectiveStatus(up("2026-09-26T19:56:59Z"), NOW), "stale");   // 181s > 180s
  assert.equal(effectiveStatus({ status: "degraded", updated: "2026-09-26T19:00:00Z", interval: 60 }, NOW), "stale");
  assert.equal(effectiveStatus({ status: "down", updated: "2026-09-26T19:00:00Z", interval: 60 }, NOW), "down");
  assert.equal(effectiveStatus({ status: "up", updated: "2026-09-26T20:05:00Z", interval: 60 }, NOW), "up");
  assert.equal(effectiveStatus({ status: "up", updated: "garbage", interval: 60 }, NOW), "unknown");
  assert.equal(effectiveStatus({ status: "up", updated: "2026-09-26T19:58:00Z" }, NOW), "up"); // default interval 60
});

test("ageText units", () => {
  assert.equal(ageText(0), "0s ago");
  assert.equal(ageText(59), "59s ago");
  assert.equal(ageText(60), "1m ago");
  assert.equal(ageText(7200), "2h ago");
  assert.equal(ageText(200000), "2d ago");
});

test("formatValue", () => {
  assert.equal(formatValue(48213), "48,213");
  assert.equal(formatValue(3.14159), "3.1");
  assert.equal(formatValue("61%"), "61%");
  assert.equal(formatValue(null), "—");
  assert.equal(formatValue(undefined), "—");
  assert.equal(formatValue(0), "0");
});

test("failure counter and banner threshold", () => {
  let n = 0;
  n = nextFailures(n, false); n = nextFailures(n, false);
  assert.equal(bannerVisible(n), false);
  n = nextFailures(n, false);
  assert.equal(bannerVisible(n), true);
  n = nextFailures(n, true);
  assert.equal(n, 0);
  assert.equal(bannerVisible(n), false);
});

process.env.TZ = "UTC"; // Node re-reads TZ at runtime; makes local-time formatting deterministic

test("cardKey ignores updated, tracks content", () => {
  const a = { id: "x", status: "up", stats: [{ label: "N", value: 1 }], updated: "2026-09-26T20:00:00Z" };
  const b = { ...a, updated: "2026-09-26T20:00:10Z" };
  const c = { ...a, stats: [{ label: "N", value: 2 }] };
  assert.equal(cardKey(a), cardKey(b));
  assert.notEqual(cardKey(a), cardKey(c));
});

test("seriesData shapes uPlot data", () => {
  const s = { x: [1, 2], unit: "%", lines: [{ label: "A", values: [3, null] }, { label: "B", values: [5, 6] }] };
  assert.deepEqual(seriesData(s), [[1, 2], [3, null], [5, 6]]);
});

test("formatValue localizes ISO timestamps only", () => {
  assert.equal(formatValue("2026-09-26T20:05:00Z"), "Sep 26, 20:05");
  assert.equal(formatValue("2026-09-26T20:05:00.123Z"), "Sep 26, 20:05");
  assert.equal(formatValue("21:38:15"), "21:38:15");
  assert.equal(formatValue("2026-09-26"), "2026-09-26");
  assert.equal(formatValue("not a date"), "not a date");
});

test("bannerText: forbidden wins, then outage after 3 failures", () => {
  assert.equal(bannerText(0, false), null);
  assert.equal(bannerText(2, false), null);
  assert.equal(bannerText(3, false), "Backend unreachable — showing last data");
  assert.equal(bannerText(1, true), "This device is not authorized for AREA52 data");
});

const SUM = (c) => ({ counts: { up: 20, degraded: 0, stale: 0, down: 0, unknown: 0, ...c }, per_tab: {}, attention: [] });

test("statusMark shapes and labels", () => {
  assert.deepEqual(statusMark("up"), { shape: "●", label: "Up" });
  assert.deepEqual(statusMark("degraded"), { shape: "▲", label: "Degraded" });
  assert.deepEqual(statusMark("stale"), { shape: "▲", label: "Stale" });
  assert.deepEqual(statusMark("down"), { shape: "■", label: "Down" });
  assert.deepEqual(statusMark("weird"), { shape: "○", label: "Unknown" });
});

test("status text and tone", () => {
  assert.equal(statusText(SUM({ up: 32 })), "All 32 up");
  assert.equal(statusText(SUM({ up: 31, degraded: 1 })), "1 problem, 31 up");
  assert.equal(statusText(SUM({ up: 29, stale: 1, down: 2 })), "3 problems, 29 up");
  assert.equal(statusText(SUM({ up: 30, unknown: 2 })), "30 up, 2 unknown");
  assert.equal(statusText(null), "");
  assert.equal(statusTone(SUM({})), "up");
  assert.equal(statusTone(SUM({ degraded: 1 })), "degraded");
  assert.equal(statusTone(SUM({ degraded: 1, down: 1 })), "down");
  assert.equal(statusTone(SUM({ unknown: 1 })), "unknown");
});

test("title and favicon follow the worst state", () => {
  assert.equal(attentionTotal(SUM({ degraded: 1, stale: 1, down: 1 })), 3);
  assert.equal(titleText(0), "AREA52");
  assert.equal(titleText(2), "(2) AREA52");
  assert.equal(faviconFor(SUM({})), "icons/area52.svg");
  assert.equal(faviconFor(SUM({ stale: 1 })), "icons/area52-warn.svg");
  assert.equal(faviconFor(SUM({ down: 1 })), "icons/area52-bad.svg");
});

test("dataAge warns after 30s", () => {
  assert.deepEqual(dataAge(null, NOW), { text: "no data", warn: true });
  assert.deepEqual(dataAge(NOW - 4000, NOW), { text: "Data 4s old", warn: false });
  assert.deepEqual(dataAge(NOW - 31000, NOW), { text: "Data 31s old", warn: true });
});

test("durationText and sinceText", () => {
  assert.equal(durationText(59), "0m");
  assert.equal(durationText(5400), "1h 30m");
  assert.equal(durationText(90000), "1d 1h");
  assert.equal(sinceText(null, NOW), "");
  const t = new Date(NOW - 5400 * 1000);
  const hhmm = t.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  assert.equal(sinceText(t.toISOString(), NOW), `since ${hhmm} (1h 30m)`);
});

test("sparkPath scales, breaks at gaps, needs 2 points", () => {
  assert.equal(sparkPath([1], 100, 10), "");
  assert.equal(sparkPath([0, 10], 100, 10), "M0.0 9.0L100.0 1.0");
  assert.equal(sparkPath([0, null, 10], 100, 10), "M0.0 9.0M100.0 1.0");
  assert.equal(sparkPath([5, 5], 100, 10), "M0.0 9.0L100.0 9.0");
});

test("sparkLast, sparkDelta, deltaText", () => {
  assert.equal(sparkLast([null, 3, null]), 3);
  assert.equal(sparkLast([null]), null);
  assert.equal(sparkDelta([null, 2, 5, null]), 3);
  assert.equal(sparkDelta([null]), null);
  assert.equal(deltaText(19), "+19 vs 24h");
  assert.equal(deltaText(-3), "−3 vs 24h");
  assert.equal(deltaText(0), "±0 vs 24h");
  assert.equal(deltaText(null), "");
});

test("events group by local day, newest first kept", () => {
  const d = new Date(NOW);
  const today = new Date(d); today.setHours(9, 0, 0, 0);
  const yest = new Date(d); yest.setDate(d.getDate() - 1); yest.setHours(21, 0, 0, 0);
  const old = new Date(d); old.setDate(d.getDate() - 5);
  const ev = (dt) => ({ ts: Math.floor(dt.getTime() / 1000) });
  const g = groupEvents([ev(today), ev(yest), ev(old)], NOW);
  assert.deepEqual(g.map((x) => x.day).slice(0, 2), ["Today", "Yesterday"]);
  assert.equal(g.length, 3);
  assert.equal(eventTone("down"), "bad");
  assert.equal(eventTone("new"), "info");
  assert.equal(eventTone("up"), "good");
});

test("keyToTab maps 1-4 and ignores modifiers/editable", () => {
  assert.deepEqual(["1", "4", "5", "6", "7", ""].map((k) => keyToTab(k)), ["dashboard", "media", "pihole", "jeeves", null, null]);
  assert.equal(keyToTab("2", { ctrlKey: true }), null);
  assert.equal(keyToTab("2", { editable: true }), null);
});

test("kiosk: flag, rotation, pause after input, halves", () => {
  assert.equal(isKiosk("?kiosk=1"), true);
  assert.equal(isKiosk("?kiosk=0"), false);
  assert.equal(isKiosk(""), false);
  assert.equal(kioskNext("dashboard"), "network");
  assert.equal(kioskNext("media"), "dashboard");
  assert.equal(kioskRemainingMs(0, 0, 10_000), 20_000);
  assert.equal(kioskRemainingMs(0, 0, 40_000), 0);
  assert.equal(kioskRemainingMs(0, 30_000, 40_000), 110_000); // 2 min pause after a click
  assert.deepEqual([0, 14999, 15000].map(kioskStep), ["top", "top", "server"]);
});

test("dayTicks marks each local midnight inside the window", () => {
  // Built from local date parts, so it holds in every time zone.
  const to = new Date(2026, 8, 26, 12).getTime() / 1000; // a Saturday, noon
  const ticks = dayTicks(to - 7 * 86400, to);
  assert.equal(ticks.length, 7);
  assert.equal(ticks[6].label, "Sat");
  assert.ok(Math.abs(ticks[6].left - ((7 * 24 - 12) / (7 * 24)) * 100) < 0.01);
});

test("historyNote: loading and failure differ; any answer counts, and is kept", () => {
  assert.equal(historyNote(null, false), "Loading history");
  assert.equal(historyNote(null, true), "Could not load history");
  assert.equal(historyNote({ cards: {} }, false), null);
  assert.equal(historyNote({ cards: {} }, true), null);
});
