import { test } from "node:test";
import assert from "node:assert/strict";
import {
  cableWidth, flowSeconds, orthPath, assignLanes, deviceBoxes, segments, mergeEvents, searchItems,
  validLab, fallbackLab, serviceState, rateText, speedText, netAddr, shortIp, agoText, factText,
  worstState, forwardText, oldNoteText, uptimeText, signalText, lastSeenText, noDataText, searchExtras, dashOffset, snapLine, snapWidth, besideTab,
  unseenChange,
} from "../frontend/map.js";

test("cable width follows link speed", () => {
  assert.deepEqual([10000, 2500, 1000, 100, 0].map(cableWidth), [9, 7, 4, 2.5, 0]);
  assert.deepEqual([10, undefined, null].map(cableWidth), [2.5, 0, 0]);
});

test("dot speed follows traffic", () => {
  assert.deepEqual([0, 999, 1e4, 1e6, 1e9].map(flowSeconds), [null, null, 5, 3.2, 0.8]);
  assert.deepEqual([1000, undefined, null, NaN].map(flowSeconds), [5, null, null, null]);
});

test("orthPath: straight, rounded, and radius clamped to a short run", () => {
  assert.equal(orthPath({ x: 10, y: 0 }, { x: 10, y: 50 }, 25), "M10 0V50");
  assert.equal(orthPath({ x: 0, y: 0 }, { x: 100, y: 50 }, 25), "M0 0V16Q0 25 9 25H91Q100 25 100 34V50");
  assert.equal(orthPath({ x: 100, y: 0 }, { x: 90, y: 50 }, 25), "M100 0V20Q100 25 95 25H95Q90 25 90 30V50");
});

// Geometry only: each cable drops at ax, runs along its lane, drops at bx. Count runs that cut another cable's drop.
function crossings(links, lanes, top = 600, end = 800) {
  let n = 0;
  links.forEach((h, i) => links.forEach((v, j) => {
    if (i === j) return;
    const lo = Math.min(h.ax, h.bx), hi = Math.max(h.ax, h.bx);
    for (const [x, y0, y1] of [[v.ax, top, lanes[j]], [v.bx, lanes[j], end]]) {
      if (x >= lo && x <= hi && lanes[i] >= y0 && lanes[i] <= y1) n++;
    }
  }));
  return n;
}

test("crossings helper sees a real crossing", () => {
  assert.equal(crossings([{ ax: 0, bx: 100 }, { ax: 10, bx: 200 }], [689, 700]), 2);
});

test("lanes: no two cables cross, for the real port order", () => {
  const links = [{ ax: 500, bx: 240 }, { ax: 570, bx: 305 }, { ax: 640, bx: 540 }, { ax: 855, bx: 885 }, { ax: 925, bx: 1230 }];
  const lanes = assignLanes(links, 700, 11);
  assert.deepEqual(lanes, [678, 689, 700, 700, 689]);
  assert.equal(crossings(links, lanes), 0);
  assert.deepEqual(assignLanes([], 700, 11), []);
  assert.deepEqual(assignLanes(null, 700, 11), []);
});

test("lanes: no crossings on 200 random layouts that keep port order", () => {
  let seed = 52;
  const rand = (n) => (seed = (seed * 48271) % 2147483647) % n;
  const shuffle = (a) => { // Fisher-Yates: the same layouts on every Node version
    for (let i = a.length - 1; i > 0; i--) { const j = rand(i + 1); [a[i], a[j]] = [a[j], a[i]]; }
    return a;
  };
  for (let run = 0; run < 200; run++) {
    const count = 2 + rand(5);
    const xs = new Set();
    while (xs.size < 2 * count) xs.add(rand(1600));
    const all = shuffle([...xs]);
    const ax = all.slice(0, count).sort((a, b) => a - b);
    const bx = all.slice(count).sort((a, b) => a - b);
    const links = shuffle(ax.map((a, i) => ({ ax: a, bx: bx[i] }))); // input order must not matter
    assert.equal(crossings(links, assignLanes(links, 700, 11)), 0, JSON.stringify(links));
  }
});

