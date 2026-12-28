// Pure display logic. No DOM here, so node --test can cover it.
export const TAB_NAMES = ["dashboard", "network", "homelab", "media", "pihole", "jeeves"];
export const TAB_TITLES = { dashboard: "Overview", network: "Network", homelab: "Server", media: "Media", pihole: "Pi-hole", jeeves: "Jeeves" };

const KIOSK_PERIOD_MS = 30000;
const KIOSK_PAUSE_MS = 120000;

export function isKiosk(search) {
  return new URLSearchParams(search).get("kiosk") === "1";
}

export function kioskNext(tab) {
  const tabs = TAB_NAMES.filter((t) => t !== "jeeves" && t !== "pihole"); // no pages to use or with who visits what on a wall display
  return tabs[(tabs.indexOf(tab) + 1) % tabs.length];
}

export function kioskRemainingMs(lastSwitchMs, lastInputMs, nowMs) {
  const nextSwitch = lastSwitchMs + KIOSK_PERIOD_MS;
  const pauseEnd = lastInputMs > 0 ? lastInputMs + KIOSK_PAUSE_MS : 0;
  const nextTime = Math.max(nextSwitch, pauseEnd);
  return Math.max(0, nextTime - nowMs);
}

// The Overview is taller than a screen: show its top half first, then the server panel.
export function kioskStep(elapsedMs) {
  return elapsedMs < KIOSK_PERIOD_MS / 2 ? "top" : "server";
}

