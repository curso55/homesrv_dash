// DOM rendering + polling. Every upstream string goes through textContent, never HTML parsing.
import {
  resolveTab, ageSeconds, effectiveStatus, ageText, formatValue, nextFailures, bannerText,
  cardKey, seriesData, statusMark, pillState, attentionTotal, titleText, faviconFor, dataAge, sinceText, keyToTab,
  VITALS, vitalValue, sparkPath, sparkLast, sparkDelta, deltaText, groupEvents, eventTone,
  isKiosk, kioskNext, kioskRemainingMs,
} from "./status.js";

const POLL_MS = 10000;
const SPARK_MS = 5 * 60000;
const EVENTS_MS = 30000;
const SVG_NS = "http://www.w3.org/2000/svg";
let spark = { x: [], series: {} };
let events = [];
let eventFilter = "all";
const graphRange = new Map(); // card id -> range picked during this tab visit
let current = resolveTab(location.hash);
let failures = 0;
let forbidden = false;
let lastData = null;
let timer = null;
let aiInflight = false; // one AI request at a time, so polls don't stack on a pending login prompt
let aiLocked = false; // login cancelled: stop re-prompting until the AI tab is opened again
let lastSummary = null;
let lastOkMs = null;
let pendingFocus = null; // card id to focus after an attention-strip jump
let attnKey = "";

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
}

function renderStats(stats) {
  const wrap = el("div", "stats");
  for (const s of stats) {
    const tile = el("div", "stat");
    tile.append(el("div", "stat-label", s.label), el("div", `stat-value tone-${s.tone || "neutral"}`, formatValue(s.value)));
    if (s.spark) {
      tile.dataset.spark = s.spark;
      tile.dataset.tone = s.tone && s.tone !== "neutral" ? s.tone : "info";
      if (s.delta) tile.dataset.delta = "1";
    }
    wrap.append(tile);
  }
  return wrap;
}

function renderTable(table) {
  if (!table.rows.length) return el("div", "empty", table.empty || "Nothing to show");
  const wrap = el("div", "tbl-wrap");
  const t = el("table", "tbl");
  const head = el("tr");
  for (const c of table.columns) head.append(el("th", "", c));
  t.append(head);
  for (const row of table.rows) {
    const tr = el("tr");
    for (const v of row) {
      const td = el("td", "", formatValue(v));
      td.title = formatValue(v);
      tr.append(td);
    }
    t.append(tr);
  }
  wrap.append(t);
  return wrap;
}

function renderFeed(feed) {
  const ul = el("ul", "feed");
  for (const f of feed) {
    const li = el("li", f.tone ? `tone-${f.tone}` : "");
    li.append(el("span", "feed-time", formatValue(f.time)), el("span", "feed-text", f.text));
    ul.append(li);
  }
  return ul;
}

function letterFallback(img, letter, cls) {
  img.addEventListener("error", () => img.replaceWith(el("span", cls, letter)), { once: true });
}

function renderIcon(card) {
  if (!card.icon) return el("span", "card-icon letter", (card.title || "?")[0]);
  const img = el("img", "card-icon");
  img.alt = "";
  img.src = `icons/${card.icon}`;
  letterFallback(img, (card.title || "?")[0], "card-icon letter");
  return img;
}

function wireUtilFallbacks() {
  for (const img of document.querySelectorAll(".util img")) {
    const label = img.parentElement.querySelector("span");
    letterFallback(img, (label?.textContent || "?")[0], "card-icon letter");
  }
}

function applyStatus(root, card, nowMs) {
  const status = effectiveStatus(card, nowMs);
  const age = ageSeconds(card.updated, nowMs);
  const why = [status, card.reason, age === null ? "" : `updated ${ageText(age)}`].filter(Boolean).join(" · ");
  root.title = `${card.title}: ${why}`;
  root.dataset.status = status;
  const { shape, label } = statusMark(status);
  const mark = root.querySelector(".mark");
  mark.className = `mark mark-${status}`;
  mark.firstChild.textContent = shape;
  mark.lastChild.textContent = label;
  mark.setAttribute("role", "img");
  mark.setAttribute("aria-label", why);
  const reason = root.querySelector(".reason");
  const text = status === "up" ? "" : card.reason || (status === "stale" && age !== null ? `last update ${ageText(age)}` : "");
  reason.hidden = !text;
  reason.textContent = text ? `${shape} ${text}` : "";
  root.querySelector(".card-age").textContent = age === null ? "no data" : ageText(age);
}