const client = (name, ip, port, band = null) => ({ name, ip, port, band, signal: band ? -50 : null });
const port = (n, up, extra = {}) => ({ n, name: `Port ${n}`, up, mbps: up ? 1000 : 0, wan: false, bps: up ? 5000 : 0, ...extra });
const LAB = {
  server: { ip: "192.0.2.245", title: "homesrv" },
  wired: [{ title: "Gaming PC", ip: "192.0.2.10", port: 1 }],
};
const TOPO = {
  ports: [port(5, true), port(1, false, { bps: 99, mbps: 1000 }), port(2, true), port(3, true), port(4, true, { wan: true }), port(6, false)],
  radios: [{ band: "2.4", clients: 4, bps: 200 }, { band: "5", clients: 7, bps: 900 }, { band: "6", clients: 0, bps: 0 }],
  clients: [
    client("homesrv", "192.0.2.245", 2),
    client("<img onerror=x>", "192.0.2.20", 5), client("", "", 5),
    ...Array.from({ length: 4 }, (_, i) => client(`b${i}`, `192.0.2.1${i}0`, null, "2.4")),
    ...Array.from({ length: 7 }, (_, i) => client(`a${i}`, `192.0.2.3${i}`, null, "5")),
  ],
};

test("device boxes: order, titles, states", () => {
  const boxes = deviceBoxes(TOPO, LAB);
  assert.deepEqual(boxes.map((b) => [b.title, b.state, b.clients.length]),
    [["Gaming PC", "off", 0], ["Port 3", "unknown", 0], ["Port 5", "up", 2], ["Wi-Fi 5 GHz", "up", 7], ["Wi-Fi 2.4 GHz", "up", 4]]);
  assert.deepEqual(boxes.map((b) => b.key), ["port-1", "port-3", "port-5", "wifi-5", "wifi-2.4"]);
  assert.deepEqual(boxes.map((b) => b.sub), ["Port 1", "No device reported", "2 devices", "7 devices", "4 devices"]);
  assert.deepEqual([boxes[0].mbps, boxes[0].bps, boxes[2].mbps, boxes[2].bps, boxes[3].bps, boxes[3].band, boxes[3].port],
    [0, 0, 1000, 5000, 900, "5", null]);
  assert.equal(boxes[2].clients[0].name, "<img onerror=x>"); // names are data, unchanged
});

test("device boxes: one client, named by homelab (by IP) or by itself", () => {
  const one = (c, lab = LAB) => deviceBoxes({ ports: [port(3, true)], clients: [c] }, lab)[0];
  assert.equal(one(client("DESKTOP-1", "192.0.2.10", 3)).title, "Gaming PC");
  assert.equal(one(client("Printer", "192.0.2.9", 3)).title, "Printer");
  assert.equal(one(client("", "", 3), { wired: [{ title: "No IP", ip: "" }] }).title, "No name");
});

test("device boxes: a down port does not repeat a device that is cabled elsewhere", () => {
  const topo = { ports: [port(1, false), port(3, true)], clients: [client("pc", "192.0.2.10", 3)] };
  assert.deepEqual(deviceBoxes(topo, LAB).map((b) => [b.title, b.port]), [["Gaming PC", 3]]);
  // a client without an address says nothing about where an address-less entry is
  const noIp = deviceBoxes({ ports: [port(1, false), port(3, true)], clients: [{ port: 3 }] }, { wired: [{ title: "NAS", port: 1 }] });
  assert.deepEqual(noIp.map((b) => b.title), ["NAS", "No name"]);
});

test("device boxes: server client missing hides no port", () => {
  const boxes = deviceBoxes({ ports: [port(2, true)], clients: [] }, LAB);
  assert.deepEqual(boxes.map((b) => b.title), ["Port 2"]);
});

test("device boxes: others on the server's port are shown without the server", () => {
  const server = client("homesrv", "192.0.2.245", 2);
  const on = (...others) => deviceBoxes({ ports: [port(2, true)], clients: [server, ...others] }, LAB);
  assert.deepEqual(on(), []);
  assert.deepEqual(on(client("vm", "192.0.2.50", 2)).map((b) => [b.title, b.sub, b.clients.map((c) => c.name)]),
    [["vm", "Port 2", ["vm"]]]);
  assert.deepEqual(on(client("vm", "192.0.2.50", 2), client("pi", "192.0.2.51", 2))
    .map((b) => [b.title, b.sub, b.clients.map((c) => c.name)]), [["Port 2", "2 devices", ["vm", "pi"]]]);
});

