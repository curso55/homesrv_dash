// The homesrv panel: hardware, every service in its group, the media pipeline.
import { el, icon } from "./cards.js";
import { sparkLast } from "./status.js";
import { factText, serviceState, worstState } from "./map.js";
import { button, EDGE, fold, madeCard, mark, node, openCards, text, tile, TONE, trouble } from "./overview-dom.js";

function containerDialog(ctx, service, state) {
  const found = ctx.containers[service.container];
  ctx.open({ title: service.title, link: service.link, cards: [madeCard(ctx, `container-${service.container}`, service.title, {
    status: state.status, reason: state.reason,
    stats: [{ label: "Container", value: found ?? (state.status === "off" ? "off" : "not listed") }, ...(service.note ? [{ label: "What it does", value: service.note }] : [])],
  })] });
}

// A service's dialog: its cards, or what the container list says about it.
export function openService(ctx, service, state) {
  if (service.cards?.length) openCards(ctx, service.title, service.cards, service.link);
  else containerDialog(ctx, service, state);
}

function serviceButton(ctx, service, { small = false } = {}) {
  const card = ctx.cards.get(service.cards?.[0]);
  const state = serviceState(service, ctx.cards, ctx.containers, ctx.now);
  const up = state.status === "up";
  const problem = mark(state, service.title);
  const fact = problem?.text ?? service.note ?? factText(card);
  const link = service.link ?? card?.link ?? "";
  const address = service.address ?? link.replace(/^https:\/\//, "").replace(/\/.*$/, "");
  const b = button(`sv ${TONE[state.status] ?? ""}`, `${small ? "pipe" : "svc"}-${service.cards?.[0] ?? service.container}`,
    () => openService(ctx, service, state),
    icon(service.icon ?? card?.icon, service.title),
    node("span", "", text("b", "", service.title),
      small ? (up ? null : text("span", "fx", problem.word)) : text("span", "fx", fact),
      !small && address ? text("span", "m", address) : null),
    el("i", "dot"), up ? text("span", "sr", "Up") : null);
  b.title = `${service.title}: ${up ? `Up, ${fact}` : fact}`;
  return b;
}

// Live where the homesrv card carries the number, else the last point of the 24 h line.
function metric(ctx, card, key) {
  const stat = card?.stats?.find((s) => s.spark === key || (key === "gpu_pct" && s.label === "GPU"));
  const value = stat ? parseFloat(stat.value) : sparkLast(ctx.spark.series[key] ?? []);
  return Number.isFinite(value) ? value : null;
}

function hardwareTile(ctx, h, i) {
  const server = ctx.cards.get(ctx.lab.server.card);
  const ids = h.cards?.length ? h.cards : [ctx.lab.server.card];
  const state = worstState(ids, ctx.cards, ctx.now);
  // The server's own reason is written once, at the top of its panel.
  let problem = mark(state, h.label);
  if (problem && state.title === server?.title) problem = { ...problem, text: problem.word };
  // Its numbers are gone only when the server card is down, stale or unknown.
  const live = ["up", "degraded"].includes(worstState([ctx.lab.server.card], ctx.cards, ctx.now).status);
  const pct = h.metric && live ? metric(ctx, server, h.metric) : null;
  const temp = h.extra && live ? metric(ctx, server, h.extra) : null;
  const count = h.count === "containers" ? Object.keys(ctx.containers).length : 0;
  const sub = [pct === null ? null : `${Math.round(pct)}% used`, temp === null ? null : `${Math.round(temp)} °C`,
    count ? `${count} containers` : null, h.note].filter(Boolean).join(", ");
  return tile(`hw-${i}`, () => openCards(ctx, h.label, ids), h.label, h.name, sub, pct, problem);
}

function pipeline(ctx) {
  const services = ctx.lab.groups.flatMap((g) => g.services);
  const find = (id) => services.find((s) => s.cards?.[0] === id) ?? { title: ctx.cards.get(id)?.title ?? id, cards: [id] };
  const steps = ctx.lab.pipeline.map((ids, i) => [
    i ? node("span", "ar s", text("span", "", ctx.lab.pipeline_labels?.[i - 1] ?? ""), text("b", "", "→")) : null,
    node("div", "step", ids.map((id) => serviceButton(ctx, find(id), { small: true }))),
  ]);
  return node("div", "box", text("h2", "", "Media pipeline"), text("p", "s", "how a request ends up in Jellyfin"),
    node("div", "pipe", steps.flat()));
}

export function serverPanel(ctx, serverPort) {
  const { server, groups } = ctx.lab;
  const group = (g) => node("div", "group", text("p", "lab", g.title), g.services.map((s) => serviceButton(ctx, s)));
  const problem = trouble(ctx.cards.get(server.card), ctx.now);
  const sub = [server.ip, serverPort === null ? null : `port ${serverPort}`].filter(Boolean).join(", ");
  const hardware = server.hardware?.length
    ? node("div", "", text("p", "lab", "Hardware"), server.hardware.map((h, i) => hardwareTile(ctx, h, i))) : null;
  const split = ctx.lab.pipeline ? 3 : groups.length;
  const f = fold("server", server.title, sub, EDGE[problem?.tone] ?? "--blue",
    () => openCards(ctx, server.title, [server.card]),
    problem ? text("p", `note ${problem.tone}`, problem.text) : null,
    node("div", `sg${hardware ? "" : " nohw"}${ctx.lab.pipeline ? "" : " flat"}`, hardware,
      node("div", "three", groups.slice(0, split).map(group), ctx.lab.pipeline ? pipeline(ctx) : null),
      split < groups.length ? node("div", "", groups.slice(split).map(group)) : null));
  f.dataset.anchor = "server";
  return f;
}
