"""IDS/IPS events in the last 24h, from the existing udm_event_archive jsonl files (mounted read-only)."""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ..cards import card, clean_reason, iso

INTERVAL = 60
ARCHIVE = Path("/host/udm_events")
DAY_MS = 24 * 3600 * 1000
CARDS = {"ids": {"title": "IPS hits 24h", "icon": "unifi.png"}, "ids_feed": {"title": "IPS events", "icon": "unifi.png"}}
RISK_TONE = {"high": "bad", "critical": "bad", "medium": "warn"}


def summarize(lines, now_ms):
    events = blocked = high = 0
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("time", 0) < now_ms - DAY_MS:
            continue
        events += 1
        blocked += e.get("action") == "blocked"
        high += e.get("risk") in ("high", "critical")
    return {"events": events, "blocked": blocked, "high": high}


def _who(e):
    """" · device → destination", from whatever the record has."""
    src, dst = e.get("source") or {}, e.get("destination") or {}
    ends = [src.get("client_name") or src.get("host_name"), (dst.get("domains") or [None])[0]]
    ends = [x for x in ends if x]
    return " · " + " → ".join(ends) if ends else ""


def feed(lines, limit=20):
    events = []
    for line in lines:
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    events.sort(key=lambda e: e.get("time", 0), reverse=True)
    return [{"time": iso(datetime.fromtimestamp(e["time"] / 1000, timezone.utc)) if e.get("time") else "",
             "text": clean_reason(f'{(e.get("ips") or {}).get("signature") or "unknown signature"} · {e.get("action", "?")}{_who(e)}'),
             "tone": RISK_TONE.get(e.get("risk"), "neutral")} for e in events[:limit]]


async def fetch(client, env):
    files = sorted(ARCHIVE.glob("ips-*.jsonl"))[-2:]  # current + previous month covers any 24h window
    if not files:
        return [card("ids", status="degraded", reason="no IDS archive", interval=INTERVAL, **CARDS["ids"]),
                card("ids_feed", status="degraded", reason="no IDS archive", interval=INTERVAL, **CARDS["ids_feed"])]
    lines = [line for f in files for line in f.read_text(errors="replace").splitlines()]
    s = summarize(lines, int(time.time() * 1000))
    stats = [{"label": "Events", "value": s["events"], "tone": "warn" if s["events"] else "good", "spark": "ids_events"},
             {"label": "Blocked", "value": s["blocked"]},
             {"label": "High", "value": s["high"], "tone": "bad" if s["high"] else "neutral"}]
    return [card("ids", status="up", stats=stats, interval=INTERVAL, metrics={"ids_events": s["events"]}, **CARDS["ids"]),
            card("ids_feed", status="up", feed=feed(lines), interval=INTERVAL, **CARDS["ids_feed"])]