test("device boxes: cabled clients without a port get one box, after the ports, before Wi-Fi", () => {
  const boxes = deviceBoxes({
    ports: [port(3, true)],
    clients: [client("w", "192.0.2.60", null, "5"), client("x", "192.0.2.61", null),
      client("homesrv", "192.0.2.245", null), { name: "y" }],
  }, LAB);
  assert.deepEqual(boxes.map((b) => b.key), ["port-3", "port-unknown", "wifi-5"]);
  const { clients, ...box } = boxes[1];
  assert.deepEqual(box, { key: "port-unknown", title: "Cabled", sub: "Port not reported", port: null, band: null,
    state: "up", bps: 0, mbps: 0 });
  assert.deepEqual(clients.map((c) => c.name), ["x", "y"]);
  assert.deepEqual(deviceBoxes({ clients: [client("homesrv", "192.0.2.245", null)] }, LAB), []);
});

test("device boxes: a down port does not repeat a device listed under Cabled", () => {
  const topo = { ports: [port(1, false)], clients: [client("pc", "192.0.2.10", null)] };
  assert.deepEqual(deviceBoxes(topo, LAB).map((b) => b.key), ["port-unknown"]);
});

test("device boxes tolerate missing data", () => {
  for (const [t, l] of [[null, null], [{}, {}], [{ ports: [], clients: [], radios: [] }, { wired: [] }], [undefined, LAB]]) {
    assert.deepEqual(deviceBoxes(t, l), []);
  }
  assert.deepEqual(deviceBoxes({ ports: [{}], clients: [{}] }, null).map((b) => b.key), ["port-unknown"]);
  assert.equal(deviceBoxes({ clients: [{ band: "5" }] }, null)[0].bps, 0);
});

test("history: state before the first event is its from; the last state runs to the end", () => {
  assert.deepEqual(segments([{ ts: 50, from: "down", to: "up" }], "up", 0, 100), [{ status: "down", left: 0, width: 50 }]);
  assert.deepEqual(segments([], "down", 0, 100), [{ status: "down", left: 0, width: 100 }]);
  assert.deepEqual(segments([], "up", 0, 100), []);
});

test("history: clipped to the window, neighbours merged, odd states read unknown", () => {
  const ev = [
    { ts: 10, from: "up", to: "down" }, { ts: 120, from: "down", to: "down" }, { ts: 150, from: "down", to: "up" },
    { ts: 160, from: "up", to: "bogus" }, { ts: 170, from: "bogus", to: "" }, { ts: 300, from: "", to: "down" },
  ];
  assert.deepEqual(segments(ev, "down", 100, 200), [
    { status: "down", left: 0, width: 50 },
    { status: "unknown", left: 60, width: 40 },
  ]);
  assert.deepEqual(segments([{ ts: 50, from: "", to: "up" }], "up", 0, 100), [{ status: "unknown", left: 0, width: 50 }]);
  assert.deepEqual(segments(null, undefined, 0, 100), [{ status: "unknown", left: 0, width: 100 }]);
  assert.deepEqual(segments([], "down", 100, 100), []);
});

test("events with the same second and the same new state become one line", () => {
  const ev = (ts, title, to, reason = "timeout") => ({ ts, title, from: "up", to, reason, kind: "change" });
  const merged = mergeEvents([
    ev(90, "Router", "down"), ev(90, "IPS", "down"), ev(90, "Sonarr", "up", ""), ev(90, "WireGuard", "down", "HTTP 500"),
    ev(30, "Router", "down"),
  ]);
  assert.deepEqual(merged[0].titles, ["Router", "IPS", "WireGuard"]);
  assert.deepEqual(merged, [
    { ts: 90, titles: ["Router", "IPS", "WireGuard"], to: "down", reason: "timeout, HTTP 500" },
    { ts: 90, titles: ["Sonarr"], to: "up", reason: "" },
    { ts: 30, titles: ["Router"], to: "down", reason: "timeout" },
  ]);
  assert.deepEqual(mergeEvents(null), []);
});

test("search: name starts first, then any part, ignoring case", () => {
  const items = ["Sonarr", "Arrstack", "Radarr", "Jellyfin", "Prowlarr"].map((title) => ({ title, id: title }));
  assert.deepEqual(searchItems("arr", items.filter((i) => i.title !== "Arrstack")).map((i) => i.title), ["Sonarr", "Radarr", "Prowlarr"]);
  assert.deepEqual(searchItems(" ARR ", items).map((i) => i.title), ["Arrstack", "Sonarr", "Radarr", "Prowlarr"]);
  assert.equal(searchItems("", items).length, 5);
  assert.deepEqual(searchItems("zzz", items), []);
  assert.deepEqual(searchItems(null, null), []);
});

