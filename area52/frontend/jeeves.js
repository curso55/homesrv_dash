// The Jeeves tab: is he there, what is he doing, his tasks, versions and routines. Reading only.
import { statusMark, ageText, durationText, effectiveStatus } from "./status.js";
import { node, text, put, fold } from "./overview-dom.js";

const KINDS = { // kind: [mark, word]
  waiting: ["degraded", "Needs your yes"], problem: ["down", "Problem"], repairing: ["degraded", "Repairing"],
  watching: ["up", "Watching"], reminder: ["up", "Reminder"], repaired: ["up", "Repaired"], "repair-failed": ["down", "Repair failed"],
  order: ["up", "Your order"], "order-failed": ["down", "Order failed"], looked: ["off", "Looked into"], told: ["up", "Told you"],
  reminded: ["up", "Reminded you"],
};
const DOING = { alert: "Looking into an alert", question: "Answering you", order: "Carrying out your order" };
const ROUTINES = [["checker", "Health check", "every 2 min"], ["watch", "Change watch", "every 15 min, against your baseline"],
  ["updates", "Update report", "Sundays 09:30"], ["state-backup", "Backup of his state", "every night 01:45"]];
const RULES = [
  ["On his own", ["Restart a crashed container, start one that is gone, run a failed job again", "At most twice in 6 hours for the same one, then he asks",
    "Explain an alert, watch something for you, remind you"]],
  ["After your yes in Discord", ["Restart, start or stop a container you name, or run a job", "Restart a protected one, such as Caddy, Vaultwarden or Pi-hole",
    "Snooze an alert, tick off a to-do"]],
  ["Never", ["Stop a protected container", "Change the router, block a device, install something or reboot", "Take orders from anyone but you, or from this page"]],
];

const clock = (d) => d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

// Time of day for today, otherwise with its date. ts: seconds, or null when nobody knows.
export function when(ts, now) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  if (d.toDateString() === new Date(now).toDateString()) return clock(d);
  return `${d.toLocaleDateString("en-US", { month: "short", day: "numeric" })}, ${clock(d)}`;
}
const day = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "—");
const secs = (ts, now) => Math.max(0, Math.round(now / 1000 - ts));
const ago = (ts, now) => (ts ? ageText(secs(ts, now)) : "—");
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

// Everything the tab says, as plain strings: tested without a browser.
export function jeevesView(card, now) {
  const j = card.jeeves ?? {};
  const known = effectiveStatus(card, now) !== "stale"; // the dashboard itself stopped reading him
  const online = known ? j.online ?? null : null;
  const c = j.checks ?? null;
  const late = !c || c.late || !known;
  const asOf = c && late ? `as of ${when(c.ts, now)}, may have changed` : null; // old numbers never pass for now
  const doing = online ? j.doing ?? [] : [];
  const open = [...(online ? j.waiting ?? [] : []).map((w) => ({ kind: "waiting", what: w.what, at: w.at,
    note: `asked in Discord, expires in ${durationText(Math.max(0, w.until - now / 1000))}` })), ...(c?.open ?? [])];
  const problems = (c?.open ?? []).filter((t) => t.kind === "problem" || t.kind === "repairing");
  const repairing = problems.find((t) => t.kind === "repairing");
  const task = (t) => ({ mark: KINDS[t.kind][0], kind: KINDS[t.kind][1], what: t.what || "—", note: t.note, at: when(t.at, now) });

  let head = ["unknown", "Unknown", card.reason || "no fresh status from him"];
  if (online) head = ["up", "Online", `listening in Discord${j.started ? `, up ${durationText(secs(j.started, now))}` : ""}`];
  else if (online === false) head = ["down", "Offline", `last sign of life ${ago(j.seen, now)}`];
  let doingNow = ["Not known", "his status file can't be read"];
  if (doing.length) {
    const d = doing[0];
    doingNow = [DOING[d.kind], [d.about.replace(/\.$/, ""), d.since && `started ${ago(d.since, now)}`, doing.length > 1 && `${doing.length - 1} more at the same time`]
      .filter(Boolean).join(", ")];
  } else if (online && late) doingNow = ["Not known", "his health check is not running"];
  else if (online && c.stood_down) doingNow = ["Standing down", "reports problems, repairs nothing until you end it"];
  else if (online && repairing) doingNow = ["Repairing", [repairing.what.replace(/\.$/, ""), repairing.note].filter(Boolean).join(", ")];
  else if (online) doingNow = ["Idle", c.stood_down === null ? "can't tell whether he may repair" : "nothing to do, watching your network"];
  else if (online === false) doingNow = ["No answer", late ? "his health check is silent too: no alerts from him" : "alerts still go out while the checks below keep running"];

  const { used = null, cap = null, keep = null } = c?.calls ?? {};
  const left = used === null || cap === null ? null : Math.max(0, cap - used);
  let { ok = null, failed = null } = c?.repairs ?? {};
  if (ok === null || failed === null) ok = failed = null; // half a count is no count
  const tiles = [
    { label: "Last check", value: ago(c?.ts, now), sub: !c ? "not known" : late ? "should be every 2 min" : "every 2 min", tone: c && late ? "bad" : "" },
    { label: "Open problems", value: c ? String(problems.length) : "—", sub: asOf ?? problems[0]?.what ?? (c ? "nothing open" : "not known"), tone: asOf || problems.length ? "warn" : "" },
    { label: "Repairs, 7 days", value: ok === null ? "—" : String(ok + failed), sub: asOf ?? (!ok && !failed ? "none needed" : failed ? `${failed} didn't hold or work` : "all held"), tone: asOf || failed ? "warn" : "" },
    { label: "Thinking left today", value: left === null ? "—" : `${left} of ${cap}`, sub: asOf ?? (left === null || keep === null ? "not known" : left === 0 ? "used up, comes back within a day" : left <= keep ? "only for your questions now" : `${keep} kept for your questions`),
      pct: !cap || left === null ? null : (100 * left) / cap, tone: asOf || left === 0 ? "warn" : "" },
  ];
  if (ok === null) tiles[2].sub = "not known";

  const h = known ? j.host : null;
  const versions = (h?.versions ?? []).map((v, i) => ({ number: v.number, date: day(v.date), what: `${i ? "Previous" : "Latest"}: ${v.what}`, now: i === 0 }));
  const line = [h && versions.length && (h.changes === null ? "Later changes not known" : h.changes ? `${plural(h.changes, "change")} since ${h.versions[0].number}, last ${when(h.changed, now)}` : "Nothing changed since"),
    online && j.started && `Running since ${when(j.started, now)}`].filter(Boolean).map((s) => `${s}.`).join(" ");
  const routines = ROUTINES.map(([id, name, rhythm]) => {
    const r = h?.routines?.[id];
    const bad = r && (!r.on || !r.ok);
    return { name, last: when(r?.last, now), known: Boolean(r?.last), bad: Boolean(bad), sub: !r ? `not known, ${rhythm}` : !bad && !r.last ? `no run since the server restarted, ${rhythm}` : bad ? `${r.on ? "last run failed" : "switched off"}, ${rhythm}` : rhythm };
  });
  return { tone: online === false ? "--bad" : !online ? "--off" : late || c.stood_down !== false ? "--warn" : "--teal",
           head: { mark: head[0], word: head[1], sub: head[2] }, now: { word: doingNow[0], sub: doingNow[1] }, tiles,
           open: open.map(task), closed: (c?.closed ?? []).map(task), tasksKnown: Boolean(c), asOf, versions, line, routines };
}

