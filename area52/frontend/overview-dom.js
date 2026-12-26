// DOM helpers shared by the Overview's parts. Untrusted strings go through textContent only.
import { el } from "./cards.js";
import { statusMark } from "./status.js";
import { worstState } from "./map.js";

export const SVG_NS = "http://www.w3.org/2000/svg";
export const TONE = { down: "bad", degraded: "warn", stale: "warn", unknown: "unk", off: "unk" };
export const EDGE = { bad: "--bad", warn: "--warn" }; // panel borders: unknown keeps the normal colour
export const keys = new WeakMap(); // region or wire -> what it was built from

export function sv(tag, attrs = {}, ...kids) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  e.append(...kids);
  return e;
}

export function node(tag, cls, ...kids) {
  const e = el(tag, cls);
  e.append(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  return e;
}

// data-key brings keyboard focus back after a refresh, so it must be unique on the page.
export function button(cls, key, onClick, ...kids) {
  const b = node("button", cls, ...kids);
  b.type = "button";
  b.dataset.key = key;
  b.addEventListener("click", onClick);
  return b;
}

export const text = (tag, cls, value) => el(tag, cls, value);
export const colored = (e, name) => { e.style.setProperty("--c", `var(${name})`); return e; };

// Rebuild a region only when what it shows changed; keep keyboard focus.
export function put(region, data, build) {
  const key = JSON.stringify(data);
  if (keys.get(region) === key) return;
  keys.set(region, key);
  const focused = region.contains(document.activeElement) ? document.activeElement.dataset.key : undefined;
  region.replaceChildren(...[build()].flat().filter(Boolean));
  if (focused !== undefined) region.querySelector(`[data-key="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

/* dialogs */

export function openCards(ctx, title, ids, link) {
  const cards = ids.map((id) => ctx.cards.get(id)).filter(Boolean);
  if (!cards.length) cards.push(madeCard(ctx, "none", title, { status: "unknown", reason: "no data yet" }));
  ctx.open({ title, cards, link: link || cards.find((c) => c.link)?.link });
}

// A card the backend does not have (client list, bare container): no history to show for it.
export const madeCard = (ctx, id, title, extra) => ({
  id, title, status: "up", stats: [], icon: "", updated: new Date(ctx.now).toISOString(), interval: 86400,
  nohistory: true, ...extra,
});

/* panels */

export function fold(id, title, sub, colorName, onTitle, ...kids) {
  const head = onTitle ? button("tabb", `tab-${id}`, onTitle) : node("span", "tabb");
  head.append(text("b", "", title), " ", text("span", "", sub));
  const f = colored(node("div", "fold", node("div", "tab", head), ...kids), colorName);
  // A click on the panel's empty space does what its title does.
  if (onTitle) f.addEventListener("click", (e) => {
    if (!e.target.closest("button, a") && !String(getSelection())) head.click(); // selecting text is not a click
  });
  return f;
}

export function tile(key, onClick, label, value, sub, pct, problem) {
  const t = button(`hw ${problem?.tone ?? ""}`, key, onClick, text("span", "s", label), text("b", "", value),
    text("span", "s", sub), problem ? text("span", "s why", problem.text) : null);
  if (pct !== null && pct !== undefined) {
    const fill = el("i");
    fill.style.setProperty("width", `${Math.min(100, Math.max(0, pct))}%`);
    t.append(node("span", "bar", fill));
  }
  return t;
}

// Shape, word and reason of a state that is not up, else null. own: the name already on screen.
export function mark(state, own) {
  if (state.status === "up") return null;
  const { shape, label } = statusMark(state.status);
  const why = [state.title === own ? "" : state.title, state.reason].filter(Boolean).join(": ");
  return { tone: TONE[state.status] ?? "unk", word: `${shape} ${label}`, text: `${shape} ${label}${why ? `: ${why}` : ""}` };
}

export const trouble = (card, now) => (card
  ? mark(worstState([card.id], new Map([[card.id, card]]), now), card.title) : null);

export const statOf = (card, label) => card?.stats?.find((s) => s.label === label)?.value;
