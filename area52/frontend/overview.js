// The Blueprint Overview: the live network map and its wires.
// Router names, device names and reasons are untrusted: textContent only.
import { el, icon } from "./cards.js";
import { effectiveStatus, cardKey, formatValue, sparkLast } from "./status.js";
import {
  cableWidth, deviceBoxes, flowSeconds, rateText, speedText, netAddr, shortIp, agoText, forwardText, lastSeenText,
  oldNoteText, signalText, uptimeText, worstState, noDataText,
} from "./map.js";
import { sv, node, button, text, colored, put, openCards, madeCard, fold, mark, tile, trouble, statOf, keys, EDGE } from "./overview-dom.js";
import { serverPanel } from "./overview-server.js";

export { drawWires } from "./overview-wires.js";
export { openService } from "./overview-server.js";

const NA = "Not available from the router";
const SHOWN = 8;
const BAND_COLOR = { 5: "--vio", 2.4: "--grn", 6: "--teal" };

/* side columns */

function networkRows(networks) {
  if (!networks) return [text("p", "s", NA)];
  return networks.map((n) => {
    const color = !n.enabled || n.kind === "vpn-client" ? "--mute" : n.kind === "vpn-server" ? "--teal"
      : n.vlan === null ? "--blue" : "--mute";
    const what = { "vpn-server": "VPN server", "vpn-client": "VPN client" }[n.kind]
      ?? (n.vlan === null ? "home network" : `VLAN ${n.vlan}`);
    return colored(node("div", "nw",
      node("div", "", text("b", "", n.name || "No name"), text("span", "m", n.enabled ? netAddr(n.subnet) : "off")),
      text("span", "s", n.enabled ? what : `${what}, disabled`)), color);
  });
}

function openRows(forwards, facts) {
  const row = (title, value, note, on) => colored(node("div", "nw",
    node("div", "", text("span", "", title), text("span", "m", value)), text("span", "s", note)), on ? "--teal" : "--off");
  const active = forwards?.filter((f) => f.enabled).length;
  const summary = !forwards ? NA : active
    ? `${active} port forward${active === 1 ? " is" : "s are"} active` : "No port forwards are active";
  return [
    text("h2", "", "Open to the internet"), text("p", "s", summary),
    ...facts.map((f) => row(f.title, f.value, f.note, true)),
    ...(forwards ?? []).map((f) => row(f.name || "No name", f.enabled ? forwardText(f) : "off",
      f.enabled ? "port forward" : "port forward, disabled", f.enabled)),
  ];
}

function legend() {
  const line = (color, width, dash) => {
    const p = sv("path", { d: `M2 ${width % 2 ? 4.5 : 5}H56`, "stroke-width": width, "stroke-dasharray": dash || "none" });
    p.style.setProperty("stroke", color);
    return sv("svg", { viewBox: "0 0 58 10", "aria-hidden": "true" }, p);
  };
  const rows = [
    [line("var(--blue)", 7), "cable, 2.5 Gb/s"], [line("var(--blue)", 4), "cable, 1 Gb/s"],
    [line("var(--vio)", 3, "0 7"), "Wi-Fi 5 GHz"], [line("var(--grn)", 3, "0 7"), "Wi-Fi 2.4 GHz"],
    [line("var(--org)", 4), "internet"], [line("var(--mute)", 2, "4 6"), "over the internet, not a cable"],
    [text("span", "s", "moving"), "dots move faster with more traffic"],
  ];
  return node("div", "box", text("h2", "", "Legend"),
    node("div", "leg", rows.map(([mark, what]) => [mark, text("span", "s", what)])));
}

// A box beside the cloud: Cloudflare, Google Drive or the router's VPN.
function outsideBox(ctx, item, sub, wanUp, anchor) {
  const problem = trouble(ctx.cards.get(item.card), ctx.now);
  const b = button(`box sv ext ${problem?.tone ?? ""}${wanUp ? "" : " off"}`, `out-${item.card}`,
    () => openCards(ctx, item.title, [item.card]),
    icon(item.icon, item.title),
    node("span", "", text("b", "", item.title), text("span", "fx", problem?.text ?? sub)));
  b.dataset.anchor = anchor;
  return b;
}

/* internet and router */

