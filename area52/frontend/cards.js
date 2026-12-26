// Card, table, feed and chart rendering. Every upstream string goes through textContent, never HTML parsing.
import {
  ageSeconds, effectiveStatus, ageText, formatValue, cardKey, seriesData, statusMark, sparkPath, sparkLast,
  sparkDelta, deltaText,
} from "./status.js";

const SVG_NS = "http://www.w3.org/2000/svg";

export function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
}

export function icon(name, title) {
  const letter = () => el("span", "ic lt", (title || "?")[0]);
  if (!name) return letter();
  const img = el("img", "ic");
  img.alt = "";
  img.src = `icons/${name}`;
  img.addEventListener("error", () => img.replaceWith(letter()), { once: true });
  return img;
}

function renderStats(stats) {
  const wrap = el("div", "stats");
  for (const s of stats) {
    const item = el("div", "stat");
    item.append(el("div", "stat-label", s.label), el("div", `stat-value tone-${s.tone || "neutral"}`, formatValue(s.value)));
    if (s.spark) {
      item.dataset.spark = s.spark;
      item.dataset.tone = s.tone && s.tone !== "neutral" ? s.tone : "info";
      if (s.delta) item.dataset.delta = "1";
    }
    wrap.append(item);
  }
  return wrap;
}

export function renderTable(table) {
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
  if (!feed.length) return el("div", "empty", "Nothing to show");
  const ul = el("ul", "feed");
  for (const f of feed) {
    const li = el("li", f.tone ? `tone-${f.tone}` : "");
    li.append(el("span", "feed-time", formatValue(f.time)), el("span", "feed-text", f.text));
    ul.append(li);
  }
  return ul;
}

export function applyStatus(root, card, nowMs) {
  const status = effectiveStatus(card, nowMs);
  const age = ageSeconds(card.updated, nowMs);
  root.dataset.status = status;
  const { shape, label } = statusMark(status);
  const mark = root.querySelector(".mark");
  mark.className = `mark st mark-${status}`;
  mark.textContent = `${shape} ${label}`;
  const reason = root.querySelector(".reason");
  const text = status === "up" ? "" : card.reason || (status === "stale" && age !== null ? `Last update ${ageText(age)}` : "");
  reason.hidden = !text;
  reason.textContent = text;
  const updated = root.querySelector(".card-age");
  if (updated) updated.textContent = age === null ? "No data" : `Updated ${ageText(age)}`;
}

// Tables with many columns get the full width; everything else can sit side by side.
export const isWide = (card) => card.wide !== false && (card.table?.columns.length ?? 0) > 4;

// On a page the title is a button that opens the card's dialog; inside the dialog it is plain text.
export function renderCard(card, nowMs, { inDialog = false, range = card.range, onRange } = {}) {
  const root = el("div", "card box");
  root.dataset.id = card.id;
  if (isWide(card)) root.classList.add("wide");

  const head = el("div", "card-head");
  const title = el(inDialog ? "span" : "button", inDialog ? "card-title" : "card-title card-open", card.title);
  if (!inDialog) {
    title.type = "button";
    title.dataset.open = card.id;
  }
  head.append(icon(card.icon, card.title), title, el("span", "mark"));
  root.append(head, el("div", "reason"));

  if (card.stats?.length) root.append(renderStats(card.stats));
  if (card.table) root.append(renderTable(card.table));
  if (card.feed) root.append(renderFeed(card.feed));
  if (card.series) {
    if (card.ranges) root.append(renderRanges(card.ranges, range, onRange));
    root.append(el("div", "chart"));
  }
  if (inDialog) root.append(el("div", "card-age s"));
  // An empty panel is one line: the "nothing here" text moves up beside the title.
  const empty = !card.stats?.length && !card.series && root.querySelector(":scope > .empty");
  if (empty) head.insertBefore(empty, head.lastChild);
  applyStatus(root, card, nowMs);
  return root;
}

function renderRanges(ranges, current, onRange) {
  const wrap = el("div", "chips");
  wrap.setAttribute("role", "group");
  wrap.setAttribute("aria-label", "Graph range");
  for (const r of ranges) {
    const b = el("button", "chip", r);
    b.type = "button";
    b.setAttribute("aria-pressed", String(current === r));
    b.addEventListener("click", () => onRange?.(r));
    wrap.append(b);
  }
  return wrap;
}

