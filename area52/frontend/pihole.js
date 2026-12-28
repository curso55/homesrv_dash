// The Pi-hole tab. One filter drives everything: a click on a device, a domain or a bar narrows the whole page.
import { statusMark, effectiveStatus, ageText } from "./status.js";
import { node, text, button, put, fold, sv, colored } from "./overview-dom.js";
import {
  SLOT_S, merge, deviceName, passes, isFiltered, isBlocked, totals, rank, bars, lines, oddity, reason, verdictText, looksLikeDomain,
} from "./pihole-data.js";

const LINES = 30;
const VERDICT_MS = 60000; // rules can change on Pi-hole's own page
const LONG_MS = 600000; // the 7 and 30 day bars are kept this long
const KINDS = { b: ["Blocked", "b"], x: ["Blocked", "b"], c: ["From memory", "c"], f: ["Looked up", "f"] };
const PARTS = [["Blocked", "--vio"], ["From memory", "--teal"], ["Looked up", "--blue"]]; // as in a bar
const NONE = { dev: null, dom: null, slot: null, kind: "all", q: "" };

let rows = [];
let names = {}; // ip -> name
let about = null; // the newest answer without its rows
let failed = null; // why the last request gave nothing
let asking = false;
let cards = {};
let filter = { ...NONE };
let view = { range: "24h", tops: "blocked", open: null, most: LINES };
let long = {}; // range -> { at, step, bars }
let verdicts = new Map(); // domain -> { at, v }: a verdict, or a text when it could not be had
let shownVerdict; // what the open line says now
let ui = null; // the parts of the page, while it is on screen

const num = (n) => n.toLocaleString("en-US");
const share = (a, b) => (b ? `${((100 * a) / b).toFixed(1)}%` : "—");
const time = (t, more) => new Date(t * 1000).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", ...more });
const day = (t) => new Date(t * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric" });
const keyOf = (r) => `${r[0]}-${r[1]}`; // ids alone can start again after a restart of Pi-hole
const called = (ip) => deviceName(ip, names[ip]);
const width = (e, pct) => { e.style.setProperty("width", `${Math.min(100, pct)}%`); return e; };

async function request(url) {
  const r = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(20000) }); // the first answer is a whole day
  if (r.ok) return r.json();
  const detail = (await r.json().catch(() => ({}))).detail;
  throw new Error(typeof detail === "string" ? detail : `HTTP ${r.status}`);
}
const failure = (err) => (err.name === "TimeoutError" ? "no answer in time" : err instanceof TypeError ? "AREA52 can't be reached" : err.message);

async function refresh() {
  if (asking) return;
  asking = true;
  try {
    const { rows: _, domains: __, devices, ...rest } = await request(`api/pihole?since=${about?.upto ?? 0}`)
      .then((a) => { rows = merge(rows, a); return a; });
    for (const d of devices) names[d.ip] = d.name;
    about = rest;
    failed = null;
    for (const [d, { v }] of verdicts) if (typeof v === "string") verdicts.delete(d); // could not be had, ask again
  } catch (err) {
    failed = failure(err);
  }
  asking = false;
  draw();
}

function set(change) {
  filter = { ...filter, ...change };
  verdicts = new Map(); // rules can change on Pi-hole's own page: ask again
  view = { ...view, open: null, most: LINES };
  if (view.range !== "24h") view.range = "24h"; // only the last day can be filtered
  draw(true);
}
function show(change) {
  view = { ...view, ...change };
  draw(true);
}

async function loadLong(range) {
  try {
    long[range] = { at: Date.now(), ...await request(`api/pihole/history?range=${range}`) };
  } catch (err) {
    long[range] = { ...long[range], busy: false, at: Date.now() - LONG_MS + 30000, failed: failure(err) }; // next try in 30 s
  }
  draw();
}

async function look(domain) {
  const had = verdicts.get(domain);
  if (had && Date.now() - had.at < VERDICT_MS) return;
  const mine = { at: Date.now(), v: had?.v ?? null }; // null: on its way
  verdicts.set(domain, mine);
  let v;
  try { v = await request(`api/pihole/domain?name=${encodeURIComponent(domain)}`); } catch (err) { v = failure(err); }
  if (verdicts.get(domain) !== mine) return; // asked again meanwhile
  if (JSON.stringify(v) !== JSON.stringify(mine.v)) mine.v = v; // the same answer must not move an open list
  draw();
}

/* parts of the page */