function cloud(wan) {
  const up = wan.up;
  const path = sv("path", { d: "M52 118C20 118 6 100 8 84C10 66 28 58 44 60C46 36 70 24 92 32C104 6 152 -2 172 26C196 14 226 30 226 56C250 56 264 72 262 90C260 108 244 118 222 118Z" });
  if (!up) path.classList.add("lost");
  const c = node("div", "cloud", sv("svg", { viewBox: "0 0 270 122", preserveAspectRatio: "none", "aria-hidden": "true" }, path),
    node("div", "", text("b", "", "Internet"),
      text("div", "s", up ? `${rateText(wan.down_bps)} down, ${rateText(wan.up_bps)} up` : "■ no connection")));
  c.dataset.anchor = "net";
  return c;
}

function portDrawing(kind, anchor, number, name, speed, color, up) {
  const inside = kind === "sfp" ? sv("rect", { x: 8, y: 10, width: 26, height: 12, class: "slot" })
    : kind === "radio" ? sv("path", { d: "M12 19a12 12 0 0 1 18 0M16 23a6 6 0 0 1 10 0M8 15a18 18 0 0 1 26 0", class: "waves" })
      : sv("path", { d: "M10 24V13h5V9h12v4h5v11Z", class: "slot" });
  const p = colored(node("div", up ? "port" : "port unused", text("span", "", number),
    sv("svg", { viewBox: "0 0 42 32", "aria-hidden": "true" }, sv("rect", { x: 1, y: 1, width: 40, height: 30, rx: 4, class: "jack" }), inside),
    text("span", "nm", name), text("span", "", speed)), up ? color : "--off");
  p.dataset.anchor = anchor;
  p.title = `${number}: ${name}`;
  return p;
}

function portRow(t, boxes, serverPort, serverTitle) {
  const boxFor = (key) => boxes.find((b) => b.key === key);
  const wired = [...t.ports].sort((a, b) => a.n - b.n).map((p) => {
    const box = boxFor(`port-${p.n}`);
    const name = p.wan ? "WAN" : p.n === serverPort ? serverTitle : !box ? (p.up ? "unknown" : "free")
      : box.state === "off" ? "no link" : box.state === "unknown" && !box.asleep ? "unknown"
        : box.clients.length > 1 ? box.sub : box.title;
    const sfp = /sfp/i.test(p.name);
    const color = p.wan ? (t.wan.up ? "--org" : "--bad") : "--blue";
    const d = portDrawing(sfp ? "sfp" : "jack", `port-${p.n}`, sfp ? "SFP+" : p.n, name,
      p.up ? speedText(p.mbps) : box || p.wan ? "down" : "", color, p.up || p.wan);
    if (p.wan) Object.assign(d.dataset, { wan: "1", color: t.wan.up ? "--org" : "--bad", dash: t.wan.up ? "" : "3 9",
      flow: (t.wan.up && flowSeconds(t.wan.down_bps + t.wan.up_bps)) || "" });
    return d;
  });
  const radios = ["5", "2.4", "6"].map((band) => {
    const r = t.radios.find((x) => x.band === band);
    if (!r) return null;
    const n = boxFor(`wifi-${band}`)?.clients.length ?? 0;
    return portDrawing("radio", `wifi-${band}`, `${band} GHz`, n ? `${n} device${n === 1 ? "" : "s"}` : "none",
      r.channel ? `ch ${r.channel}` : "", BAND_COLOR[band], n > 0);
  });
  return node("div", "ports", wired, radios);
}

function routerTiles(ctx, t, wg) {
  const r = t.router;
  const open = (title, ids) => () => openCards(ctx, title, ids);
  const all = open("Router", ["udm", "ips", "ids", "wireguard"]);
  const pct = (v) => (v === null ? NA : `${Math.round(v)}%`);
  const ips = ctx.cards.get("ips"), vpn = ctx.cards.get("wireguard");
  const rules = statOf(ips, "Rules");
  const ipsProblem = mark(worstState(["ips", "ids"], ctx.cards, ctx.now), "IPS");
  const active = statOf(vpn, "Active");
  return node("div", "hwr",
    tile("r-cpu", all, "CPU", pct(r.cpu), r.temp === null ? NA : `${Math.round(r.temp)} °C`, r.cpu),
    tile("r-mem", all, "Memory", pct(r.mem), uptimeText(r.uptime), r.mem),
    tile("r-ips", open("IPS", ["ips", "ids"]), "IPS", formatValue(statOf(ips, "Mode")),
      `${formatValue(rules)} rules`, null, ipsProblem),
    tile("r-wg", open("WireGuard", ["wireguard"]), "WireGuard", active === undefined ? "—" : `${formatValue(active)} connected`,
      trouble(vpn, ctx.now)?.text ?? wg?.value ?? ""));
}

