import { test } from "node:test";
import assert from "node:assert/strict";
import { merge, deviceName, passes, isFiltered, totals, rank, bars, lines, oddity, reason, verdictText, looksLikeDomain } from "../frontend/pihole-data.js";

const T = 1798400400; // a whole ten minutes
const NONE = { dev: null, dom: null, slot: null, kind: "all", q: "" };
const answer = (from, upto, list) => {
  const domains = [...new Set(list.map((r) => r[2]))], ips = [...new Set(list.map((r) => r[3]))];
  return { from, upto, domains, devices: ips.map((ip) => ({ ip, name: "" })),
           rows: list.map(([t, id, d, ip, k, r]) => [t, id, domains.indexOf(d), ips.indexOf(ip), k, r]) };
};
const A = [T - 700, 1, "a.example.com", "192.0.2.1", "c", 0], B = [T - 30, 2, "ads.example.net", "192.0.2.2", "f", 0];

test("merge: new rows replace the overlap, old ones leave", () => {
  const first = merge([], answer(0, T, [A, B]));
  assert.deepEqual(first, [A, B]);
  const b2 = [...B.slice(0, 4), "b", -3], c = [T + 5, 3, "c.example.com", "192.0.2.1", "f", 0];
  assert.deepEqual(merge(first, answer(T - 60, T + 10, [b2, c])), [A, b2, c]);
  assert.deepEqual(merge(first, answer(T + 86400 - 60, T + 86400 - 100, [])), [B]);
  assert.deepEqual(merge(first, answer(T + 90000, T + 90000, [])), []);
});

test("filters combine, and a list does not narrow itself", () => {
  const f = { ...NONE, dev: "192.0.2.2", slot: T - 600 };
  assert.equal(passes(B, f), true);
  assert.equal(passes(A, f), false);
  assert.equal(passes(A, { ...NONE, dev: "192.0.2.2" }, "dev"), true);
  assert.equal(passes(B, { ...NONE, kind: "blocked" }), false);
  assert.equal(passes(B, { ...NONE, q: "ads" }), true);
  assert.deepEqual([isFiltered(NONE), isFiltered({ ...NONE, slot: 0 }), isFiltered({ ...NONE, q: "x" })], [false, true, true]);
});

test("counting", () => {
  const rows = [A, [T, 4, "x.example.net", "192.0.2.1", "x", -3], [T, 5, "x.example.net", "192.0.2.1", "b", -3], B];
  assert.deepEqual(totals(rows), { all: 4, blocked: 2, memory: 1, domains: 3, devices: 2 });
  assert.deepEqual(rank(rows, 3, 1), [{ id: "192.0.2.1", all: 3, blocked: 2 }]);
});

test("bars cover the day, empty ones too", () => {
  const b = bars([A, B, [T, 6, "d", "i", "b", -3]], T + 5);
  assert.equal(b.length, 145);
  assert.deepEqual(b.at(-1), [T, 1, 0, 0]);
  assert.deepEqual(b.at(-2), [T - 600, 0, 0, 1]);
  assert.deepEqual(b.at(-3), [T - 1200, 0, 1, 0]);
  assert.deepEqual(bars([[T - 90000, 1, "d", "i", "b", 0]], T).flatMap((x) => x.slice(1)).filter(Boolean), []);
});

test("repeats become one line", () => {
  const again = [...B]; again[1] = 9;
  const l = lines([A, B, again], 5);
  assert.deepEqual([l.lines.length, l.lines[0].times, l.lines[0].row[1], l.more], [2, 2, 9, false]);
  assert.deepEqual([lines([A, B, again], 1).lines[0].times, lines([A, B, again], 1).more], [2, true]);
});

test("oddity only when something stands out", () => {
  const many = (n, d) => Array.from({ length: n }, (_, i) => [T, i, d, "192.0.2.5", "b", -3]);
  assert.deepEqual(oddity([...many(300, "t.example.net"), ...many(100, "u.example.net")]), { dev: "192.0.2.5", dom: "t.example.net", times: 300, share: 75 });
  assert.equal(oddity(many(150, "t.example.net")), null);
  assert.equal(oddity([]), null);
});

test("reasons", () => {
  const lists = [{ rule: -3, name: "HaGeZi Pro" }];
  const why = (k, r) => reason([T, 1, "d", "i", k, r], lists);
  assert.equal(why("b", -3), "Blocked by HaGeZi Pro.");
  assert.equal(why("b", 7), "Blocked by your own rule.");
  assert.equal(why("b", 0), "Blocked by a rule built into Pi-hole.");
  assert.equal(why("b", -9), "Blocked by one of your lists.");
  assert.match(why("x", -3), /leads to another address.*HaGeZi Pro/);
  assert.match(why("c", 0), /^Allowed/);
  assert.equal(reason([T, 1, "d", "i", "b", -3], null), "Blocked by one of your lists.");
});

test("what Pi-hole does with a domain", () => {
  const say = (more, ...rest) => verdictText({ blocked: false, by: "", ...more }, ...rest);
  assert.equal(say({ blocked: true, by: "list", list: "L" }), "Blocked now, by L.");
  assert.equal(say({ blocked: true, by: "list", list: "L" }, null, true), "Reachable while blocking is off, otherwise blocked by L.");
  assert.equal(say({ by: "rule" }), "Allowed now, by your own rule.");
  assert.equal(say({}), "Allowed now: it is on no list.");
  assert.match(say({}, [T, 1, "d", "i", "x", -3]), /leads to a blocked address/);
  assert.match(say({}, [T, 1, "d", "i", "b", 0]), /built into Pi-hole/);
  assert.equal(say({}, [T, 1, "d", "i", "b", -3]), "Allowed now: it is on no list."); // was blocked, is not any more
});

test("names", () => {
  assert.equal(deviceName("192.0.2.9", "tv.home.lan"), "tv");
  assert.equal(deviceName("192.0.2.9", ""), "No name, .9");
  assert.equal(deviceName("127.0.0.1", "localhost"), "This server");
  assert.deepEqual(["example.com", "a_b.example.com", "example", "x.1", ""].map(looksLikeDomain), [true, true, false, false, false]);
});