const chip = (key, on, act, label) => {
  const b = button("chip", key, act, label);
  b.setAttribute("aria-pressed", String(on));
  return b;
};
const tile = (label, value, sub, pct) => node("div", "hw", text("span", "s", label), text("b", "", value), text("span", "s", sub),
  pct === undefined ? null : node("span", "bar", width(node("i"), pct)));

function state() {
  if (!about) return failed ? ["unknown", "Unknown", `Pi-hole can't be read: ${failed}`] : ["unknown", "Loading", "reading the last 24 hours"];
  if (failed) return ["unknown", "Unknown", `Pi-hole can't be read: ${failed}. Below: as of ${time(about.upto)}`];
  if (about.blocking === "enabled") return ["up", "Blocking", about.gravity === null ? "" : `${num(about.gravity)} domains on ${about.lists?.filter((l) => l.on && !l.allow).length ?? "your"} lists`];
  if (about.blocking === "disabled") return ["degraded", about.until ? "Paused" : "Off", `nothing is blocked, ${about.until ? `back on at ${time(about.until)}` : "until it is switched on in Pi-hole"}`];
  return ["down", "Not working", `Pi-hole says: ${about.blocking}`];
}

function head(now, sum, all, odd) {
  const [mark, word, sub] = now;
  const sign = text("span", `mark-${mark}`, statusMark(mark).shape);
  sign.setAttribute("aria-hidden", "true");
  const some = isFiltered(filter);
  return [node("div", "hrow",
    node("div", "", node("p", "jo", sign, " ", word), text("p", "s", sub)),
    node("div", "", text("p", "lab", "Worth knowing"), odd
      ? button("", "odd", () => set({ ...NONE, dev: odd.dev, dom: odd.dom }), text("b", "", `${called(odd.dev)} keeps asking for one blocked address`),
        text("span", "s", ` ${num(odd.times)} times in 24 hours, ${odd.share}% of all blocks. `), text("span", "s go2", "Show them"))
      : text("span", "s", all ? "Nothing stands out" : "—"))),
  node("div", "hwr five",
    tile(some ? "Lookups, filtered" : "Lookups, 24 h", about ? num(sum.all) : "—", !about ? "not known" : some ? `of ${num(all)} in all` : `from ${sum.devices} devices`),
    tile("Blocked", share(sum.blocked, sum.all), about ? `${num(sum.blocked)} lookups` : "not known", sum.all ? (100 * sum.blocked) / sum.all : 0),
    tile("From memory", share(sum.memory, sum.all), "answered at once", sum.all ? (100 * sum.memory) / sum.all : 0),
    tile("Different domains", about ? num(sum.domains) : "—", "asked for"),
    tile("Lookup time", about?.answer_ms == null ? "—" : `${about.answer_ms} ms`, "when not in memory"))];
}

function filterBar() {
  const f = filter;
  const part = (key, label, change_) => button("chip", `drop-${key}`, () => set(change_), `${label}  ✕`);
  return [text("span", "s", "Showing only"),
    f.dev !== null && part("dev", called(f.dev), { dev: null }), f.dom !== null && part("dom", f.dom, { dom: null }),
    f.slot !== null && part("slot", `${time(f.slot)} to ${time(f.slot + SLOT_S)}`, { slot: null }),
    f.kind !== "all" && part("kind", f.kind, { kind: "all" }), f.q && part("q", `“${f.q}”`, { q: "" }),
    button("btn", "drop-all", () => set(NONE), "Show everything")];
}

const HINT = { "24h": "Click a bar to see only those ten minutes. With the keyboard: arrow keys", "7d": "Filters work on the last 24 hours", "30d": "Filters work on the last 24 hours" };

