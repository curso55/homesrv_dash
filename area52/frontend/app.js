// Polling, tabs, header, dialogs, search and kiosk.
import {
  TAB_NAMES, TAB_TITLES, resolveTab, effectiveStatus, formatValue, nextFailures, bannerText, statusMark, statusText,
  statusTone, attentionTotal, titleText, faviconFor, dataAge, sinceText, keyToTab, groupEvents, eventTone, dayTicks,
  historyNote, isKiosk, kioskNext, kioskRemainingMs, kioskStep,
} from "./status.js";
import { el, icon, isWide, paintSparks, updateSlot } from "./cards.js";
import { segments, unseenChange, mergeEvents, searchItems, searchExtras, serviceState, validLab, fallbackLab } from "./map.js";
import { renderJeeves } from "./jeeves.js";
import { renderPihole } from "./pihole.js";
import { renderOverview, drawWires, openService } from "./overview.js";

const POLL_MS = 10000;
const SPARK_MS = 5 * 60000;
const EVENTS_MS = 30000;
const $ = (id) => document.getElementById(id);
const clockTime = (date) => date.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

let current = resolveTab(location.hash);
let failures = 0;
let forbidden = false;
let lastData = null;
let lastSummary = null;
let lastOkMs = null;
let timer = null;
let spark = { x: [], series: {} };
let events = [];
let eventFilter = "all";
let history = null;
let topology = null; // the last /api/topology answer
let lab = null; // homelab.json, once it has loaded and looks right
let labRequest = null;
let pollSeq = 0; // only the newest poll may move the banner and the failure count
let dialog = null; // { slots, returnFocus, historyFailed } while the card dialog is open
const known = new Map(); // card id -> { card, tab }: the newest copy from any tab
const loadedTabs = new Set();
const rendered = new Map(); // card id -> slot (see cards.js)
let structure = "";
let problemsKey = "";
let searchReturnFocus = null;

async function getJson(url) {
  const r = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(8000) });
  if (!r.ok) throw Object.assign(new Error(`HTTP ${r.status}`), { status: r.status });
  return r.json();
}

async function fetchTab(tab) {
  const data = await getJson(`api/tab/${tab}`);
  for (const sec of data.sections) for (const card of sec.cards) known.set(card.id, { card, tab });
  loadedTabs.add(tab);
  if (data.summary) lastSummary = data.summary;
  return data;
}

/* page */

function resetPage() {
  for (const slot of rendered.values()) slot.unmount?.();
  rendered.clear();
  structure = "";
  $("sections").replaceChildren();
}

// The Overview's map. False if it cannot be drawn: the plain cards then take its place.
function renderMap(data) {
  const map = $("map");
  try {
    map.hidden = false;
    renderOverview(map, { tab: data, topology, homelab: lab ?? fallbackLab(data), spark, now: Date.now() }, openDialog);
    drawWires(map);
    return true;
  } catch (err) {
    console.error(err);
    map.hidden = true;
    map.replaceChildren();
    return false;
  }
}

function render(data) {
  if (data.tab === "dashboard" && renderMap(data)) return resetPage();
  if (data.tab === "jeeves") return renderJeeves($("sections"), data.sections[0].cards[0], Date.now());
  if (data.tab === "pihole") return renderPihole($("sections"), data);
  const now = Date.now();
  const shape = data.tab + data.sections.map((s) => s.label + s.cards.map((c) => c.id)).join("|");
  if (shape !== structure) {
    resetPage();
    for (const sec of data.sections) {
      const s = el("section");
      const grid = el("div", "grid");
      for (const c of sec.cards) {
        const ph = el("div", "card box");
        grid.append(ph);
        rendered.set(c.id, { el: ph, key: null, unmount: null });
      }
      s.append(el("h2", "lab", sec.label), grid);
      $("sections").append(s);
    }
    structure = shape;
  }
  for (const sec of data.sections) for (const c of sec.cards) updateSlot(rendered.get(c.id), c, now, spark);
  // A section with one narrow card shares its row with the next narrow one.
  [...$("sections").children].forEach((s, i) => {
    const cards = data.sections[i].cards;
    s.classList.toggle("wide", cards.length > 1 || cards.some(isWide));
  });
}

/* header and problems */