/* page */

const sign = (status) => {
  const e = text("span", `mark-${status}`, statusMark(status).shape);
  e.setAttribute("aria-hidden", "true"); // the word beside it says the same
  return e;
};

function tile(t) {
  let bar = null;
  if (t.pct !== undefined && t.pct !== null) {
    const fill = node("i");
    fill.style.setProperty("width", `${t.pct}%`);
    bar = node("span", "bar", fill);
  }
  return node("div", `hw ${t.tone}`, text("span", "s", t.label), text("b", "", t.value), text("span", `s ${t.tone ? "why" : ""}`, t.sub), bar);
}

const person = (v) => fold("jeeves", "Jeeves", "homelab warden, on homesrv", v.tone, null,
  node("div", "jh",
    node("div", "", node("p", "jo", sign(v.head.mark), " ", v.head.word), text("p", "s", v.head.sub)),
    node("div", "", text("p", "lab", "Right now"), text("p", "jo", v.now.word), text("p", "s", v.now.sub))),
  node("div", "hwr", v.tiles.map(tile)));

const row = (t) => node("li", "tk", sign(t.mark), text("span", "d", t.kind),
  node("span", "tw", t.what, t.note ? [" ", text("span", "s", t.note)] : null), text("span", "m d", t.at));

const list = (rows, empty) => node("ul", "", rows.length ? rows.map(row) : text("li", "s", empty));

const tasks = (v) => fold("tasks", "Tasks", v.asOf ?? (v.tasksKnown ? `${v.open.length} open` : ""), "--blue", null,
  text("p", "lab", "Open"), list(v.open, v.tasksKnown ? "Nothing open" : "Not known"),
  text("p", "lab", "Closed"), list(v.closed, v.tasksKnown ? "Nothing recent" : "Not known"));

const nw = (cls, name, right, sub) => node("div", `nw ${cls}`, node("div", "", text("b", "", name), text("span", "m", right)), text("span", "s", sub));

const versionBox = (v) => node("section", "box", text("h2", "", "Version"),
  v.versions.length ? v.versions.map((x) => nw(x.now ? "teal" : "", x.number, x.date, x.what)) : text("p", "s", "Not known"),
  v.line ? text("p", "s jl", v.line) : null);

const routineBox = (v) => node("section", "box", text("h2", "", "Routines"), v.routines.map((r) => nw(r.bad ? "bad" : r.known ? "teal" : "", r.name, r.last, r.sub)));

const rules = () => node("details", "box jd", text("summary", "", "What he may do"),
  node("div", "jr", RULES.map(([title, lines]) => node("div", "", text("p", "lab", title), node("ul", "", lines.map((l) => text("li", "", l)))))));

export function renderJeeves(root, card, now) {
  if (!root.querySelector(".jv")) {
    root.replaceChildren(node("div", "jv", node("div", "jm", node("div"), node("div")), node("div", "js", node("div"), node("div")), rules()));
  }
  const [who, what] = root.querySelector(".jm").children;
  const [version, routine] = root.querySelector(".js").children;
  const v = jeevesView(card, now);
  put(who, [v.tone, v.head, v.now, v.tiles], () => person(v));
  put(what, [v.open, v.closed, v.tasksKnown, v.asOf], () => tasks(v));
  put(version, [v.versions, v.line], () => versionBox(v));
  put(routine, v.routines, () => routineBox(v));
}