test("validLab accepts a full file and refuses a broken one", () => {
  const good = { server: { title: "s", hardware: [] }, groups: [{ title: "g", services: [{ title: "a", cards: ["a"] }] }] };
  assert.equal(validLab(good), true);
  for (const bad of [null, [], "x", {}, { server: { title: "s" }, groups: {} }, { ...good, groups: [{ title: "g" }] },
    { ...good, groups: [{ title: "g", services: [{}] }] }, { ...good, wired: {} }, { ...good, pipeline: [1] }]) {
    assert.equal(validLab(bad), false, JSON.stringify(bad));
  }
});

test("without homelab.json the groups are the tab's sections", () => {
  const lab = fallbackLab({ sections: [{ label: "Media", cards: [{ id: "a", title: "A" }] }] });
  assert.equal(validLab(lab), true);
  assert.deepEqual(lab.groups, [{ title: "Media", services: [{ title: "A", cards: ["a"] }] }]);
  assert.equal(validLab(fallbackLab(null)), true);
});

test("a service shows the worst of all its cards, else its container's state", () => {
  const now = Date.parse("2026-01-01T00:00:00Z"), updated = "2026-01-01T00:00:00Z";
  const c = (id, status, more = {}) => [id, { title: id.toUpperCase(), status, reason: `${id} reason`, updated, interval: 60, ...more }];
  const cards = new Map([c("up", "up", { reason: "" }), c("deg", "degraded"), c("down", "down"), c("unk", "unknown"),
    c("old", "up", { reason: "", updated: "2025-01-01T00:00:00Z" })]);
  const worst = (...ids) => worstState(ids, cards, now);
  assert.deepEqual(worst("up"), { status: "up", reason: "", title: "UP" });
  assert.deepEqual(worst("up", "deg"), { status: "degraded", reason: "deg reason", title: "DEG" });
  assert.deepEqual(worst("deg", "down", "unk"), { status: "down", reason: "down reason", title: "DOWN" });
  assert.deepEqual(worst("unk", "old", "up"), { status: "stale", reason: "no recent update", title: "OLD" });
  assert.deepEqual(worst("up", "zz"), { status: "unknown", reason: "no data yet", title: "zz" });
  const get = (s, containers = {}) => serviceState(s, cards, containers, now);
  assert.equal(get({ cards: ["up", "down"], container: "c" }).status, "down");
  assert.deepEqual(get({ container: "c" }, { c: "running" }), { status: "up", reason: "" });
  assert.deepEqual(get({ container: "c" }, { c: "unhealthy" }), { status: "degraded", reason: "container unhealthy" });
  assert.deepEqual(get({ container: "c" }, { c: "exited" }), { status: "down", reason: "container exited" });
  assert.deepEqual(get({ container: "c" }), { status: "unknown", reason: "container not listed" });
  const lazy = { container: "c", on_demand: true };
  assert.deepEqual(get(lazy, { other: "running" }), { status: "off", reason: "started by hand when needed" });
  assert.equal(get(lazy).status, "unknown"); // no container list at all
  assert.equal(get(lazy, { c: "running" }).status, "up");
  assert.equal(get(lazy, { c: "unhealthy" }).status, "degraded");
});

test("validLab refuses entries that would break the map or search", () => {
  const good = { server: { title: "s" }, groups: [{ title: "g", services: [{ title: "a" }] }],
    wired: [{ title: "w" }], cloud: [{ title: "c" }], open: [{ title: "o" }], links: [{ title: "l", link: "https://x" }],
    pipeline: [["a"]] };
  assert.equal(validLab(good), true);
  const broken = ["wired", "cloud", "open", "links"].flatMap((k) => [[1], ["x"], [{}], [{ title: 5 }]].map((v) => ({ [k]: v })));
  broken.push({ links: [{ title: "l", link: 5 }] }, { links: [{ title: "l" }] }, { groups: [{ services: [] }] },
    { groups: [{ title: "g", services: [{ title: "a", link: 1 }] }] }, { groups: [{ title: "g", services: [{ title: "a", cards: "ab" }] }] },
    { pipeline: [[1]] }, { pipeline_labels: [1] }, { server: { title: "s", hardware: [{ cards: "ab" }] } });
  for (const part of broken) assert.equal(validLab({ ...good, ...part }), false, JSON.stringify(part));
});

