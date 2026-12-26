// Pure logic for the network map. No DOM here, so node --test can cover it. Names pass through unchanged.
import { ageSeconds, dayLabel, durationText, effectiveStatus, formatValue, statusMark } from "./status.js";

export function cableWidth(mbps) {
  if (mbps >= 10000) return 9;
  if (mbps >= 2500) return 7;
  if (mbps >= 1000) return 4;
  return mbps > 0 ? 2.5 : 0;
}

// Seconds a dot takes to travel a cable; null means no dots.
export function flowSeconds(bps) {
  if (!(bps >= 1000)) return null;
  return Math.round(Math.min(5, Math.max(0.8, 5 - 0.9 * Math.log10(bps / 1e4))) * 10) / 10;
}

// A line is sharp when both its edges fall on whole device pixels. The drawing itself starts on one.
export const snapWidth = (width, dpr) => Math.max(1, Math.round(width * dpr)) / dpr;
export function snapLine(at, width, dpr) {
  const half = snapWidth(width, dpr) * dpr / 2;
  return (Math.round(at * dpr - half) + half) / dpr;
}

// x for a cable's end on a panel whose tab ends at tabRight: beside the tab if there is room, else on its flat top.
export function besideTab(x, tabRight, maxX) {
  if (x >= tabRight + 6 || x <= tabRight - 24) return x;
  return tabRight + 8 <= maxX ? tabRight + 8 : tabRight - 26;
}

export function orthPath(a, b, laneY, radius = 9) {
  if (a.x === b.x) return `M${a.x} ${a.y}V${b.y}`;
  const dx = Math.sign(b.x - a.x), d1 = Math.sign(laneY - a.y), d2 = Math.sign(b.y - laneY);
  const r = Math.min(radius, Math.abs(b.x - a.x) / 2, Math.abs(laneY - a.y), Math.abs(b.y - laneY));
  return `M${a.x} ${a.y}V${laneY - d1 * r}Q${a.x} ${laneY} ${a.x + dx * r} ${laneY}`
    + `H${b.x - dx * r}Q${b.x} ${laneY} ${b.x} ${laneY + d2 * r}V${b.y}`;
}

// Lane y per link. No crossings as long as the targets keep the order of the sources.
export function assignLanes(links, bottomY, gap) {
  const all = links ?? [];
  const lanes = [];
  for (const dir of [1, -1]) { // 1: going right or straight, -1: going left
    all.map((l, i) => ({ ...l, i }))
      .filter((l) => (l.bx >= l.ax ? 1 : -1) === dir)
      .sort((p, q) => dir * (p.ax - q.ax))
      .forEach((l, k) => { lanes[l.i] = bottomY - k * gap; });
  }
  return lanes;
}

const BANDS = ["5", "2.4", "6"];
const devices = (n) => `${n} ${n === 1 ? "device" : "devices"}`;

export function deviceBoxes(topology, homelab) {
  const all = topology?.clients ?? [];
  const ports = [...(topology?.ports ?? [])].sort((a, b) => a.n - b.n);
  const wired = homelab?.wired ?? [];
  const serverIp = homelab?.server?.ip;
  const isServer = (c) => Boolean(serverIp) && c.ip === serverIp;
  const serverPort = all.find(isServer)?.port;
  const clients = all.filter((c) => !isServer(c)); // the server has its own panel
  const unported = clients.filter((c) => c.port == null && c.band == null);
  const upPorts = new Set(ports.filter((p) => p.up).map((p) => p.n));
  const cabledIps = new Set([...clients.filter((c) => upPorts.has(c.port)), ...unported].map((c) => c.ip).filter(Boolean));
  const boxes = [];

  for (const p of ports) {
    if (p.wan || p.n === undefined) continue;
    const here = clients.filter((c) => c.port === p.n);
    if (p.n === serverPort && !here.length) continue; // only the server is on it
    const on = p.up ? here : [];
    let known = on.length < 2 ? wired.find((w) => w.ip && here.some((c) => c.ip === w.ip)) : undefined;
    if (!on.length) known ??= wired.find((w) => w.port === p.n && !cabledIps.has(w.ip));
    if (!p.up && !known) continue;
    boxes.push({
      key: `port-${p.n}`,
      title: known?.title ?? (on.length === 1 ? on[0].name || "No name" : `Port ${p.n}`),
      sub: on.length > 1 ? devices(on.length) : known || on.length ? `Port ${p.n}` : "No device reported",
      port: p.n, band: null,
      state: !p.up ? "off" : on.length ? "up" : "unknown",
      ...(p.up && !on.length && known ? { asleep: true } : {}), // hand-named, port up, nothing reported
      clients: on,
      bps: p.up ? p.bps ?? 0 : 0,
      mbps: p.up ? p.mbps ?? 0 : 0,
    });
  }

  if (unported.length) {
    boxes.push({
      key: "port-unknown", title: "Cabled", sub: "Port not reported", port: null, band: null, state: "up",
      clients: unported, bps: 0, mbps: 0,
    });
  }

  for (const band of BANDS) {
    const on = clients.filter((c) => c.band === band);
    if (!on.length) continue;
    boxes.push({
      key: `wifi-${band}`, title: `Wi-Fi ${band} GHz`, sub: devices(on.length), port: null, band, state: "up",
      clients: on,
      bps: topology.radios?.find((r) => r.band === band)?.bps ?? 0,
      mbps: 0, // a radio has no link speed
    });
  }
  return boxes;
}

