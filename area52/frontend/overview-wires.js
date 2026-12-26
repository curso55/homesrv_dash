// The cables of the Overview map: measured from the panels on screen, drawn in one SVG behind them.
import { keys, sv } from "./overview-dom.js";
import { assignLanes, dashOffset, orthPath } from "./map.js";

// The moving dots run on one shared 125 ms timer: a CSS animation repainted every frame and cost 3x the CPU.
const still = matchMedia("(prefers-reduced-motion: reduce)");
let layer = null; // the SVG holding the cables
let timer = 0;

function step() {
  const now = performance.now();
  for (const dots of layer.querySelectorAll(".fl")) dots.setAttribute("stroke-dashoffset", dashOffset(now, dots.dataset.flow));
}

// Runs the timer only while there are dots to move on a visible Overview.
function animate() {
  const run = layer && !document.hidden && !still.matches && !layer.parentElement.hidden && layer.querySelector(".fl");
  if (run) {
    step(); // a redrawn cable joins at once
    timer ||= setInterval(step, 125);
  } else {
    clearInterval(timer);
    timer = 0;
  }
}

still.addEventListener("change", animate);
document.addEventListener("visibilitychange", animate);

function wireList(root) {
  const origin = root.getBoundingClientRect();
  const rect = (e) => {
    const r = e.getBoundingClientRect();
    return { x: r.left + r.width / 2 - origin.left, y: r.top + r.height / 2 - origin.top, left: r.left - origin.left,
      right: r.right - origin.left, top: r.top - origin.top, bottom: r.bottom - origin.top };
  };
  const at = (name) => root.querySelector(`[data-anchor="${name}"]`);
  const out = [];
  const router = at("router"), net = at("net"), server = at("server");
  if (!router || !net) return out;
  const rt = rect(router), n = rect(net);

  const wan = root.querySelector("[data-wan]");
  if (wan) {
    const p = rect(wan);
    out.push({ id: "wan", d: orthPath({ x: n.x, y: n.bottom - 4 }, { x: p.x, y: p.top }, rt.top - 14),
      color: wan.dataset.color, width: 4, dash: wan.dataset.dash, flow: wan.dataset.flow });
  }

  const links = [...root.querySelectorAll("[data-from]")].map((target) => {
    const b = rect(target);
    const gutter = target.classList.contains("gut");
    let a;
    if (target.dataset.from === "gap") { // no port drawing: leave between the last port and the first radio
      const radio = root.querySelector('[data-anchor^="wifi-"]');
      a = { x: radio ? rect(radio).left - 5 : rt.x, y: rt.bottom };
    } else {
      const from = at(target.dataset.from);
      if (!from) return null;
      a = { x: rect(from).x, y: rect(from).bottom };
    }
    if (gutter && !server) return null;
    const end = gutter ? { x: b.x, y: rect(server).top } : { x: b.right - 26, y: b.top };
    return { target, gutter, a, b: end, box: b, ax: a.x, bx: end.x };
  }).filter(Boolean);

  const tops = links.filter((l) => !l.gutter).map((l) => l.b.y);
  const top = tops.length ? Math.min(...tops) : rt.bottom + 100;
  const gap = Math.max(4, Math.min(11, (top - 40 - rt.bottom - 14) / Math.max(1, links.length - 1)));
  const lanes = assignLanes(links, top - 40, gap);
  links.forEach((l, i) => {
    const { from, color, width, dash, flow, label } = l.target.dataset;
    const wire = { id: l.gutter ? "server" : `${from}-${i}`, d: orthPath(l.a, l.b, lanes[i]), color, width: Number(width), dash, flow };
    if (label && l.gutter) wire.label = { text: label, x: l.b.x + 10, y: l.b.y - 9, anchor: "start" };
    else if (label) {
      // Beside the cable; above the panel's tab when the tab reaches that far.
      const tab = l.target.querySelector(".tab").getBoundingClientRect();
      const crowded = tab.right - origin.left > l.b.x - 80;
      wire.label = { text: label, x: l.b.x - 10, y: crowded ? tab.top - origin.top - 6 : l.b.y - 9, anchor: "end" };
    }
    out.push(wire);
  });

  const vpn = at("vpn");
  const offline = net.querySelector(".lost") ? "--off" : null;
  if (vpn) {
    const v = rect(vpn);
    out.push({ id: "vpn", d: `M${v.right} ${v.y}H${n.left + 8}`, color: offline ?? "--teal", width: 1.6, dash: "4 6" });
  }
  [...root.querySelectorAll('[data-anchor^="ext-"]')].forEach((e, i) => {
    const b = rect(e);
    out.push({ id: `ext-${i}`, d: `M${n.right - 14} ${n.y + i * 22}H${(n.right + b.left) / 2}V${b.y}H${b.left}`,
      color: offline ?? "--mute", width: 1.6, dash: "4 6" });
  });
  return out;
}

function wireGroup(w) {
  const path = (cls, color, width, dash) => {
    const p = sv("path", { d: w.d, "stroke-width": width, class: cls });
    p.style.setProperty("stroke", color);
    if (dash) p.setAttribute("stroke-dasharray", dash);
    return p;
  };
  const g = sv("g", {}, path("cable", `var(${w.color})`, w.width, w.dash));
  if (w.flow) {
    const dots = path("fl", w.dash ? `var(${w.color})` : "#eaf4ff", Math.max(2, w.width * 0.45), "1 25");
    dots.dataset.flow = w.flow;
    g.append(dots);
  }
  if (w.label) {
    const t = sv("text", { x: w.label.x, y: w.label.y, "text-anchor": w.label.anchor, class: "wl" });
    t.textContent = w.label.text;
    g.append(t);
  }
  return g;
}

// Only a cable that changed is replaced, so the dots on the others keep running.
export function drawWires(root) {
  const svg = root.querySelector(":scope > svg.wires");
  if (!svg) return;
  const narrow = matchMedia("(max-width: 1179px)").matches || !root.offsetWidth;
  const wires = narrow ? [] : wireList(root);
  if (root.classList.contains("old")) for (const w of wires) delete w.flow; // no moving dots on old data
  const old = new Map([...svg.children].map((g) => [g.dataset.id, g]));
  for (const w of wires) {
    const key = JSON.stringify(w);
    const have = old.get(w.id);
    old.delete(w.id);
    if (have && keys.get(have) === key) continue;
    const g = wireGroup(w);
    g.dataset.id = w.id;
    keys.set(g, key);
    if (have) have.replaceWith(g); else svg.append(g);
  }
  for (const g of old.values()) g.remove();
  layer = svg;
  animate();
}