function renderCard(card, nowMs) {
  const root = el(card.link ? "a" : "div", "card");
  if (card.link) {
    root.href = card.link;
    root.target = "_blank";
    root.rel = "noopener noreferrer";
  } else {
    root.tabIndex = 0;
  }
  if ((card.table || card.feed || card.series) && card.wide !== false) root.classList.add("wide");

  const head = el("div", "card-head");
  const mark = el("span", "mark");
  mark.append(el("i"), el("span", "mark-label"));
  head.append(renderIcon(card), el("span", "card-title", card.title), mark);
  root.append(head, el("div", "reason"));

  if (card.stats && card.stats.length) root.append(renderStats(card.stats));
  if (card.table) root.append(renderTable(card.table));
  if (card.feed) root.append(renderFeed(card.feed));
  if (card.series) {
    if (card.ranges) root.append(renderRanges(card));
    root.append(el("div", "chart"));
  }
  root.append(el("div", "card-age"));
  applyStatus(root, card, nowMs);
  return root;
}

let rendered = new Map(); // card id -> { el, key, unmount }
let structure = "";

function resetRendered() {
  for (const r of rendered.values()) if (r.unmount) r.unmount();
  rendered = new Map();
  structure = "";
}

function carryState(oldEl) {
  // Capture offsets from the OLD element before it's detached by replaceWith (detached scrollTop/Left reads as 0).
  const offsets = [];
  for (const [sel, prop] of [[".tbl-wrap", "scrollLeft"], [".tbl-wrap", "scrollTop"], [".feed", "scrollTop"]]) {
    const a = oldEl.querySelector(sel);
    if (a) offsets.push([sel, prop, a[prop]]);
  }
  return (fresh) => {
    for (const [sel, prop, value] of offsets) {
      const b = fresh.querySelector(sel);
      if (b) b[prop] = value;
    }
  };
}

function chartColors() {
  const cs = getComputedStyle(document.documentElement);
  const v = (name) => cs.getPropertyValue(name).trim();
  return { info: v("--info"), good: v("--good"), warn: v("--warn"), bad: v("--bad"), neutral: v("--text"),
           grid: v("--line"), axis: v("--muted") };
}

function mountChart(box, series) {
  if (!window.uPlot) return null;
  const c = chartColors();
  const width = () => Math.max(box.clientWidth, 200);
  const opts = {
    width: width(), height: 160,
    scales: { x: { time: true } },
    axes: [{ stroke: c.axis, grid: { stroke: c.grid } }, { stroke: c.axis, grid: { stroke: c.grid }, label: series.unit }],
    series: [{}, ...series.lines.map((l) => ({ label: l.label, stroke: c[l.tone || "neutral"], width: 1.5 }))],
  };
  const u = new window.uPlot(opts, seriesData(series), box);
  const ro = new ResizeObserver(() => u.setSize({ width: width(), height: 160 }));
  ro.observe(box);
  return () => { ro.disconnect(); u.destroy(); };
}

function structureOf(data) {
  return data.tab + "|" + data.sections.map((s) => s.label + ":" + s.cards.map((c) => c.id).join(",")).join("|");
}