function renderHeader() {
  const s = lastSummary;
  if (!s) return;
  const tone = statusTone(s);
  $("status").textContent = `${statusMark(tone).shape} ${statusText(s)}`;
  $("status").className = `st mark-${tone}`;
  for (const a of document.querySelectorAll("nav a")) {
    const n = s.per_tab[a.dataset.tab] || 0;
    const badge = a.querySelector(".badge");
    badge.hidden = n === 0;
    badge.textContent = String(n);
    badge.title = `${n} ${a.dataset.tab === "jeeves" ? "item" : "card"}${n === 1 ? " needs" : "s need"} attention`;
  }
  document.title = titleText(attentionTotal(s));
  if ($("favicon").getAttribute("href") !== faviconFor(s)) $("favicon").setAttribute("href", faviconFor(s));
}

function renderProblems() {
  const box = $("attention");
  const items = lastSummary?.attention ?? [];
  box.hidden = items.length === 0;
  const key = JSON.stringify(items);
  if (key !== problemsKey) {
    problemsKey = key;
    const focused = document.activeElement?.closest("#attention button")?.dataset.open;
    box.replaceChildren(...items.map((a) => {
      const { shape, label } = statusMark(a.status);
      const line = el("button", `al ${a.status === "down" ? "bad" : "warn"}`);
      line.type = "button";
      line.dataset.open = a.id;
      line.dataset.tab = a.tab;
      line.append(el("span", "", `${shape} ${label}`), el("b", "", a.title), el("span", "why", a.reason),
                  el("span", "since s"));
      return line;
    }));
    if (focused) box.querySelector(`[data-open="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }
  const now = Date.now();
  box.querySelectorAll(".since").forEach((s, i) => { s.textContent = sinceText(items[i]?.since, now); });
}

/* card dialog */

// Call before a dialog opens: returns a function that puts focus back on the opener, or on its
// replacement if a refresh has rebuilt it meanwhile.
function focusReturner(node) {
  const id = node?.dataset?.open ?? node?.closest?.(".card")?.dataset.id;
  const inProblems = Boolean(node?.closest?.("#attention"));
  const mapKey = node?.closest?.("#map [data-key]")?.dataset.key;
  const index = [...(node?.closest?.(".card")?.querySelectorAll("button") ?? [])].indexOf(node);
  return () => {
    let target = node;
    if (!node?.isConnected && mapKey) {
      target = document.querySelector(`#map [data-key="${CSS.escape(mapKey)}"]`);
    } else if (!node?.isConnected && id) {
      const q = CSS.escape(id);
      target = (inProblems && document.querySelector(`#attention [data-open="${q}"]`))
        || document.querySelectorAll(`#sections .card[data-id="${q}"] button`)[Math.max(index, 0)];
    }
    target?.focus({ preventScroll: true });
  };
}

// cards: card objects as the API returns them. link: shown as "Open" inside the dialog.
function openDialog({ title, cards, link }, returnFocus = focusReturner(document.activeElement)) {
  closeDialog();
  const body = $("dialog-body");
  const slots = cards.map((card) => {
    const block = el("div", "dcard");
    const ph = el("div");
    const past = el("div", "past");
    block.append(ph, past);
    body.append(block);
    return { card, past, slot: { el: ph, key: null, unmount: null } };
  });
  dialog = { slots, returnFocus, historyFailed: false };
  $("dialog-title").textContent = title;
  $("dialog").classList.toggle("single", cards.length === 1);
  const a = $("dialog-link");
  a.hidden = !link?.startsWith("https://");
  if (!a.hidden) a.href = link;
  $("dialog").showModal();
  refreshDialog();
  loadHistory();
}

function refreshDialog() {
  if (!dialog) return;
  const now = Date.now();
  for (const d of dialog.slots) {
    const card = known.get(d.card.id)?.card ?? d.card;
    updateSlot(d.slot, card, now, spark, true);
    if (!card.nohistory) renderPast(d.past, card, now);
  }
}

// Removes the dialog's charts and content. Safe to call twice (before reopening, and on the close event).
function closeDialog() {
  if (!dialog) return null;
  const { slots, returnFocus } = dialog;
  for (const d of slots) d.slot.unmount?.();
  dialog = null;
  $("dialog-body").replaceChildren();
  if ($("dialog").open) $("dialog").close();
  return returnFocus;
}

$("dialog").addEventListener("close", () => {
  if ($("dialog").open) return; // the close event of a dialog that was reopened at once
  closeDialog()?.();
});