function chart(data, range, slot, problem) {
  const chips = node("div", "chips", ["24h", "7d", "30d"].map((r) => chip(`range-${r}`, r === range, () => {
    if (r !== "24h") filter = { ...filter, slot: null };
    show({ range: r });
  }, r)));
  const legend = node("div", "lg s", PARTS.map(([label, color]) => node("span", "", colored(node("i"), color), label)));
  const top = node("div", "phtop", legend, chips);
  if (!data.length) return [top, text("p", "s", problem ? `Can't be read: ${problem}` : "Loading")];
  const W = 1000, H = 190, w = W / data.length;
  const max = Math.max(1, ...data.map((b) => b[1] + b[2] + b[3]));
  const step = range === "24h" ? SLOT_S : long[range].step;
  const label = (b) => (range === "24h" ? `${time(b[0])} to ${time(b[0] + step)}` : `${day(b[0])}, ${time(b[0])} to ${time(b[0] + step)}`);
  const words = (b) => `${label(b)}: ${num(b[1] + b[2] + b[3])} lookups, ${num(b[1])} blocked`;
  const picked = data.find((b) => b[0] === slot);
  const tip = text("p", "s tip", picked ? words(picked) : HINT[range]);
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img",
    "aria-label": `Lookups over ${{ "24h": "24 hours", "7d": "7 days", "30d": "30 days" }[range]}${picked ? `. Selected: ${words(picked)}` : ""}` });
  data.forEach((b, i) => {
    let y = H;
    for (const part of [3, 2, 1]) {
      const h = (b[part] / max) * (H - 6);
      y -= h;
      if (h) svg.append(sv("rect", { x: i * w + w * 0.1, y, width: w * 0.8, height: h, class: `p${part}` }));
    }
    if (b[0] === slot) svg.append(sv("rect", { x: i * w, y: 0, width: w, height: H, class: "sel" }));
    const hit = sv("rect", { x: i * w, y: 0, width: w, height: H, class: "hit" });
    hit.addEventListener("pointerenter", () => { tip.textContent = words(b); });
    if (range === "24h") hit.addEventListener("click", () => set({ slot: slot === b[0] ? null : b[0] }));
    svg.append(hit);
  });
  svg.addEventListener("pointerleave", () => { tip.textContent = picked ? words(picked) : HINT[range]; });
  if (range === "24h") {
    svg.setAttribute("tabindex", "0");
    svg.dataset.key = "chart";
    svg.addEventListener("keydown", (e) => {
      const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (e.key === "Escape" && slot !== null) set({ slot: null });
      if (!move) return;
      e.preventDefault();
      const at = data.findIndex((b) => b[0] === slot);
      set({ slot: data[Math.min(data.length - 1, Math.max(0, (at < 0 ? data.length - 1 : at) + move))][0] });
    });
  }
  const marks = [0, 0.25, 0.5, 0.75, 1].map((x) => data[Math.min(data.length - 1, Math.round(x * (data.length - 1)))][0]);
  return [top, node("div", "cht", svg, node("div", "ax m d", marks.map((t) => text("span", "", range === "24h" ? time(t) : day(t))))), tip];
}

function verdictOf(domain, row) {
  const v = verdicts.get(domain)?.v;
  if (!v) return text("p", "s", "Asking Pi-hole…");
  if (typeof v === "string") return text("p", "s", `Pi-hole can't tell: ${v}`);
  return text("p", "", verdictText(v, row, about?.blocking === "disabled"));
}

function details(row, all) {
  const [, , domain, ip] = row;
  const same = all.filter((r) => r[2] === domain);
  const devices = rank(same, 3, 3);
  const others = new Set(same.map((r) => r[3])).size - devices.length;
  return node("div", "why2", text("p", "", reason(row, about?.lists)),
    text("p", "s", `Asked ${num(same.length)} times in 24 hours: ${devices.map((d) => `${called(d.id)} ${num(d.all)}`).join(", ")}${others > 0 ? ` and ${others} more` : ""}`),
    verdictOf(domain, row), node("div", "ctl", button("btn", "only-dom", () => set({ dom: domain, q: "" }), "Only this domain"),
      button("btn", "only-dev", () => set({ dev: ip }), `Only ${called(ip)}`)));
}

function list(found, all) {
  if (!found.lines.length) return text("p", "s", about ? "Nothing matches. Remove a filter above." : "—");
  return [found.lines.map(({ row, times }) => {
    const [t, , domain, ip, kind] = row, id = keyOf(row);
    const open = view.open === id;
    const [word, cls] = KINDS[kind];
    const b = button("lk", `lk-${id}`, () => { if (!open) verdicts.delete(domain); show({ open: open ? null : id }); },
      text("span", "m d", time(t, { second: "2-digit" })), text("span", `k ${cls}`, word),
      node("span", "dm", domain, times > 1 ? text("span", "s", `  ×${times}`) : null), text("span", "d dv", called(ip)), text("span", "d ar2", open ? "▾" : "▸"));
    b.setAttribute("aria-expanded", String(open));
    return [b, open ? details(row, all) : null];
  }), found.more ? button("more", "more", () => show({ most: view.most + 50 }), "Show 50 more") : null].flat(Infinity);
}