function render(data) {
  const now = Date.now();
  const container = document.getElementById("sections");
  const shape = structureOf(data);
  if (shape !== structure) {
    resetRendered();
    const frag = document.createDocumentFragment();
    for (const sec of data.sections) {
      const s = el("section", "section");
      s.append(el("h2", "section-label", sec.label));
      const grid = el("div", "grid");
      for (const c of sec.cards) {
        const ph = el("div", "card placeholder");
        grid.append(ph);
        rendered.set(c.id, { el: ph, key: null, unmount: null });
      }
      s.append(grid);
      frag.append(s);
    }
    container.replaceChildren(frag);
    structure = shape;
  }
  for (const sec of data.sections) {
    for (const c of sec.cards) {
      const slot = rendered.get(c.id);
      const key = cardKey(c);
      if (slot.key === key) {
        applyStatus(slot.el, c, now); // unchanged content: only age/staleness move
        continue;
      }
      const fresh = renderCard(c, now);
      const hadFocus = slot.el.contains(document.activeElement);
      if (slot.unmount) slot.unmount();
      const restore = carryState(slot.el);
      slot.el.replaceWith(fresh);
      restore(fresh);
      if (hadFocus) fresh.focus({ preventScroll: true });
      const box = fresh.querySelector(".chart");
      rendered.set(c.id, { el: fresh, key, unmount: box && c.series ? mountChart(box, c.series) : null });
      const picked = graphRange.get(c.id);
      if (picked && c.ranges) loadRange(c.id, picked);
    }
  }
  afterRender();
}

function renderCommand(summary) {
  if (!summary) return;
  const c = summary.counts;
  const p = pillState(summary);
  const pill = document.getElementById("pill");
  pill.textContent = p.text;
  pill.className = `pill tone-${p.tone}`;
  document.getElementById("c-up").textContent = String(c.up);
  document.getElementById("c-deg").textContent = String(c.degraded + c.stale);
  document.getElementById("c-down").textContent = String(c.down);
  for (const a of document.querySelectorAll("nav a")) {
    const n = summary.per_tab[a.dataset.tab] || 0;
    const b = a.querySelector(".badge");
    b.hidden = n === 0;
    b.textContent = String(n);
    b.title = `${n} card${n === 1 ? "" : "s"} need attention`;
  }
  document.title = titleText(attentionTotal(summary));
  const icon = document.getElementById("favicon");
  const href = faviconFor(summary);
  if (icon.getAttribute("href") !== href) icon.setAttribute("href", href);
}

function focusCard(id) {
  const slot = rendered.get(id);
  if (!slot) return;
  slot.el.scrollIntoView({ block: "center" });
  slot.el.focus({ preventScroll: true });
  pendingFocus = null;
}

function renderAttention(summary) {
  const box = document.getElementById("attention");
  const items = summary?.attention || [];
  box.hidden = items.length === 0;
  const key = JSON.stringify(items);
  if (key !== attnKey) {
    attnKey = key;
    box.replaceChildren(...items.map((a) => {
      const { shape, label } = statusMark(a.status);
      const row = el("div", `attn-row attn-${a.status}`);
      const what = el("span", "what");
      what.append(el("b", "", a.title), document.createTextNode(a.reason ? ` · ${a.reason}` : ""));
      const link = el("a", "", "View ›");
      link.href = `#${a.tab}`;
      link.addEventListener("click", () => {
        pendingFocus = a.id;
        if (current === a.tab) focusCard(a.id);
      });
      row.append(el("span", "sev", `${shape} ${label}`), what, el("span", "since"), link);
      return row;
    }));
  }
  const now = Date.now();
  box.querySelectorAll(".since").forEach((s, i) => { s.textContent = sinceText(items[i]?.since, now); });
}

function afterRender() {
  paintSparks(document.getElementById("sections"));
  renderVitals();
  if (pendingFocus) { const id = pendingFocus; pendingFocus = null; focusCard(id); }
}

function sparkSvg(values, tone, h) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", `0 0 120 ${h}`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", `spark tone-${tone || "info"}`);
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(SVG_NS, "path");
  p.setAttribute("d", sparkPath(values, 120, h));
  svg.append(p);
  return svg;
}

function paintSparks(root) {
  for (const tile of root.querySelectorAll(".stat[data-spark]")) {
    tile.querySelector(".spark")?.remove();
    tile.querySelector(".delta")?.remove();
    const values = spark.series[tile.dataset.spark];
    if (!values || sparkLast(values) === null) continue;
    if (tile.dataset.delta) tile.append(el("div", "delta", deltaText(sparkDelta(values))));
    tile.append(sparkSvg(values, tile.dataset.tone, 16));
  }
}