async function openCard(id, tab) {
  if (id === "jeeves" || id === "pihole") return void (location.hash = `#${id}`); // these have a page
  if (!known.has(id)) await fetchTab(resolveTab(tab)).catch(() => {}); // no tab given: the Overview
  const card = known.get(id)?.card;
  if (card) openDialog({ title: card.title, cards: [card], link: card.link });
}

async function loadHistory() {
  const asking = dialog; // a failure belongs to the dialog that asked
  try {
    history = await getJson("api/history");
  } catch {
    asking.historyFailed = true; // an earlier answer, if any, stays on screen
  }
  refreshDialog();
}

function renderPast(box, card, now) {
  const note = historyNote(history, dialog.historyFailed);
  if (note) {
    box.replaceChildren(el("p", "s", note));
    return;
  }
  const { from, to } = history;
  const changes = history.cards[card.id] ?? [];
  const status = effectiveStatus(card, now);
  const spans = segments(changes, status, from, to, card.status);
  const bar = el("span", "tl");
  bar.setAttribute("role", "img");
  const bad = spans.filter((s) => s.status !== "unknown").length;
  const said = [bad && `${bad} unhealthy period${bad === 1 ? "" : "s"}`, bad < spans.length && "part unknown"].filter(Boolean);
  bar.setAttribute("aria-label", `Last 7 days: ${said.join(", ") || "no trouble"}`);
  for (const s of spans) {
    const i = el("i", s.status);
    i.style.setProperty("left", `${s.left}%`);
    i.style.setProperty("width", `${s.width}%`);
    i.title = statusMark(s.status).label;
    bar.append(i);
  }
  const days = el("div", "days s");
  days.setAttribute("aria-hidden", "true");
  for (const t of dayTicks(from, to).filter((t) => t.left <= 92)) {
    const d = el("span", "", t.label);
    d.style.setProperty("left", `${t.left}%`);
    days.append(d);
  }
  const lines = changes.slice(-5).reverse().map((e) => {
    const { shape, label } = statusMark(e.to);
    const when = formatValue(new Date(e.ts * 1000).toISOString());
    return el("li", "", `${when}  ${shape} ${label}${e.reason ? `: ${e.reason}` : ""}`);
  });
  if (unseenChange(changes, status)) lines.unshift(el("li", "", `Now: ${statusMark(status).label}`));
  const list = el("ul", "s");
  list.append(...(lines.length ? lines : [el("li", "", "No changes in the last 7 days")]));
  box.replaceChildren(el("p", "lab", "Last 7 days"), bar, days, list);
}

/* search */

// Everything search can find: every card, and homelab.json's other services and links.
function searchList() {
  const cards = [...known.values()]
    .map(({ card, tab }) => ({ title: card.title, icon: card.icon, link: card.link, card, sub: TAB_TITLES[tab] }));
  const extras = searchExtras(lab, cards.map((c) => c.title)).map((x) => ({
    ...x, icon: x.icon ?? known.get(x.service?.cards?.[0])?.card.icon, sub: x.service ? "Service" : "Link",
  }));
  return cards.concat(extras).sort((a, b) => a.title.localeCompare(b.title));
}

// The same dialog a click on the map opens.
function openFoundService(service) {
  const cards = new Map([...known].map(([id, k]) => [id, k.card]));
  const ctx = { cards, containers: topology?.containers ?? {}, now: Date.now(), open: (d) => openDialog(d, searchReturnFocus) };
  openService(ctx, service, serviceState(service, cards, ctx.containers, ctx.now));
}

// Enter or click opens the link, or the card's dialog when there is none.
function resultRow(item) {
  const row = el(item.link ? "a" : "button", "result");
  if (item.link) {
    row.href = item.link;
    row.target = "_blank";
    row.rel = "noopener noreferrer";
  } else {
    row.type = "button";
  }
  row.dataset.key = item.card?.id ?? item.link ?? item.title;
  row.append(icon(item.icon, item.title), el("span", "name", item.title),
             el("span", "s", item.link ? `${item.sub} ↗` : item.sub));
  row.addEventListener("click", () => {
    $("search").close();
    if (item.service) openFoundService(item.service);
    else if (item.card?.jeeves) location.hash = "#jeeves";
    else if (!item.link) openDialog({ title: item.title, cards: [item.card], link: item.link }, searchReturnFocus);
  });
  const li = el("li");
  li.append(row);
  return li;
}

