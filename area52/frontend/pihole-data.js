// What the Pi-hole tab works out from a day of lookups. No DOM, so node --test covers it.
// A lookup is [time, id, domain, ip, kind, rule]. kind: b blocked, x blocked by a name behind it, c from memory, f looked up.
export const SLOT_S = 600;
const DAY_S = 86400;
export const isBlocked = (r) => r[4] === "b" || r[4] === "x";

// Joins an answer of /api/pihole to what the page already has: from `from` on, the answer is the truth.
export function merge(rows, answer) {
  const cut = (at) => { // first row at or after a time; rows are in order of arrival
    const i = rows.findIndex((r) => r[0] >= at);
    return i < 0 ? rows.length : i;
  };
  const fresh = answer.rows.map(([t, id, d, dev, k, rule]) => [t, id, answer.domains[d], answer.devices[dev].ip, k, rule]);
  return rows.slice(cut(answer.upto - DAY_S), cut(answer.from)).concat(fresh);
}

export function deviceName(ip, name) {
  if (name === "localhost") return "This server";
  if (name === "pi.hole") return "This server, LAN side";
  return (name || "").split(".")[0] || `No name, .${ip.split(".").pop()}`;
}

// filter: { dev, dom, slot, kind, q }. skip: a list does not narrow itself, so its other lines stay to click.
export function passes(r, f, skip) {
  return (skip === "dev" || f.dev === null || r[3] === f.dev)
    && (skip === "dom" || f.dom === null || r[2] === f.dom)
    && (skip === "slot" || f.slot === null || Math.floor(r[0] / SLOT_S) * SLOT_S === f.slot)
    && (f.kind === "all" || (f.kind === "blocked") === isBlocked(r))
    && (!f.q || r[2].includes(f.q));
}

export const isFiltered = (f) => f.dev !== null || f.dom !== null || f.slot !== null || f.kind !== "all" || Boolean(f.q);

export function totals(rows) {
  let blocked = 0, memory = 0;
  const domains = new Set(), devices = new Set();
  for (const r of rows) {
    if (isBlocked(r)) blocked++; else if (r[4] === "c") memory++;
    domains.add(r[2]);
    devices.add(r[3]);
  }
  return { all: rows.length, blocked, memory, domains: domains.size, devices: devices.size };
}

// Lookups per value of one column, most first: [{ id, all, blocked }]
export function rank(rows, column, most) {
  const m = new Map();
  for (const r of rows) {
    let e = m.get(r[column]);
    if (!e) m.set(r[column], e = { id: r[column], all: 0, blocked: 0 });
    e.all++;
    if (isBlocked(r)) e.blocked++;
  }
  return [...m.values()].sort((a, b) => b.all - a.all).slice(0, most);
}

// 24 hours in ten-minute bars [start, blocked, from memory, looked up], empty ones included.
export function bars(rows, upto) {
  const last = Math.floor(upto / SLOT_S) * SLOT_S, first = last - DAY_S;
  const out = Array.from({ length: DAY_S / SLOT_S + 1 }, (_, i) => [first + i * SLOT_S, 0, 0, 0]);
  for (const r of rows) {
    const bar = out[Math.floor((r[0] - first) / SLOT_S)];
    if (bar) bar[isBlocked(r) ? 1 : r[4] === "c" ? 2 : 3]++;
  }
  return out;
}

// Newest first; the same question by the same device several times in a row is one line with a count.
export function lines(rows, most) {
  const out = [];
  for (let i = rows.length - 1; i >= 0; i--) {
    const r = rows[i], p = out.at(-1);
    if (p && p.row[2] === r[2] && p.row[3] === r[3] && p.row[4] === r[4]) p.times++;
    else if (out.length === most) return { lines: out, more: true };
    else out.push({ row: r, times: 1 });
  }
  return { lines: out, more: false };
}

// One device asking for one blocked domain over and over: the thing most worth a look. Null if nothing stands out.
export function oddity(rows) {
  const m = new Map();
  let blocked = 0;
  for (const r of rows) {
    if (!isBlocked(r)) continue;
    blocked++;
    const key = `${r[3]} ${r[2]}`;
    m.set(key, (m.get(key) ?? 0) + 1);
  }
  const [key, times] = [...m].reduce((a, b) => (b[1] > a[1] ? b : a), ["", 0]);
  if (times < 200 || times / blocked < 0.2) return null;
  const [dev, dom] = key.split(" ");
  return { dev, dom, times, share: Math.round((100 * times) / blocked) };
}

// Why this lookup ended the way it did. lists: from the answer, each with the number Pi-hole gives its rule.
export function reason(row, lists) {
  const [, , , , kind, rule] = row;
  if (kind === "c") return "Allowed. Pi-hole still had the answer in memory.";
  if (kind === "f") return "Allowed. The answer was looked up on the internet.";
  const by = rule > 0 ? "your own rule" : lists?.find((l) => l.rule === rule)?.name ?? (rule ? "one of your lists" : "a rule built into Pi-hole");
  return kind === "x" ? `Blocked: it leads to another address, and that one is blocked by ${by}.` : `Blocked by ${by}.`;
}

// What Pi-hole does with a domain now. row: a lookup of it, if any. paused: blocking is off for now.
export function verdictText(v, row, paused) {
  const by = { rule: "your own rule", pattern: "a pattern you set", list: v.list }[v.by];
  if (v.blocked) return `${paused ? "Reachable while blocking is off, otherwise blocked" : "Blocked now,"} by ${by}.`;
  if (v.by) return `Allowed now, by ${by}.`;
  if (row?.[4] === "x") return "It is on no list itself, but it leads to a blocked address.";
  if (row?.[4] === "b" && row[5] === 0) return "Blocked by a rule built into Pi-hole.";
  return "Allowed now: it is on no list.";
}

export const looksLikeDomain = (q) => /^([a-z0-9_-]+\.)+[a-z][a-z0-9-]+$/.test(q);