function renderVitals() {
  if (current !== "dashboard" || !lastData) return;
  const cards = {};
  for (const sec of lastData.sections) for (const c of sec.cards) cards[c.id] = c;
  const rows = [];
  for (const v of VITALS) {
    if (v.group) { rows.push(el("div", "vgroup", v.group)); continue; }
    const val = vitalValue(v, cards);
    const vv = el("div", "v", val === null ? "—" : formatValue(val));
    if (v.unit) vv.append(el("small", "", ` ${v.unit}`));
    const scaled = (spark.series[v.key] || []).map((x) => (typeof x === "number" ? x * (v.scale || 1) : null));
    const nums = scaled.filter((x) => x !== null);
    const wrap = el("div", "spark-wrap");
    if (nums.length) {
      wrap.title = `24h ${formatValue(Math.min(...nums))}–${formatValue(Math.max(...nums))} ${v.unit}`.trim();
      wrap.append(sparkSvg(scaled, "info", 26));
    }
    const row = el("div", "vrow");
    row.append(el("div", "k", v.label), vv, wrap);
    rows.push(row);
  }
  document.getElementById("vitals").replaceChildren(...rows);
}

async function pollSpark() {
  if (document.hidden) return;
  try {
    const r = await fetch("api/spark", { cache: "no-store", signal: AbortSignal.timeout(8000) });
    if (!r.ok) return;
    spark = await r.json();
    paintSparks(document);
    renderVitals();
  } catch { /* the main poll's banner covers outages */ }
}

function renderEvents() {
  const shown = eventFilter === "all" ? events : events.filter((e) => e.kind === eventFilter);
  const out = [];
  for (const g of groupEvents(shown, Date.now())) {
    out.push(el("li", "day", g.day));
    for (const e of g.items) {
      const when = new Date(e.ts * 1000);
      const t = el("time", "", when.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }));
      t.dateTime = when.toISOString();
      const tx = el("div", "tx", e.from ? `${e.title} ${e.from} → ${e.to}` : e.title);
      if (e.reason) tx.append(el("small", "", e.reason));
      const li = el("li");
      li.append(t, el("span", `mk tone-${eventTone(e.to)}`, e.to === "new" ? "+" : statusMark(e.to).shape), tx);
      out.push(li);
    }
  }
  if (!out.length) out.push(el("li", "empty", "No events yet"));
  document.getElementById("events").replaceChildren(...out);
}

async function pollEvents() {
  if (document.hidden || current === "ai") return;
  try {
    const r = await fetch("api/events?limit=100", { cache: "no-store", signal: AbortSignal.timeout(8000) });
    if (!r.ok) return;
    events = (await r.json()).events;
    renderEvents();
  } catch { /* the main poll's banner covers outages */ }
}

for (const b of document.querySelectorAll(".chip[data-f]")) {
  b.addEventListener("click", () => {
    eventFilter = b.dataset.f;
    for (const o of document.querySelectorAll(".chip[data-f]")) o.setAttribute("aria-pressed", String(o === b));
    renderEvents();
  });
}

function renderRanges(card) {
  const wrap = el("div", "ranges");
  wrap.setAttribute("role", "group");
  wrap.setAttribute("aria-label", "Graph range");
  for (const r of card.ranges) {
    const b = el("button", "chip", r);
    b.type = "button";
    b.setAttribute("aria-pressed", String((graphRange.get(card.id) || card.range) === r));
    b.addEventListener("click", (ev) => {
      ev.preventDefault();
      graphRange.set(card.id, r);
      loadRange(card.id, r);
    });
    wrap.append(b);
  }
  return wrap;
}

async function loadRange(id, r) {
  try {
    const resp = await fetch(`api/graph/${encodeURIComponent(id)}?range=${encodeURIComponent(r)}`,
                             { cache: "no-store", signal: AbortSignal.timeout(8000) });
    if (!resp.ok) return;
    const c = await resp.json();
    if (graphRange.get(id) !== r) return; // a newer pick (or a tab switch) superseded this response
    const slot = rendered.get(id);
    const box = slot?.el.querySelector(".chart");
    if (!box || !c.series) return;
    if (slot.unmount) slot.unmount();
    box.replaceChildren();
    slot.unmount = mountChart(box, c.series);
    for (const b of slot.el.querySelectorAll(".ranges .chip")) b.setAttribute("aria-pressed", String(b.textContent === r));
  } catch { /* keep the default chart */ }
}