test("forward, uptime, signal and last-seen text", () => {
  assert.deepEqual([{ proto: "udp", port: "1" }, { port: "2" }, { proto: "tcp" }, {}].map(forwardText),
    ["UDP 1", "2", "TCP", "on"]);
  assert.deepEqual([null, undefined, 90, 86400, 3 * 86400].map(uptimeText), ["—", "—", "up 1m", "up 1 day", "up 3 days"]);
  assert.deepEqual([-55, -84, null, undefined].map(signalText), ["−55 dBm", "weak −84 dBm", "", ""]);
  const now = new Date(2026, 0, 10, 12, 0).getTime(), at = (d, h) => new Date(2026, 0, d, h, 5).getTime() / 1000;
  assert.equal(lastSeenText(at(10, 9), now), "09:05");
  assert.equal(lastSeenText(at(9, 20), now), "Yesterday 20:05");
  assert.equal(lastSeenText(at(3, 20), now), "Sat, Jan 3 20:05");
  assert.equal(shortIp("::12"), "::12");
});

test("note about old router data", () => {
  const now = Date.parse("2026-01-01T01:00:00Z");
  const note = (status, ageS, reason = "timeout") => oldNoteText(
    { status, reason, updated: new Date(now - ageS * 1000).toISOString(), interval: 60 }, now);
  assert.equal(note("up", 10), "");
  assert.equal(note("down", 30), "■ Router data is less than a minute old: timeout");
  assert.equal(note("down", 300), "■ Router data is 5 min old: timeout");
  assert.equal(note("up", 7200, ""), "▲ Router data is 2h 0m old: no recent update");
});

test("rates, speeds, subnets, addresses and ages as text", () => {
  assert.deepEqual([0, 1.9e6, 2e5, undefined, 800, 42_000, 99_999, 1e5].map(rateText),
    ["0 kb/s", "1.9 Mb/s", "0.2 Mb/s", "0 kb/s", "1 kb/s", "42 kb/s", "100 kb/s", "0.1 Mb/s"]);
  assert.deepEqual([2500, 1000, 100].map(speedText), ["2.5 Gb/s", "1 Gb/s", "100 Mb/s"]);
  assert.deepEqual(["192.0.2.77/26", "127.0.0.1/1", "::1/64", "", "x/99"].map(netAddr),
    ["192.0.2.64/26", "0.0.0.0/1", "::1/64", "", "x/99"]);
  assert.deepEqual(["192.0.2.94", "", null].map(shortIp), [".94", "", ""]);
  assert.deepEqual([30, 7200, 90000, 4 * 86400].map((s) => agoText(1e6 - s, 1e6)), ["0 h", "2 h", "1 day", "4 days"]);
});

test("service facts: first three stats, else the table's row count", () => {
  const stats = [{ label: "Series", value: 7 }, { label: "Queue", value: 0 }, { label: "Missing", value: 1200 }, { label: "Old", value: 1 }];
  assert.equal(factText({ stats }), "Series 7, Queue 0, Missing 1,200");
  assert.equal(factText({ stats: [{ label: "State", value: "running" }] }), "running");
  assert.equal(factText({ stats: [], table: { columns: ["Job"], rows: [[1], [2]] } }), "Jobs 2");
  assert.equal(factText(undefined), "");
});

test("history: a change no event recorded leaves the time since unknown, and the bar ends in the current state", () => {
  const down = [{ ts: 50, from: "up", to: "down" }];
  // down, then a restart, then up: nobody saw it come back
  assert.deepEqual(segments(down, "up", 0, 100), [{ status: "unknown", left: 50, width: 49 }]);
  assert.equal(unseenChange(down, "up"), true);
  // and the reverse
  const up = [{ ts: 50, from: "down", to: "up" }];
  assert.deepEqual(segments(up, "down", 0, 100), [
    { status: "down", left: 0, width: 50 }, { status: "unknown", left: 50, width: 49 }, { status: "down", left: 99, width: 1 },
  ]);
  assert.equal(unseenChange(up, "down"), true);
  assert.equal(unseenChange(up, "up"), false);
  assert.equal(unseenChange([], "down"), false);
  // an event too close to the end still leaves room for the current state
  assert.deepEqual(segments([{ ts: 99.5, from: "up", to: "up" }], "down", 0, 100).map((s) => s.status), ["unknown", "down"]);
});