function routerPanel(ctx, t, boxes, serverPort) {
  const udm = trouble(ctx.cards.get("udm"), ctx.now);
  const ident = node("div", "", icon("unifi.png", "Router"), text("div", "m d", ctx.lab.router?.ip ?? ""));
  const f = fold("router", "Router", t.router.model, !t.wan.up ? "--bad" : EDGE[udm?.tone] ?? "--org",
    () => openCards(ctx, "Router", ["udm", "ips", "ids", "wireguard"]),
    udm ? text("p", `note ${udm.tone}`, udm.text) : null, // above the ports and beside the internet cable
    node("div", "rt", routerTiles(ctx, t, ctx.lab.open?.find((o) => o.title === "WireGuard")), ident,
      portRow(t, boxes, serverPort, ctx.lab.server.title)));
  f.dataset.anchor = "router";
  return f;
}

/* devices */

const clientTable = (clients) => ({ columns: ["Name", "IP", "Signal"],
  rows: clients.map((c) => [c.name || "No name", c.ip, c.signal === null || c.signal === undefined ? "" : `${c.signal} dBm`]) });

// What a device box opens: the hand-named device's card, else what the router reports about it.
function openBox(ctx, box, known) {
  if (known?.card) return openCards(ctx, box.title, [known.card]);
  const extra = box.clients.length ? { table: clientTable(box.clients) } : { stats: box.state === "off"
    ? [{ label: "Link", value: "No link" }]
    : [{ label: "Devices", value: box.asleep ? "Asleep or silent" : "No device reported" },
      { label: "Speed", value: speedText(box.mbps) }] };
  ctx.open({ title: box.title, cards: [madeCard(ctx, `list-${box.key}`, box.title, extra)] });
}

function clientList(ctx, box) {
  const row = (c) => [text("span", "", c.name || "No name"), text("span", "m", shortIp(c.ip)),
    text("span", c.signal < -80 && c.signal !== null ? "m weak" : "m", signalText(c.signal))];
  const rest = box.clients.length - SHOWN;
  return [node("div", "cl", box.clients.slice(0, SHOWN).map(row)),
    rest > 0 ? button("more", `more-${box.key}`, () => openBox(ctx, box), `and ${rest} more`) : null];
}

// One device on a cable: the hand-written one from homelab.json, or whatever the router calls it.
function deviceEntry(ctx, box, known, offline) {
  const client = box.clients[0];
  const card = ctx.cards.get(known?.card);
  const off = box.state === "off";
  const problem = off ? null : trouble(card, ctx.now);
  const seen = offline?.find((o) => o.ip && o.ip === known?.ip)?.last_seen;
  const facts = off ? ["no link", seen && `last seen ${lastSeenText(seen, ctx.now)}`].filter(Boolean).join(", ")
    : box.asleep ? "asleep or silent" : `${rateText(box.bps)} now`;
  return button(`sv plain ${problem?.tone ?? ""}`, `dev-${box.key}`,
    () => openBox(ctx, box, known),
    icon(known?.icon, box.title),
    node("span", "", text("b", "", off ? "○ Off" : known?.os ?? (client?.name || "No name")),
      text("span", "m", known?.ip ?? client?.ip ?? ""), text("span", "fx", facts),
      problem ? text("span", "fx why", problem.text) : null));
}

