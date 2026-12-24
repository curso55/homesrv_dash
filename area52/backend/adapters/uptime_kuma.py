"""Uptime Kuma monitor summary from its Prometheus /metrics endpoint."""
import re

from ..cards import card, lan
from ._http import need

INTERVAL = 30
BASE = "http://uptime-kuma:3001"
CARDS = {"uptime_kuma": {"title": "Uptime Kuma", "icon": "uptime-kuma.png", "link": lan("status")},
         "kuma_monitors": {"title": "Monitors", "icon": "uptime-kuma.png", "link": lan("status"), "wide": False}}
METRIC = re.compile(r'^monitor_(?P<metric>status|response_time|cert_days_remaining|cert_is_valid)'
                    r'\{(?P<labels>[^}]*)\}\s+(?P<value>-?\d+(?:\.\d+)?)\s*$')
NAME = re.compile(r'monitor_name="(?P<name>[^"]*)"')
STATE = {1: "up", 0: "down", 2: "pending", 3: "maintenance"}


def parse_all(text):
    out = {}
    for line in text.splitlines():
        m = METRIC.match(line)
        name = NAME.search(m["labels"]) if m else None
        if name:
            v = float(m["value"])
            out.setdefault(name["name"], {})[m["metric"]] = int(v) if m["metric"] == "status" else v
    return out


def parse_metrics(text):
    return {n: m["status"] for n, m in parse_all(text).items() if "status" in m}


def monitors_card(mon):
    rows = []
    for name in sorted(mon):
        m = mon[name]
        ms, cert = m.get("response_time"), m.get("cert_days_remaining")
        rows.append([name, STATE.get(m.get("status"), "?"), "—" if ms is None else round(ms),
                     f"{int(cert)}d" if cert and cert > 0 else "—"])
    # ponytail: info card, never degrades. Caddy `tls internal` certs report 0 days and cert_is_valid 0 in Kuma
    # (untrusted local CA), and down monitors already degrade the uptime_kuma card. Add a days threshold here
    # if a public-CA monitor is ever added.
    return card("kuma_monitors", status="up", interval=INTERVAL,
                table={"columns": ["Monitor", "State", "ms", "Cert"], "rows": rows}, **CARDS["kuma_monitors"])


async def fetch(client, env):
    r = await client.get(f"{BASE}/metrics", auth=("", need(env, "UPTIME_KUMA_KEY")))
    r.raise_for_status()
    mon = parse_all(r.text)
    monitors = {n: m["status"] for n, m in mon.items() if "status" in m}
    up = sum(1 for v in monitors.values() if v == 1)
    down = sorted(n for n, v in monitors.items() if v == 0)
    stats = [{"label": "Up", "value": up, "tone": "good"},
             {"label": "Down", "value": len(down), "tone": "bad" if down else "neutral"},
             {"label": "Total", "value": len(monitors)}]
    status, reason = ("degraded", "down: " + ", ".join(down)) if down else ("up", "")
    return [card("uptime_kuma", status=status, reason=reason, stats=stats, interval=INTERVAL, **CARDS["uptime_kuma"]),
            monitors_card(mon)]