const STATES = new Set(["up", "degraded", "stale", "down", "unknown"]);
const state = (s) => (STATES.has(s) ? s : "unknown");

// The card changed without an event saying so: the first report after a restart is not an event.
export function unseenChange(events, status) {
  const last = events?.[events.length - 1];
  return Boolean(last) && state(last.to) !== state(status);
}

// The unhealthy stretches of the from..to window, as percentages. events: one card's changes, oldest first.
// status is what the card shows now; recorded is its own status, which differs when it only shows as stale.
export function segments(events, status, from, to, recorded = status) {
  const list = events ?? [];
  const stale = state(recorded) === "stale"; // silence says nothing about the past
  const own = stale ? "up" : state(recorded);
  const starts = list.length
    ? [[from, state(list[0].from)], ...list.map((e) => [e.ts, state(e.to)])]
    : [[from, own]];
  const since = Math.max(from, starts[starts.length - 1][0]);
  const tail = Math.max(to - (to - from) / 100, (since + to) / 2); // the sliver that shows the current state
  if (!stale && unseenChange(list, recorded)) { // when it changed is not known
    starts[starts.length - 1][1] = "unknown";
    starts.push([tail, own]);
  }
  if (state(status) === "stale") starts.push([tail, "stale"]);
  const spans = [];
  starts.forEach(([ts, s], i) => {
    const start = Math.max(from, ts), end = Math.min(to, starts[i + 1]?.[0] ?? to);
    if (s === "up" || end <= start) return;
    const last = spans[spans.length - 1];
    if (last?.status === s && last.end === start) last.end = end;
    else spans.push({ status: s, start, end });
  });
  return spans.map((s) => ({
    status: s.status, left: ((s.start - from) * 100) / (to - from), width: ((s.end - s.start) * 100) / (to - from),
  }));
}

// One line per second and new state, in the order given.
export function mergeEvents(events) {
  const lines = new Map();
  for (const e of events ?? []) {
    const key = `${e.ts} ${e.to}`;
    if (!lines.has(key)) lines.set(key, { ts: e.ts, titles: [], to: e.to, reasons: new Set() });
    const line = lines.get(key);
    line.titles.push(e.title);
    if (e.reason) line.reasons.add(e.reason);
  }
  return [...lines.values()].map(({ reasons, ...line }) => ({ ...line, reason: [...reasons].join(", ") }));
}

export function searchItems(query, items) {
  const q = String(query ?? "").trim().toLowerCase();
  const rank = (item) => String(item.title ?? "").toLowerCase().indexOf(q);
  const hits = (items ?? []).filter((i) => rank(i) >= 0);
  return [...hits.filter((i) => rank(i) === 0), ...hits.filter((i) => rank(i) > 0)];
}

// Search entries homelab.json adds: services no card is named after (they open their dialog), then the other links.
export function searchExtras(lab, cardTitles) {
  const named = cardTitles.map((t) => String(t).toLowerCase());
  const services = (lab?.groups ?? []).flatMap((g) => g.services)
    .filter((s) => !(s.cards?.length && named.some((t) => t.includes(s.title.toLowerCase()))))
    .map((s) => ({ title: s.title, icon: s.icon, service: s }));
  const taken = new Set(services.map((s) => s.title));
  const links = (lab?.links ?? []).filter((l) => l.link?.startsWith("https://") && !taken.has(l.title))
    .map((l) => ({ title: l.title, icon: l.icon, link: l.link }));
  return [...services, ...links];
}

const isObj = (v) => Boolean(v) && typeof v === "object" && !Array.isArray(v);
const isText = (v) => typeof v === "string";
const list = (v, ok) => v === undefined || (Array.isArray(v) && v.every(ok));
// The fields the page calls string methods on, or walks as a list.
const isPart = (e) => isObj(e) && ["link", "icon", "card", "address"].every((k) => e[k] === undefined || isText(e[k]))
  && list(e.cards, isText);
const isEntry = (e) => isPart(e) && isText(e.title);

// homelab.json is hand-edited: anything the page would trip over sends it to the fallback instead.
export function validLab(lab) {
  return isObj(lab) && isObj(lab.server) && isText(lab.server.title) && list(lab.server.hardware, isPart)
    && Array.isArray(lab.groups)
    && lab.groups.every((g) => isEntry(g) && Array.isArray(g.services) && g.services.every(isEntry))
    && ["wired", "cloud", "open"].every((k) => list(lab[k], isEntry))
    && list(lab.links, (l) => isEntry(l) && isText(l.link))
    && list(lab.pipeline, (step) => Array.isArray(step) && step.every(isText)) && list(lab.pipeline_labels, isText);
}