test("history: stale is only about now", () => {
  // the card's own status stays what it was; only the end of the bar is stale
  assert.deepEqual(segments([], "stale", 0, 100, "up"), [{ status: "stale", left: 99, width: 1 }]);
  assert.deepEqual(segments([], "stale", 0, 100), [{ status: "stale", left: 99, width: 1 }]);
  assert.deepEqual(segments([], "stale", 0, 100, "degraded"),
    [{ status: "degraded", left: 0, width: 99 }, { status: "stale", left: 99, width: 1 }]);
  assert.deepEqual(segments([{ ts: 50, from: "up", to: "down" }, { ts: 60, from: "down", to: "up" }], "stale", 0, 100, "up"),
    [{ status: "down", left: 50, width: 10 }, { status: "stale", left: 99, width: 1 }]);
  assert.deepEqual(segments([], "down", 0, 100, "down"), [{ status: "down", left: 0, width: 100 }]);
});

test("a sleeping wired device on a port that is up keeps its name", () => {
  const boxes = deviceBoxes({ ports: [port(1, true), port(3, true)], clients: [] }, LAB);
  assert.deepEqual(boxes.map((b) => [b.title, b.sub, b.state]),
    [["Gaming PC", "Port 1", "unknown"], ["Port 3", "No device reported", "unknown"]]);
  // unless it shows up somewhere else
  const moved = deviceBoxes({ ports: [port(1, true), port(3, true)], clients: [client("pc", "192.0.2.10", 3)] }, LAB);
  assert.deepEqual(moved.map((b) => b.title), ["Port 1", "Gaming PC"]);
});

test("the map says why there is no router data", () => {
  assert.equal(noDataText(null), "No router data yet");
  assert.equal(noDataText({ status: "unknown", reason: "not polled yet" }), "No router data yet");
  assert.equal(noDataText({ status: "down", reason: "HTTP 500" }), "Router data cannot be read: HTTP 500");
  assert.equal(noDataText({ status: "degraded", reason: "Map data unreadable (KeyError)" }),
    "Router data cannot be read: Map data unreadable (KeyError)");
});

test("search adds the services no card is named after, once each", () => {
  const lab = { groups: [{ services: [
    { title: "Caddy", container: "caddy" }, { title: "Sonarr", cards: ["sonarr"] }, { title: "Unbound", cards: ["dnssec"] },
    { title: "Falco", cards: ["falco"] }, { title: "iVentoy", container: "iventoy", link: "https://pxe" },
  ] }], links: [{ title: "iVentoy", link: "https://pxe" }, { title: "Claude", link: "https://claude.ai" },
    { title: "Plain", link: "http://no" }] };
  const got = searchExtras(lab, ["Sonarr", "DNSSEC", "Falco 24h"]);
  assert.deepEqual(got.map((i) => [i.title, Boolean(i.service), i.link]), [["Caddy", true, undefined],
    ["Unbound", true, undefined], ["iVentoy", true, undefined], ["Claude", false, "https://claude.ai"]]);
  assert.deepEqual(searchExtras(null, []), []);
});

test("snapped lines have both edges on whole device pixels,", () => {
  for (const dpr of [1, 1.1, 1.25, 1.5, 2]) for (const width of [1, 1.6, 2.5, 3, 4, 7, 9]) {
    const w = snapWidth(width, dpr), c = snapLine(203.203125, width, dpr);
    for (const edge of [c - w / 2, c + w / 2]) {
      const px = edge * dpr;
      assert.ok(Math.abs(px - Math.round(px)) < 1e-6, `${dpr} ${width}: ${px}`);
    }
    assert.ok(Math.abs(c - 203.203125) <= 0.5 / dpr + 1e-9);
  }
  assert.equal(snapWidth(0.2, 1), 1);
});

test("dot offset on a dotted line hops from dot to dot", () => {
  assert.deepEqual([0, 400, 500, 1100, 1999].map((ms) => dashOffset(ms, 2, 7)), [0, 0, -7, -14, -21]);
});

test("a cable never ends in the rounded corner of a panel's tab", () => {
  assert.equal(besideTab(300, 256, 400), 300); // clear of the tab
  assert.equal(besideTab(237, 256, 400), 264); // moves past it
  assert.equal(besideTab(406, 428, 417), 402); // no room beside it: onto the tab's flat top
  assert.equal(besideTab(150, 256, 400), 150); // already on the flat top
});

test("dot offset: one 26 px period per flow time", () => {
  assert.deepEqual([0, 500, 1000, 2000, 2500].map((ms) => dashOffset(ms, 2)), [0, -6.5, -13, 0, -6.5]);
});
