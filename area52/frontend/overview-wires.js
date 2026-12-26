// The cables of the Overview map: measured from the panels on screen, drawn in one SVG behind them.
import { keys, sv } from "./overview-dom.js";
import { assignLanes, besideTab, dashOffset, orthPath, snapLine, snapWidth } from "./map.js";

// The moving dots run on one shared 125 ms timer: a CSS animation repainted every frame and cost 3x the CPU.
const still = matchMedia("(prefers-reduced-motion: reduce)");
let layer = null; // the SVG holding the cables
let timer = 0;

function step() {
  const now = performance.now();
  for (const dots of layer.querySelectorAll(".fl")) dots.setAttribute("stroke-dashoffset", dashOffset(now, dots.dataset.flow, Number(dots.dataset.hop)));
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

// Panels sit on fractions of a pixel, and browsers differ in how they round a drawing that does. So put it on a whole one.
function placeOnPixel(svg, root) {
  const r = root.getBoundingClientRect(), dpr = devicePixelRatio;
  const left = Math.round((r.left + scrollX) * dpr) / dpr - scrollX, top = Math.round((r.top + scrollY) * dpr) / dpr - scrollY;
  svg.style.setProperty("left", `${left - r.left}px`);
  svg.style.setProperty("top", `${top - r.top}px`);
  return { left, top };
}

function wireList(root, origin) {
  const rect = (e) => {
    const r = e.getBoundingClientRect();
    return { x: r.left + r.width / 2 - origin.left, y: r.top + r.height / 2 - origin.top, left: r.left - origin.left,
      right: r.right - origin.left, top: r.top - origin.top, bottom: r.bottom - origin.top };
  };
  const dpr = devicePixelRatio;
  const sx = (x, width) => snapLine(x, width, dpr);
  const sy = (y, width) => snapLine(y, width, dpr);
  // A cable from a to b along laneY, on whole pixels.
  const cable = (a, b, laneY, width) => orthPath({ x: sx(a.x, width), y: sy(a.y, width) }, { x: sx(b.x, width), y: b.y }, sy(laneY, width));
  const at = (name) => root.querySelector(`[data-anchor="${name}"]`);
  const out = [];
  const router = at("router"), net = at("net"), server = at("server");
  if (!router || !net) return out;
  const rt = rect(router), n = rect(net);

  // The cloud covers the start of its lines, so they need not follow its outline.
  const wan = root.querySelector("[data-wan]"), tiles = root.querySelector(".hwr");
  if (wan && tiles) { // through the gap between the middle tiles, then along under them
    const p = rect(wan), h = rect(tiles);
    out.push({ id: "wan", d: cable({ x: h.x, y: n.y }, { x: p.x, y: p.top - 2 }, h.bottom + 11, 4),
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
      a = { x: rect(from).x, y: rect(from).bottom + 3 };
    }
    if (gutter && !server) return null;
    const end = gutter ? { x: b.x, y: rect(server).top } : { x: b.right - 26, y: b.top };
    if (Math.abs(end.x - a.x) <= 14) end.x = a.x; // straight beats a tiny kink
    end.x = besideTab(end.x, rect((gutter ? server : target).querySelector(".tab")).right, gutter ? b.right + 6 : b.right - 14);
    return { target, gutter, a, b: end, box: b, ax: a.x, bx: end.x };
  }).filter(Boolean);

  const tops = links.filter((l) => !l.gutter).map((l) => l.b.y);
  const top = tops.length ? Math.min(...tops) : rt.bottom + 100;
  const gap = Math.max(4, Math.min(11, (top - 40 - rt.bottom - 14) / Math.max(1, links.length - 1)));
  const lanes = assignLanes(links, top - 40, gap);
  links.forEach((l, i) => {
    const { from, color, width, dash, flow, label } = l.target.dataset;
    const wire = { id: l.gutter ? "server" : `${from}-${i}`, d: cable(l.a, l.b, lanes[i], Number(width)), color, width: Number(width), dash, flow };
    if (label && l.gutter) {
      const tab = rect(server.querySelector(".tab")); // above the tab when the tab reaches that far
      wire.label = { text: label, x: l.b.x + 10, y: tab.right > l.b.x ? tab.top - 6 : l.b.y - 9, anchor: "start" };
    } else if (label) {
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
    out.push({ id: "vpn", d: `M${v.right} ${sy(v.y, 1.6)}H${n.x}`, color: offline ?? "--teal", width: 1.6, dash: "4 6" });
  }
  [...root.querySelectorAll('[data-anchor^="ext-"]')].forEach((e, i) => {
    const b = rect(e);
    let y = Math.min(n.bottom - 8, Math.max(n.top + 24, b.y)); // straight wherever the cloud is tall enough
    if (Math.abs(y - b.y) <= 6) y = b.y;
    const mid = (n.right + b.left) / 2;
    out.push({ id: `ext-${i}`, d: y === b.y ? `M${b.left} ${sy(y, 1.6)}H${n.x}`
      : `M${b.left} ${sy(b.y, 1.6)}H${sx(mid, 1.6)}V${sy(y, 1.6)}H${n.x}`,
      color: offline ?? "--mute", width: 1.6, dash: "4 6" });
  });
  return out;
}

const DOTTED = 7; // px from dot to dot on a Wi-Fi line; every fourth dot is lit

function wireGroup(w) {
  const dotted = w.dash === "dots", dash = dotted ? `0 ${DOTTED}` : w.dash;
  const path = (cls, color, width, dash) => {
    const p = sv("path", { d: w.d, "stroke-width": snapWidth(width, devicePixelRatio), class: cls });
    p.style.setProperty("stroke", color);
    if (dash) p.setAttribute("stroke-dasharray", dash);
    return p;
  };
  const g = sv("g", {}, path("cable", `var(${w.color})`, w.width, dash));
  if (w.flow) {
    const dots = path("fl", "#eaf4ff", dotted ? w.width : Math.max(2, w.width * 0.45), dotted ? `0 ${4 * DOTTED}` : "1 25");
    dots.dataset.flow = w.flow;
    dots.dataset.hop = dotted ? DOTTED : 0;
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
  const wires = narrow ? [] : wireList(root, placeOnPixel(svg, root));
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