function deviceBox(ctx, t, box) {
  const port = box.port === null ? null : t.ports.find((p) => p.n === box.port);
  const known = box.clients.length < 2
    ? ctx.lab.wired?.find((w) => w.title === box.title) : undefined;
  const single = box.band === null && box.port !== null && (known || box.clients.length === 1);
  const color = box.band ? BAND_COLOR[box.band] : box.state === "up" ? "--blue" : box.state === "off" ? "--off" : "--mute";
  const silent = box.state === "unknown" && !box.asleep; // nothing known about what is there
  const body = silent
    ? [text("p", "", "No device reported"), text("p", "s", `${speedText(box.mbps)}. A switch or a silent device`)]
    : single ? [deviceEntry(ctx, box, known, t.offline)] : clientList(ctx, box);
  const sub = silent ? "○ unknown" : single ? "" : box.sub;
  const f = fold(box.key, box.title, sub, color, () => openBox(ctx, box, known), ...body);
  const problem = box.state === "off" ? null : trouble(ctx.cards.get(known?.card), ctx.now);
  if (problem?.tone === "bad" || problem?.tone === "warn") f.classList.add(problem.tone);
  if (box.state === "off") f.classList.add("off");
  f.append(text("p", "np s", box.band ? "Over Wi-Fi" : box.port === null ? "Port not reported" : `On router port ${box.port}`));

  // What drawWires needs to run this device's cable.
  const rate = port && box.state !== "off" && port.bps >= 1000 ? rateText(port.bps) : "";
  Object.assign(f.dataset, box.band
    ? { from: `wifi-${box.band}`, color: BAND_COLOR[box.band], width: 3, dash: "dots", flow: flowSeconds(box.bps) ?? "" }
    : box.port === null ? { from: "gap", color: "--blue", width: 2.5 }
      : box.state === "off" ? { from: box.key, color: "--off", width: 3, dash: "3 8", label: "no link" }
        : { from: box.key, color: box.state === "unknown" ? "--mute" : "--blue",
          width: Math.min(box.state === "unknown" ? 3 : 9, cableWidth(box.mbps) || 2.5), // up but no speed still shows
          flow: flowSeconds(box.bps) ?? "", label: rate });
  return f;
}

function offlineBox(ctx, offline) {
  if (offline && !offline.length) return null;
  const nowSec = ctx.now / 1000;
  const rows = (offline ?? []).map((o) => [o.name || "No name", shortIp(o.ip), agoText(o.last_seen, nowSec)]);
  const rest = rows.length - SHOWN;
  const all = () => ctx.open({ title: "Offline", cards: [madeCard(ctx, "list-offline", "Offline", offline
    ? { table: { columns: ["Name", "IP", "Last seen"], rows: offline.map((o) => [o.name || "No name", o.ip, `${agoText(o.last_seen, nowSec)} ago`]) } }
    : { status: "unknown", reason: NA })] });
  const f = fold("offline", "Offline", "seen in 30 days", "--line", all,
    !offline ? text("p", "s", NA) : node("div", "cl", rows.slice(0, SHOWN).map((r) => r.map((v, i) => text("span", i ? "m" : "", v)))),
    rest > 0 ? button("more", "more-offline", all, `and ${rest} more`) : null);
  f.classList.add("d");
  return f;
}

// The boxes in cable order, with a gap where homesrv's cable runs down to its panel.
function deviceRow(ctx, t, boxes, serverPort) {
  const cols = [], out = [];
  let gutter = null;
  if (serverPort !== null) {
    const p = t.ports.find((x) => x.n === serverPort);
    gutter = el("div", "gut");
    Object.assign(gutter.dataset, { from: `port-${serverPort}`, color: p?.up === false ? "--off" : "--blue",
      width: cableWidth(p?.mbps ?? 0) || 3, flow: flowSeconds(p?.bps) ?? "", label: p?.bps >= 1000 ? rateText(p.bps) : "" });
  }
  const addGutter = () => { out.push(gutter); cols.push("44px"); gutter = null; };
  for (const box of boxes) {
    if (gutter && (box.port === null || box.port >= serverPort)) addGutter();
    out.push(deviceBox(ctx, t, box));
    cols.push(`minmax(0,${box.clients.length > 1 || box.band ? 1.35 : box.state === "unknown" ? 0.9 : 1}fr)`);
  }
  if (gutter) addGutter();
  const gone = offlineBox(ctx, t.offline);
  if (gone) { out.push(gone); cols.push("minmax(0,1.25fr)"); }
  const row = node("div", "dev", out);
  row.style.setProperty("--cols", cols.join(" "));
  return row;
}

/* page */