export function fallbackLab(tab) {
  return {
    server: { title: "homesrv", card: "homesrv", hardware: [] },
    groups: (tab?.sections ?? []).map((s) => ({
      title: s.label, services: s.cards.map((c) => ({ title: c.title, cards: [c.id] })),
    })),
  };
}

const WORST_FIRST = ["down", "degraded", "stale", "unknown", "up"];

// The worst state among some cards, with the card it came from.
export function worstState(ids, cards, nowMs) {
  return ids.map((id) => {
    const card = cards.get(id);
    if (!card) return { status: "unknown", reason: "no data yet", title: id };
    const status = effectiveStatus(card, nowMs);
    const reason = status === "up" ? "" : card.reason || (status === "stale" ? "no recent update" : "");
    return { status, reason, title: card.title };
  }).reduce((worst, s) => (WORST_FIRST.indexOf(s.status) < WORST_FIRST.indexOf(worst.status) ? s : worst));
}

export function serviceState(service, cards, containers, nowMs) {
  if (service.cards?.length) return worstState(service.cards, cards, nowMs);
  const found = containers?.[service.container];
  if (found === undefined) {
    // Only a container list that has something in it can say that this one is off.
    return service.on_demand && Object.keys(containers ?? {}).length
      ? { status: "off", reason: "started by hand when needed" } : { status: "unknown", reason: "container not listed" };
  }
  if (found === "running" || found === "healthy") return { status: "up", reason: "" };
  return { status: found === "unhealthy" ? "degraded" : "down", reason: `container ${found}` };
}

export function factText(card) {
  const stats = (card?.stats ?? []).slice(0, 3)
    .map((s) => (s.label === "State" ? formatValue(s.value) : `${s.label} ${formatValue(s.value)}`));
  if (stats.length) return stats.join(", ");
  return card?.table ? `${card.table.columns[0]}s ${card.table.rows.length}` : "";
}

export const rateText = (bps) => ((bps || 0) < 1e5
  ? `${Math.round((bps || 0) / 1000)} kb/s` : `${(bps / 1e6).toFixed(1)} Mb/s`);
export const speedText = (mbps) => (mbps >= 1000 ? `${mbps / 1000} Gb/s` : `${mbps} Mb/s`);
// ".94" for IPv4; an IPv6 address has no short form, so it stays whole.
export const shortIp = (ip) => (!ip ? "" : String(ip).includes(":") ? String(ip) : `.${String(ip).split(".").pop()}`);

// The router reports its own address with the prefix; show the network's. Anything but IPv4 passes through.
export function netAddr(subnet) {
  const m = /^(\d+)\.(\d+)\.(\d+)\.(\d+)\/(\d+)$/.exec(subnet ?? "");
  if (!m || m[5] > 32) return subnet ?? "";
  const bits = Number(m[5]);
  const addr = m.slice(1, 5).reduce((n, part) => n * 256 + Number(part), 0);
  const base = addr - (addr % 2 ** (32 - bits));
  return `${[24, 16, 8, 0].map((s) => Math.floor(base / 2 ** s) % 256).join(".")}/${bits}`;
}

export function agoText(thenSec, nowSec) {
  const hours = Math.max(0, Math.floor((nowSec - thenSec) / 3600));
  if (hours < 24) return `${hours} h`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "1 day" : `${days} days`;
}

export const forwardText = (f) => [f.proto?.toUpperCase(), f.port].filter(Boolean).join(" ") || "on";

export function uptimeText(sec) {
  if (sec === null || sec === undefined) return "—";
  const days = Math.floor(sec / 86400);
  return days ? `up ${days} ${days === 1 ? "day" : "days"}` : `up ${durationText(sec)}`;
}

export function signalText(dbm) {
  if (dbm === null || dbm === undefined) return "";
  return `${dbm < -80 ? "weak " : ""}−${Math.abs(dbm)} dBm`;
}

export function lastSeenText(sec, nowMs) {
  const time = new Date(sec * 1000).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const day = dayLabel(sec, nowMs);
  return day === "Today" ? time : `${day} ${time}`;
}

// Empty while the router data is current.
export function oldNoteText(topology, nowMs) {
  const status = effectiveStatus(topology, nowMs);
  if (status === "up") return "";
  const age = ageSeconds(topology.updated, nowMs);
  const old = age === null ? "old" : age < 60 ? "less than a minute old"
    : `${age < 3600 ? `${Math.floor(age / 60)} min` : durationText(age)} old`;
  return `${statusMark(status).shape} Router data is ${old}: ${topology.reason || "no recent update"}`;
}

// What the map says while it has no router data at all.
export function noDataText(topology) {
  return ["down", "degraded", "stale"].includes(topology?.status) && topology.reason
    ? `Router data cannot be read: ${topology.reason}` : "No router data yet";
}

// stroke-dashoffset of a cable's dots: one dash period (1 + 25 px) every `seconds`.
// hop: px between the dots of a dotted line; every fourth is lit, and the light hops from dot to dot.
export function dashOffset(nowMs, seconds, hop = 0) {
  const px = (hop ? 4 * hop : 26) * ((nowMs / 1000 / seconds) % 1);
  return 0 - (hop ? Math.floor(px / hop) * hop : px);
}