export function mountChart(box, series) {
  if (!window.uPlot) return null;
  const cs = getComputedStyle(document.documentElement);
  const v = (name) => cs.getPropertyValue(name).trim();
  const color = { info: v("--blue"), good: v("--grn"), warn: v("--warn"), bad: v("--bad"), neutral: v("--ink") };
  const axis = { stroke: v("--dim"), grid: { stroke: v("--line") }, ticks: { stroke: v("--line") } };
  const width = () => Math.max(box.clientWidth, 200);
  const u = new window.uPlot({
    width: width(), height: 160,
    scales: { x: { time: true } },
    axes: [axis, { ...axis, label: series.unit }],
    series: [{}, ...series.lines.map((l) => ({ label: l.label, stroke: color[l.tone || "neutral"], width: 1.5 }))],
  }, seriesData(series), box);
  const ro = new ResizeObserver(() => u.setSize({ width: width(), height: 160 }));
  ro.observe(box);
  return () => { ro.disconnect(); u.destroy(); };
}

export function sparkSvg(values, tone, h) {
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

export function paintSparks(root, spark) {
  for (const item of root.querySelectorAll(".stat[data-spark]")) {
    item.querySelector(".spark")?.remove();
    item.querySelector(".delta")?.remove();
    const values = spark.series[item.dataset.spark];
    if (!values || sparkLast(values) === null) continue;
    if (item.dataset.delta) item.append(el("div", "delta", deltaText(sparkDelta(values))));
    item.append(sparkSvg(values, item.dataset.tone, 16));
  }
}

// A slot is one card on screen: { el, key, unmount, drawn, request }. Page and dialog both refresh through here.
// drawn is the graph on screen, range and series together, so button and chart always agree.
// request is the token of the newest range fetch still in flight, else null.
export function updateSlot(slot, card, nowMs, spark, inDialog = false) {
  const key = cardKey(card);
  if (slot.key === key) {
    applyStatus(slot.el, card, nowMs); // unchanged content: only age and staleness move
    return;
  }
  // What is on screen stays while another range is on its way, or once a non-default range was picked.
  const keep = slot.drawn && (slot.request || slot.drawn.range !== card.range);
  const graph = keep ? slot.drawn : { range: card.range, series: card.series };
  const fresh = renderCard(card, nowMs, { inDialog, range: graph.range, onRange: (r) => pickRange(slot, card, r) });
  const focused = [...slot.el.querySelectorAll("button")].indexOf(document.activeElement);
  // Read offsets before the old element is detached (a detached scrollTop reads as 0).
  const offsets = [".tbl-wrap", ".feed"].map((sel) => {
    const e = slot.el.querySelector(sel);
    return [sel, e?.scrollTop, e?.scrollLeft];
  });
  slot.unmount?.();
  slot.el.replaceWith(fresh);
  for (const [sel, top, left] of offsets) {
    const e = fresh.querySelector(sel);
    if (e && top !== undefined) { e.scrollTop = top; e.scrollLeft = left; }
  }
  if (focused >= 0) fresh.querySelectorAll("button")[focused]?.focus({ preventScroll: true });
  paintSparks(fresh, spark);
  Object.assign(slot, { el: fresh, key, unmount: null });
  drawChart(slot, graph);
  if (graph.range !== card.range && !slot.request) loadRange(slot, card.id, graph.range); // bring the pick up to date
}

function drawChart(slot, graph) {
  const box = slot.el.querySelector(".chart");
  if (!box || !graph.series) return;
  slot.unmount?.();
  box.replaceChildren();
  slot.unmount = mountChart(box, graph.series);
  slot.drawn = graph;
  for (const b of slot.el.querySelectorAll(".chips .chip")) b.setAttribute("aria-pressed", String(b.textContent === graph.range));
}

function pickRange(slot, card, range) {
  if (range !== card.range) return loadRange(slot, card.id, range);
  slot.request = null; // the card already carries this range
  drawChart(slot, { range, series: card.series });
}

// Button and chart switch together when the data is here. A failed or overtaken request changes nothing.
async function loadRange(slot, id, range) {
  const request = slot.request = {};
  let series = null;
  try {
    const resp = await fetch(`api/graph/${encodeURIComponent(id)}?range=${encodeURIComponent(range)}`,
                             { cache: "no-store", signal: AbortSignal.timeout(8000) });
    if (resp.ok) series = (await resp.json()).series;
  } catch { /* keep what is on screen */ }
  if (slot.request !== request) return; // a newer pick owns the slot
  slot.request = null;
  if (series && slot.el.isConnected) drawChart(slot, { range, series });
}