function ranking(items, name, chosen, key, pick) {
  const top = items[0]?.all ?? 1;
  return items.map((x) => {
    const b = button("rk", `${key}-${x.id}`, () => pick(chosen === x.id ? null : x.id),
      node("span", "rl", text("span", "n", name(x.id)), text("span", "m d", num(x.all))),
      node("span", "two", width(node("i", "p1"), (100 * x.blocked) / top), width(node("i", "p3"), (100 * (x.all - x.blocked)) / top)));
    b.title = `${name(x.id)}: ${num(x.all)} lookups, ${share(x.blocked, x.all)} blocked`;
    b.setAttribute("aria-pressed", String(chosen === x.id));
    return b;
  });
}

const note = (color, name, right, sub) => colored(node("div", "nw", node("div", "", text("b", "", name), text("span", "m", right)), text("span", "s", sub)), color);

function lists(all) {
  if (!about?.lists) return [text("h2", "", "Lists"), text("p", "s", about ? "Not known" : "—")];
  const hits = new Map();
  for (const r of all) if (isBlocked(r)) hits.set(r[5], (hits.get(r[5]) ?? 0) + 1);
  const newest = Math.max(...about.lists.map((l) => l.updated));
  return [text("h2", "", "Lists"), text("p", "s", newest > 0 ? `Updated ${day(newest)}, ${time(newest)}. Blocks in 24 hours on the right` : "Never updated"),
    [...about.lists].sort((a, b) => b.number - a.number).map((l) => node("div", "ls", text("span", "", l.name), text("span", "m d", num(l.number)),
      text("span", `s ${l.on && !l.ok ? "tone-warn" : ""}`, !l.on ? "switched off" : l.ok ? l.what : "▲ last update failed"),
      text("span", "s", l.allow ? "allow list" : hits.get(l.rule) ? num(hits.get(l.rule)) : "none")))].flat();
}

function health(link) {
  const dns = cards.dnssec;
  const s = dns ? effectiveStatus(dns, Date.now()) : "unknown";
  const messages = about?.messages;
  return [text("h2", "", "Health"),
    note(s === "up" ? "--teal" : s === "unknown" ? "--dim" : "--warn", "DNSSEC", s === "up" ? "checked" : statusMark(s).label, s === "up" ? "forged answers are refused" : dns?.reason || "not known"),
    note(about?.newer ? "--warn" : about?.version ? "--teal" : "--dim", "Pi-hole", about?.version ?? "—", about?.newer ? `${about.newer} is available` : about?.version ? "version" : "not known"),
    !messages ? note("--dim", "Messages", "—", "not known") : messages.length
      ? messages.map((m) => note("--warn", "Message", ageText(Math.max(0, Math.round(about.now - m.at))), m.text)) : note("--teal", "Messages", "none", "Pi-hole has nothing to report"),
    link && node("p", "jl", Object.assign(text("a", "", "Pi-hole's own page ↗"), { href: link, target: "_blank", rel: "noopener noreferrer" }))].flat();
}

/* drawing */