function skeleton(root) {
  if (root.firstElementChild) return;
  const region = (cls) => el("div", cls);
  root.append(sv("svg", { class: "wires", "aria-hidden": "true" }), region("al old-note"),
    node("div", "ov",
      node("div", "side left", region("nets"), legend()),
      node("div", "mid", node("div", "up", region("vpn"), region("net")), region("router")),
      node("div", "side right", region("outside"), region("open"))),
    region("devices"), region("server"));
}

function renderRouterSide(q, ctx, t, boxes, serverPort) {
  const cardsKey = (ids) => ids.map((id) => (ctx.cards.has(id) ? [cardKey(ctx.cards.get(id)), effectiveStatus(ctx.cards.get(id), ctx.now)] : id));
  const wgFact = ctx.lab.open?.find((o) => o.title === "WireGuard");
  const wg = ctx.cards.get("wireguard");
  put(q("nets"), [t.networks], () => node("div", "box", text("h2", "", "Networks"), networkRows(t.networks)));
  const active = statOf(wg, "Active");
  put(q("vpn"), [cardsKey(["wireguard"]), t.wan.up], () => outsideBox(ctx,
    { title: "Remote access", card: "wireguard", icon: "wireguard.png" },
    active === undefined ? "WireGuard" : `WireGuard, ${formatValue(active)} connected`, t.wan.up, "vpn"));
  put(q("net"), [t.wan], () => cloud(t.wan));
  put(q("router"), [t.router, t.ports, t.radios, t.wan, serverPort,
    boxes.map((b) => [b.key, b.title, b.sub, b.state, b.clients.length]),
    cardsKey(["udm", "ips", "ids", "wireguard"]), wgFact], () => routerPanel(ctx, t, boxes, serverPort));
  const outside = ctx.lab.cloud ?? [];
  put(q("outside"), [outside, cardsKey(outside.map((o) => o.card)), t.wan.up],
    () => outside.map((o, i) => outsideBox(ctx, o, o.note, t.wan.up, `ext-${i}`)));
  put(q("open"), [t.forwards, ctx.lab.open], () => node("div", "box", openRows(t.forwards, ctx.lab.open ?? [])));
  put(q("devices"), [t.clients, t.ports, t.offline && t.offline.map((o) => [o, agoText(o.last_seen, ctx.now / 1000)]),
    boxes.map((b) => b.bps), cardsKey((ctx.lab.wired ?? []).map((w) => w.card))], () => deviceRow(ctx, t, boxes, serverPort));
}

export function renderOverview(root, { tab, topology, homelab, spark, now }, openDialog) {
  // homelab.json arriving (or changing) after the first paint rebuilds everything.
  const labKey = JSON.stringify(homelab);
  if (keys.get(root) !== labKey) root.replaceChildren();
  keys.set(root, labKey);
  skeleton(root);
  const q = (cls) => root.querySelector(`.${cls}`);
  const ctx = {
    lab: homelab, spark, now, open: openDialog,
    cards: new Map(tab.sections.flatMap((s) => s.cards).map((c) => [c.id, c])),
    containers: topology?.containers ?? {},
  };
  const t = topology?.topology ?? null;
  const note = t ? oldNoteText(topology, now) : "";
  q("old-note").hidden = !note;
  q("old-note").textContent = note;
  root.classList.toggle("old", Boolean(note));
  root.classList.toggle("empty-map", !t);
  const serverPort = t?.clients.find((c) => c.ip && c.ip === homelab.server.ip)?.port ?? null;

  if (t) {
    renderRouterSide(q, ctx, t, deviceBoxes(t, homelab), serverPort);
  } else {
    for (const cls of ["nets", "vpn", "net", "outside", "open", "devices"]) put(q(cls), null, () => null);
    const why = noDataText(topology);
    put(q("router"), why, () => node("div", "box nodata", text("h2", "", why)));
  }
  put(q("server"), [homelab.server, homelab.groups, homelab.pipeline, serverPort, ctx.containers,
    [...ctx.cards.values()].map((c) => [cardKey(c), effectiveStatus(c, now)]),
    (homelab.server.hardware ?? []).flatMap((h) => [h.metric, h.extra]).map((k) => sparkLast(spark.series[k] ?? []))], () => serverPanel(ctx, serverPort));
}