async function poll() {
  const wanted = current;
  const ai = wanted === "ai";
  if (ai && (aiInflight || aiLocked)) return;
  if (ai) aiInflight = true;
  try {
    const url = ai ? "api/ai/tab" : `api/tab/${wanted}`;
    // The AI tab is behind basic_auth: a timeout would abort the request and close the browser's login prompt.
    forbidden = false;
    const r = await fetch(url, { cache: "no-store", signal: ai ? undefined : AbortSignal.timeout(8000) });
    if (ai && r.status === 401) { aiLocked = true; return; }
    forbidden = r.status === 403;
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    if (data.summary) lastSummary = data.summary;
    lastOkMs = Date.now();
    if (wanted === current) lastData = data;
    failures = nextFailures(failures, true);
  } catch {
    failures = nextFailures(failures, false);
  } finally {
    if (ai) aiInflight = false;
  }
  const banner = document.getElementById("banner");
  const text = bannerText(failures, forbidden);
  banner.hidden = text === null;
  if (text !== null) banner.textContent = text;
  renderCommand(lastSummary);
  renderAttention(lastSummary);
  if (lastData && lastData.tab === current) render(lastData); // re-render also ages cards toward stale
}

function setTab(name) {
  current = name;
  if (name === "ai") aiLocked = false;
  for (const a of document.querySelectorAll("nav a")) {
    const on = a.dataset.tab === name;
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  resetRendered();
  graphRange.clear();
  document.getElementById("zones").dataset.tab = name;
  document.getElementById("vitals-rail").hidden = name !== "dashboard";
  document.getElementById("events-rail").hidden = name === "ai";
  document.getElementById("sections").replaceChildren();
  document.getElementById("utilities").hidden = name !== "dashboard";
  poll();
  if (name !== "ai") pollEvents();
}

function schedule() {
  clearInterval(timer);
  timer = document.hidden ? null : setInterval(poll, POLL_MS);
}

function tick() {
  const d = new Date();
  const clock = document.getElementById("clock");
  clock.dateTime = d.toISOString();
  clock.textContent = d.toLocaleString("en-US", {
    weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  });
  const age = dataAge(lastOkMs, d.getTime());
  const utc = document.getElementById("utc");
  utc.textContent = `${d.toISOString().slice(11, 19)} UTC · ${age.text}`;
  utc.classList.toggle("tone-warn", age.warn);
}

window.addEventListener("hashchange", () => setTab(resolveTab(location.hash)));
document.addEventListener("visibilitychange", () => {
  schedule();
  if (!document.hidden) poll();
});
document.addEventListener("keydown", (e) => {
  const t = e.target;
  const editable = t instanceof HTMLElement && (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName));
  const tab = keyToTab(e.key, { ctrlKey: e.ctrlKey, metaKey: e.metaKey, altKey: e.altKey, editable });
  if (tab) location.hash = `#${tab}`;
});
tick();
setInterval(tick, 1000);
wireUtilFallbacks();
setTab(current);
schedule();
pollSpark();
setInterval(pollSpark, SPARK_MS);
setInterval(pollEvents, EVENTS_MS);

if (isKiosk(location.search)) {
  document.body.classList.add("kiosk");
  const ind = document.getElementById("kiosk-ind");
  ind.hidden = false;
  let lastSwitch = Date.now();
  let lastInput = 0;
  for (const ev of ["keydown", "pointerdown"]) document.addEventListener(ev, () => { lastInput = Date.now(); });
  setInterval(() => {
    const now = Date.now();
    const left = kioskRemainingMs(lastSwitch, lastInput, now);
    ind.textContent = `KIOSK · next: ${kioskNext(current).toUpperCase()} in ${Math.ceil(left / 1000)}s`;
    if (left === 0) {
      lastSwitch = now;
      location.hash = `#${kioskNext(current)}`;
    }
  }, 1000);
}