function renderResults() {
  const hits = searchItems($("search-input").value, searchList());
  const focused = document.activeElement?.closest("#search-results .result")?.dataset.key;
  $("search-results").replaceChildren(...(hits.length ? hits.map(resultRow) : [el("li", "s", "Nothing found")]));
  if (focused === undefined) return;
  const same = [...$("search-results").querySelectorAll(".result")].find((r) => r.dataset.key === focused);
  (same ?? $("search-input")).focus();
}

function openSearch() {
  searchReturnFocus = focusReturner(document.activeElement);
  $("search-input").value = "";
  renderResults();
  $("search").showModal();
  $("search-input").focus();
  const missing = TAB_NAMES.filter((t) => !loadedTabs.has(t));
  // the topology carries the container states a service without a card needs
  Promise.allSettled([loadLab(), fetchTopology(), ...missing.map(fetchTab)]).then(renderResults);
}

$("search").addEventListener("close", () => {
  if (!$("dialog").open) searchReturnFocus?.(); // else the card dialog returns it later
});
$("search-btn").addEventListener("click", openSearch);
$("search-input").addEventListener("input", renderResults);
$("search-input").addEventListener("keydown", (e) => {
  if (e.key !== "Enter") return;
  e.preventDefault(); // the form would only close the dialog
  $("search-results").querySelector(".result")?.click();
});
$("search").addEventListener("keydown", (e) => {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const rows = [$("search-input"), ...$("search-results").querySelectorAll(".result")];
  e.preventDefault();
  rows[(rows.indexOf(document.activeElement) + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length].focus();
});

/* event log */

function renderEvents() {
  const shown = eventFilter === "all" ? events : events.filter((e) => e.kind === eventFilter);
  const out = [];
  for (const g of groupEvents(mergeEvents(shown), Date.now())) {
    out.push(el("li", "day lab", g.day));
    for (const e of g.items) {
      const when = new Date(e.ts * 1000);
      const t = el("time", "m d", clockTime(when));
      t.dateTime = when.toISOString();
      const names = e.titles.join(", ");
      const tx = el("div", "", e.to === "new" ? names : `${names}: ${e.to}`);
      if (e.reason) tx.append(el("div", "s", e.reason));
      const li = el("li", "event");
      li.append(t, el("span", `tone-${eventTone(e.to)}`, e.to === "new" ? "+" : statusMark(e.to).shape), tx);
      out.push(li);
    }
  }
  if (!out.length) out.push(el("li", "s", "No events yet"));
  $("event-list").replaceChildren(...out);
}

async function pollEvents() {
  if (document.hidden || current !== "dashboard") return;
  try {
    events = (await getJson("api/events?limit=100")).events;
    renderEvents();
  } catch { /* the main poll's banner covers outages */ }
}

for (const b of document.querySelectorAll("[data-f]")) {
  b.addEventListener("click", () => {
    eventFilter = b.dataset.f;
    for (const o of document.querySelectorAll("[data-f]")) o.setAttribute("aria-pressed", String(o === b));
    renderEvents();
  });
}

/* polling and tabs */

async function pollSpark() {
  if (document.hidden) return;
  try {
    spark = await getJson("api/spark");
    paintSparks(document, spark);
    if (current === "dashboard" && lastData?.tab === current) render(lastData);
  } catch { /* the main poll's banner covers outages */ }
}

// homelab.json is asked for once. A missing or unreadable file is an answer; a network failure is not.
function loadLab() {
  labRequest ??= getJson("homelab.json").then((l) => { if (validLab(l)) lab = l; }, (err) => {
    if (err.status !== 404 && !(err instanceof SyntaxError)) labRequest = null;
  });
  return labRequest;
}

// Keeps the last answer when a request fails; the map then ages it.
const fetchTopology = () => getJson("api/topology").then((t) => { topology = t; }, () => {});

async function poll() {
  const wanted = current;
  const seq = ++pollSeq;
  try {
    const [data] = await Promise.all([fetchTab(wanted), loadLab(), wanted === "dashboard" ? fetchTopology() : null]);
    if (seq !== pollSeq) return; // a newer poll is under way: this answer says nothing about now
    lastData = data;
    lastOkMs = Date.now();
    forbidden = false;
    failures = nextFailures(failures, true);
  } catch (err) {
    if (seq !== pollSeq) return;
    forbidden = err.status === 403;
    failures = nextFailures(failures, false);
  }
  const text = bannerText(failures, forbidden);
  $("banner").hidden = text === null;
  $("banner").textContent = text ?? "";
  renderHeader();
  renderProblems();
  if (lastData?.tab === current) render(lastData); // re-rendering also ages cards toward stale
  refreshDialog();
  if (dialog && !failures) refreshDialogSources(wanted); // not awaited: the page is already painted
}

// The open dialog may show cards of another tab: fetch those too, and history.
async function refreshDialogSources(shownTab) {
  const others = new Set(dialog.slots.map((d) => known.get(d.card.id)?.tab).filter((t) => t && t !== shownTab));
  loadHistory();
  await Promise.allSettled([...others].map(fetchTab));
  refreshDialog();
}

function setTab(name) {
  current = name;
  for (const a of document.querySelectorAll("nav a")) {
    if (a.dataset.tab === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  closeDialog();
  resetPage();
  $("map").hidden = true;
  $("sections").dataset.tab = name;
  $("events").hidden = name !== "dashboard";
  poll();
  pollEvents();
}

function schedule() {
  clearInterval(timer);
  timer = document.hidden ? null : setInterval(poll, POLL_MS);
}

function tick() {
  const now = new Date();
  $("clock").dateTime = now.toISOString();
  $("clock").textContent = clockTime(now);
  const age = dataAge(lastOkMs, now.getTime());
  $("age").hidden = lastOkMs === null || !age.warn;
  $("age").textContent = `▲ ${age.text}`;
}

// A click anywhere on a card or a problem line opens its dialog. Buttons, links and charts keep their own clicks.
document.querySelector("main").addEventListener("click", (e) => {
  const opener = e.target.closest("[data-open]");
  if (opener) return openCard(opener.dataset.open, opener.dataset.tab);
  const card = e.target.closest("#sections .card");
  if (!card || e.target.closest("button, a, .chart") || String(getSelection())) return;
  card.querySelector("[data-open]")?.focus({ preventScroll: true }); // so focus returns here on close
  openCard(card.dataset.id);
});

// Wires follow the layout: a new width, late fonts or a font size change.
new ResizeObserver(() => drawWires($("map"))).observe($("map"));
addEventListener("resize", () => drawWires($("map"))); // zooming moves the pixel grid even if the map keeps its size
document.fonts.ready.then(() => drawWires($("map")));

window.addEventListener("hashchange", () => setTab(resolveTab(location.hash)));
document.addEventListener("visibilitychange", () => {
  schedule();
  if (!document.hidden) poll();
});
document.addEventListener("keydown", (e) => {
  if (document.querySelector("dialog[open]")) return;
  const t = e.target;
  const editable = t instanceof HTMLElement && (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName));
  const mods = { ctrlKey: e.ctrlKey, metaKey: e.metaKey, altKey: e.altKey, editable };
  if (e.key === "/" && !editable && !e.ctrlKey && !e.metaKey && !e.altKey) {
    e.preventDefault();
    openSearch();
    return;
  }
  const tab = keyToTab(e.key, mods);
  if (tab) location.hash = `#${tab}`;
});

tick();
setInterval(tick, 1000);
setTab(current);
schedule();
pollSpark();
setInterval(pollSpark, SPARK_MS);
setInterval(pollEvents, EVENTS_MS);

if (isKiosk(location.search)) {
  document.body.classList.add("kiosk");
  $("kiosk-ind").hidden = false;
  let lastSwitch = Date.now();
  let lastInput = 0;
  let step = null;
  for (const ev of ["keydown", "pointerdown"]) document.addEventListener(ev, () => { lastInput = Date.now(); });
  setInterval(() => {
    const now = Date.now();
    const left = kioskRemainingMs(lastSwitch, lastInput, now);
    $("kiosk-ind").textContent = `Kiosk · next: ${TAB_TITLES[kioskNext(current)]} in ${Math.ceil(left / 1000)}s`;
    if (left === 0) {
      lastSwitch = now;
      location.hash = `#${kioskNext(current)}`;
      step = null;
      scrollTo(0, 0);
    } else if (current === "dashboard" && !(lastInput && now - lastInput < 120000) && step !== kioskStep(now - lastSwitch)) {
      step = kioskStep(now - lastSwitch);
      const server = document.querySelector('#map [data-anchor="server"] .tab');
      if (step === "server" && server) server.scrollIntoView(); else scrollTo(0, 0);
    }
  }, 1000);
}