export function resolveTab(hash) {
  const name = String(hash ?? "").replace(/^#/, "").toLowerCase();
  return TAB_NAMES.includes(name) ? name : "dashboard";
}

export function ageSeconds(iso, nowMs) {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  return Math.max(0, Math.round((nowMs - t) / 1000)); // future timestamps (clock skew) read as 0s
}

export function effectiveStatus(card, nowMs) {
  const age = ageSeconds(card.updated, nowMs);
  if (age === null) return "unknown";
  const staleable = card.status === "up" || card.status === "degraded";
  if (staleable && age > 3 * (card.interval || 60)) return "stale";
  return card.status;
}

export function ageText(sec) {
  if (sec < 60) return `${sec}s ago`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ago`;
  if (sec < 86400) return `${Math.floor(sec / 3600)}h ago`;
  return `${Math.floor(sec / 86400)}d ago`;
}

const ISO_DATETIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;

export function formatValue(v) {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  const s = String(v);
  if (ISO_DATETIME.test(s)) {
    const t = Date.parse(s);
    if (!Number.isNaN(t)) {
      return new Date(t).toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    }
  }
  return s;
}

export function cardKey(card) {
  const { updated, ...rest } = card; // age/staleness are refreshed in place; only content changes rebuild a card
  return JSON.stringify(rest);
}

export function seriesData(series) {
  return [series.x, ...series.lines.map((l) => l.values)];
}

export function nextFailures(count, ok) {
  return ok ? 0 : count + 1;
}

export function bannerVisible(count) {
  return count >= 3;
}

export function bannerText(failures, forbidden) {
  if (forbidden) return "This device is not authorized for AREA52 data";
  return bannerVisible(failures) ? "Backend unreachable — showing last data" : null;
}

const MARKS = {
  up: ["●", "Up"], degraded: ["▲", "Degraded"], stale: ["▲", "Stale"], down: ["■", "Down"], unknown: ["○", "Unknown"],
  off: ["○", "Off"], // on purpose: not a problem and not counted
};

export function statusMark(status) {
  const [shape, label] = MARKS[status] || MARKS.unknown;
  return { shape, label };
}

function counts(summary) {
  const c = summary?.counts || {};
  return { down: c.down || 0, degraded: (c.degraded || 0) + (c.stale || 0) };
}

export function statusText(summary) {
  if (!summary) return "";
  const { down, degraded } = counts(summary);
  const problems = down + degraded;
  const { up = 0, unknown = 0 } = summary.counts;
  if (!problems && !unknown) return `All ${up} up`;
  return [problems && `${problems} problem${problems === 1 ? "" : "s"}`, `${up} up`, unknown && `${unknown} unknown`]
    .filter(Boolean).join(", ");
}

export function statusTone(summary) {
  const { down, degraded } = counts(summary);
  if (down) return "down";
  if (degraded) return "degraded";
  return summary?.counts?.unknown ? "unknown" : "up";
}

export function attentionTotal(summary) {
  const { down, degraded } = counts(summary);
  return down + degraded;
}

export function titleText(n) {
  return n > 0 ? `(${n}) AREA52` : "AREA52";
}

export function faviconFor(summary) {
  const { down, degraded } = counts(summary);
  if (down) return "icons/area52-bad.svg";
  return degraded ? "icons/area52-warn.svg" : "icons/area52.svg";
}

export function dataAge(lastOkMs, nowMs) {
  if (lastOkMs === null || lastOkMs === undefined) return { text: "no data", warn: true };
  const s = Math.max(0, Math.round((nowMs - lastOkMs) / 1000));
  return { text: `Data ${s}s old`, warn: s > 30 };
}

export function durationText(sec) {
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}

export function sinceText(iso, nowMs) {
  const t = Date.parse(iso ?? "");
  if (Number.isNaN(t)) return "";
  const hhmm = new Date(t).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  return `since ${hhmm} (${durationText(Math.max(0, Math.round((nowMs - t) / 1000)))})`;
}

const isNum = (v) => typeof v === "number" && Number.isFinite(v);

export function sparkPath(values, w, h) {
  const nums = values.filter(isNum);
  if (nums.length < 2) return "";
  const min = Math.min(...nums), span = Math.max(...nums) - min || 1;
  const step = w / (values.length - 1);
  let d = "", pen = false;
  values.forEach((v, i) => {
    if (!isNum(v)) { pen = false; return; }
    d += `${pen ? "L" : "M"}${(i * step).toFixed(1)} ${(h - 1 - ((v - min) / span) * (h - 2)).toFixed(1)}`;
    pen = true;
  });
  return d;
}

export function sparkLast(values) {
  for (let i = values.length - 1; i >= 0; i--) if (isNum(values[i])) return values[i];
  return null;
}

export function sparkDelta(values) {
  const first = values.find(isNum);
  const last = sparkLast(values);
  return first === undefined || last === null ? null : last - first;
}

export function deltaText(d) {
  if (d === null || d === undefined) return "";
  const sign = d > 0 ? "+" : d < 0 ? "−" : "±";
  return `${sign}${formatValue(Math.abs(d))} vs 24h`;
}

const dayKey = (x) => `${x.getFullYear()}-${x.getMonth()}-${x.getDate()}`;

export function dayLabel(tsSec, nowMs) {
  const d = new Date(tsSec * 1000), n = new Date(nowMs);
  if (dayKey(d) === dayKey(n)) return "Today";
  const y = new Date(n);
  y.setDate(n.getDate() - 1);
  if (dayKey(d) === dayKey(y)) return "Yesterday";
  return d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

export function groupEvents(events, nowMs) {
  const out = [];
  for (const e of events) {
    const day = dayLabel(e.ts, nowMs);
    if (!out.length || out[out.length - 1].day !== day) out.push({ day, items: [] });
    out[out.length - 1].items.push(e);
  }
  return out;
}

export function eventTone(to) {
  return { up: "good", degraded: "warn", stale: "warn", down: "bad", new: "info" }[to] || "neutral";
}

export function keyToTab(key, mods = {}) {
  if (mods.ctrlKey || mods.metaKey || mods.altKey || mods.editable || key.length !== 1) return null;
  const i = "123456".indexOf(key);
  return i >= 0 ? TAB_NAMES[i] : null;
}

// Text in place of the 7-day bar while there is no answer to draw; null once there is one.
export function historyNote(history, failed) {
  if (history) return null;
  return failed ? "Could not load history" : "Loading history";
}

// Local midnights inside the from..to window (seconds), as percentages, for the labels under a history bar.
export function dayTicks(from, to) {
  const out = [];
  const d = new Date(from * 1000);
  for (d.setHours(24, 0, 0, 0); d / 1000 < to; d.setDate(d.getDate() + 1)) {
    out.push({ left: ((d / 1000 - from) * 100) / (to - from), label: d.toLocaleDateString("en-US", { weekday: "short" }) });
  }
  return out;
}