function build(root) {
  verdicts = new Map(); // back on this tab, perhaps after a change on Pi-hole's own page
  const part = (cls) => node("div", cls);
  ui = Object.fromEntries(["head", "chart", "verdict", "list", "devs", "tops"].map((k) => [k, part("")]));
  ui.lists = node("section", "box");
  ui.health = node("section", "box");
  ui.flt = node("div", "flt");
  ui.find = node("input", "find");
  Object.assign(ui.find, { type: "search", value: filter.q, placeholder: "Find a domain, or type a full one to see if it is blocked", autocomplete: "off", spellcheck: false });
  ui.find.setAttribute("aria-label", ui.find.placeholder);
  let wait;
  ui.find.addEventListener("input", () => {
    clearTimeout(wait);
    wait = setTimeout(() => ui && set({ q: ui.find.value.trim().toLowerCase().replace(/^https?:\/\//, "").replace(/[/:].*$/, "") }), 250);
  });
  ui.kinds = part("chips");
  ui.headFold = fold("pihole", "Pi-hole", "DNS filter for the whole house", "--off", null, ui.head);
  ui.chartFold = fold("traffic", "Traffic", "", "--blue", null, ui.chart);
  ui.listFold = fold("lookups", "Lookups", "", "--teal", null, node("div", "phtop", ui.find, ui.kinds), ui.verdict, ui.list);
  root.replaceChildren(node("div", "jv ph",
    node("div", "jm", node("div", "", ui.headFold), ui.flt, node("div", "", ui.chartFold), node("div", "", ui.listFold)),
    node("div", "js", node("section", "box", text("h2", "", "Devices"), text("p", "s", "Violet is blocked. Click one to follow it"), ui.devs),
      node("section", "box", ui.tops), ui.lists, ui.health)));
  ui.root = root.firstChild;
}

const subtitle = (f, words) => { f.querySelector(".tabb span").textContent = words; };
const pointing = () => matchMedia("(hover: hover)").matches && ui.list.matches(":hover");

// asked: the user did something. Otherwise the list keeps still while a line is open or under the pointer.
function draw(asked) {
  if (!ui?.root.isConnected) return;
  const shown = rows.filter((r) => passes(r, filter));
  const now = state();
  colored(ui.headFold, { up: "--teal", degraded: "--warn", down: "--bad", unknown: "--off" }[now[0]]);
  const sum = totals(shown), odd = oddity(rows);
  put(ui.head, [now, sum, rows.length, odd, about?.answer_ms, isFiltered(filter), names], () => head(now, sum, rows.length, odd));
  ui.flt.hidden = !isFiltered(filter);
  put(ui.flt, [filter, names], filterBar);

  const range = view.range;
  if (range !== "24h" && Date.now() - (long[range]?.at ?? 0) > LONG_MS && !long[range]?.busy) {
    long[range] = { ...long[range], busy: true };
    loadLong(range);
  }
  const data = range === "24h" ? (about ? bars(rows.filter((r) => passes(r, filter, "slot")), about.upto) : []) : long[range]?.bars ?? [];
  const problem = range === "24h" ? failed : long[range]?.failed;
  put(ui.chart, [data, range, filter.slot, data.length ? null : problem], () => chart(data, range, filter.slot, problem));
  subtitle(ui.chartFold, { "24h": "last 24 hours, per 10 minutes", "7d": "last 7 days, per hour", "30d": "last 30 days, per 4 hours" }[range]);

  subtitle(ui.listFold, isFiltered(filter) ? `${num(sum.all)} match` : "newest first");
  if (document.activeElement !== ui.find) ui.find.value = filter.q;
  put(ui.kinds, filter.kind, () => [["all", "All"], ["blocked", "Blocked"], ["allowed", "Allowed"]].map(([k, l]) => chip(`kind-${k}`, filter.kind === k, () => set({ kind: k }), l)));
  const domain = filter.dom ?? (looksLikeDomain(filter.q) ? filter.q : null);
  if (domain) look(domain);
  const newest = domain && rows.findLast((r) => r[2] === domain); // shows a block that the lists alone do not explain
  put(ui.verdict, [domain, verdicts.get(domain)?.v, newest?.[4], about?.blocking], () => domain && node("div", "ver", text("b", "", domain), verdictOf(domain, newest)));
  const opened = view.open !== null && rows.findLast((r) => keyOf(r) === view.open);
  if (opened) look(opened[2]);
  const answered = opened && verdicts.get(opened[2])?.v !== shownVerdict;
  if (asked || answered || (view.open === null && !pointing())) {
    shownVerdict = opened ? verdicts.get(opened[2])?.v : undefined;
    const found = lines(shown, view.most);
    const open = found.lines.find((l) => keyOf(l.row) === view.open)?.row;
    put(ui.list, [found, view.open, open && verdicts.get(open[2])?.v, names, Boolean(about), about?.blocking], () => list(found, rows));
  }
  const devices = rank(rows.filter((r) => passes(r, filter, "dev")), 3, 20);
  put(ui.devs, [devices, filter.dev, names], () => ranking(devices, called, filter.dev, "dev", (dev) => set({ dev })));
  const tops = rank(rows.filter((r) => passes(r, { ...filter, kind: view.tops }, "dom")), 2, 10);
  put(ui.tops, [tops, filter.dom, view.tops, Boolean(about)], () => [node("div", "phtop", text("h2", "", "Domains"),
    node("div", "chips", [["blocked", "Blocked"], ["allowed", "Allowed"]].map(([k, l]) => chip(`tops-${k}`, view.tops === k, () => show({ tops: k }), l)))),
    tops.length ? ranking(tops, (d) => d, filter.dom, "dom", (dom) => set({ dom })) : text("p", "s", about ? "None" : "—")].flat());
  put(ui.lists, [about?.lists, about?.upto], () => lists(rows));
  put(ui.health, [about?.version, about?.newer, about?.messages, Math.floor((about?.now ?? 0) / 60), cards.dnssec], () => health(cards.pihole?.link));
}

// Called with every poll while the tab is on screen.
export function renderPihole(root, data) {
  cards = Object.fromEntries(data.sections[0].cards.map((c) => [c.id, c]));
  const back = !ui?.root.isConnected;
  if (back) build(root);
  draw(back);
  refresh();
}
