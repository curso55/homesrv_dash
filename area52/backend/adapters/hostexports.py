"""Falco + DNSSEC cards from host-exporter JSON files."""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ..cards import card, clean_reason, iso
from ..fmt import duration

INTERVAL = 300  # exporter runs every 5 min; stale after 3x = 15 min
EXPORTS = Path("/host/exports")
CARDS = {
    "falco": {"title": "Falco 24h", "icon": ""},
    "dnssec": {"title": "DNSSEC", "icon": "unbound.png"},
    "falco_feed": {"title": "Falco events", "icon": ""},
    "backup_history": {"title": "Backup history (30d)", "icon": "google-drive.png"},
    "jobs": {"title": "Scheduled jobs", "icon": ""},
    "tunnel_isolation": {"title": "Tunnel isolation", "icon": "cloudflared.png"},
    "images": {"title": "Image age", "icon": "docker.png", "wide": False},
}


def load(name):
    try:
        data = json.loads((EXPORTS / f"{name}.json").read_text())
        return data, iso(datetime.fromisoformat(data["generated"].replace("Z", "+00:00")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):  # unreadable/malformed: treated as missing
        return None, None


def falco_card(data, updated):
    counts = data["counts"]
    crit = counts.get("Critical", 0) + counts.get("Emergency", 0) + counts.get("Alert", 0)
    stats = [{"label": "Critical", "value": crit, "tone": "bad" if crit else "good", "spark": "falco_critical", "delta": True},
             {"label": "Warning", "value": counts.get("Warning", 0), "tone": "warn" if counts.get("Warning") else "neutral"},
             {"label": "Notice", "value": counts.get("Notice", 0)}]
    status, reason = ("degraded", f"{crit} critical in 24h") if crit else ("up", "")
    return card("falco", status=status, reason=reason, stats=stats, interval=INTERVAL, updated=updated,
                metrics={"falco_critical": crit}, **CARDS["falco"])


def dnssec_card(data, updated):
    if not data["signed_ad"]:
        status, reason = "down", "not validating signed zones"
    elif not data["bogus_servfail"]:
        status, reason = "down", "not rejecting bogus signatures"
    else:
        status, reason = "up", ""
    stats = [{"label": "Validating", "value": "OK" if status == "up" else "FAIL", "tone": "good" if status == "up" else "bad"}]
    return card("dnssec", status=status, reason=reason, stats=stats, interval=INTERVAL, updated=updated, **CARDS["dnssec"])


PRIORITY_TONE = {"Emergency": "bad", "Alert": "bad", "Critical": "bad", "Error": "bad", "Warning": "warn"}
UNITS = ["homelab-backup", "vaultwarden-backup"]


def falco_feed_card(data, updated):
    feed = [{"time": e["time"], "text": clean_reason(f'{e["priority"]}: {e["text"]}'),
             "tone": PRIORITY_TONE.get(e["priority"], "neutral")} for e in data.get("events", [])]
    return card("falco_feed", status="up", feed=feed, interval=INTERVAL, updated=updated, **CARDS["falco_feed"])


def backup_history_card(data, updated):
    days = data["days"]
    rows = [[d, *(("FAILED" if days[d].get(u) == "failed" else days[d].get(u, "—")) for u in UNITS)]
            for d in sorted(days, reverse=True)[:30]]
    failed = sum(1 for d in days if "failed" in days[d].values())
    stats = [{"label": "OK days", "value": len(days) - failed, "tone": "good"},
             {"label": "Failed days", "value": failed, "tone": "bad" if failed else "neutral"}]
    return card("backup_history", status="up", stats=stats, interval=INTERVAL, updated=updated,
                table={"columns": ["Date", "homelab", "vaultwarden"], "rows": rows}, **CARDS["backup_history"])


TUNNEL_MAX_AGE_S = 45 * 60  # 3 x the 15-min tunnel-isolation-check timer
IMAGE_OLD_D = 180


def _span(seconds):
    return f"{int(seconds)}s" if seconds < 60 else duration(seconds)


def jobs_card(data, updated, now=None):
    now = time.time() if now is None else now
    rows, failed, late, inactive = [], [], [], []
    for unit, j in data["units"].items():
        ok = j["result"] == "success"
        running = bool(j["started"]) and j["finished"] < j["started"]  # oneshot still active: no next elapse yet
        if not ok:
            failed.append(unit)
        if j["next"] == 0 and not running:
            inactive.append(unit)
        period = j["next"] - j["last"] if j["next"] and j["last"] else 0
        # a timer faster than the exporter always looks a bit late in a snapshot up to INTERVAL old
        if period > 0 and now > j["next"] + max(period, INTERVAL):
            late.append(unit)
        took = j["finished"] - j["started"] if j["started"] and j["finished"] >= j["started"] else None
        if running:
            result, nxt = f"⟳ running {_span(now - j['started'])}", "after run"
        else:
            result = "✓ ok" if ok else f"✗ {j['result'] or 'unknown'}"
            nxt = ("in " + _span(j["next"] - now) if j["next"] > now else "overdue") if j["next"] else "—"
        rows.append([unit, f"{_span(now - j['last'])} ago" if j["last"] else "never", result, nxt,
                     "—" if took is None else _span(took)])
    if failed:
        status, reason = "down", f"{failed[0]} failed" + (f" (+{len(failed) - 1} more)" if len(failed) > 1 else "")
    elif late or inactive:
        n = len(late) + len(inactive)
        first = f"{late[0]} overdue" if late else f"{inactive[0]} timer inactive"
        status, reason = "degraded", first + (f" (+{n - 1} more)" if n > 1 else "")
    else:
        status, reason = "up", ""
    return card("jobs", status=status, reason=reason, interval=INTERVAL, updated=updated,
                table={"columns": ["Job", "Last run", "Result", "Next", "Took"], "rows": rows}, **CARDS["jobs"])


def tunnel_card(data, updated, now=None):
    now = time.time() if now is None else now
    state, checked = data.get("state"), data.get("checked") or 0
    if state is None or now - checked > TUNNEL_MAX_AGE_S:
        return card("tunnel_isolation", status="unknown", reason="no check in 45 min", interval=INTERVAL,
                    updated=updated, **CARDS["tunnel_isolation"])
    if state == "ok":
        stats = [{"label": "State", "value": "isolated", "tone": "good"},
                 {"label": "Checked", "value": f"{_span(now - checked)} ago"}]
        return card("tunnel_isolation", status="up", reason="", stats=stats,
                    interval=INTERVAL, updated=updated, **CARDS["tunnel_isolation"])
    elif state == "leak":
        stats = [{"label": "State", "value": "LEAK", "tone": "bad"},
                 {"label": "Checked", "value": f"{_span(now - checked)} ago"}]
        return card("tunnel_isolation", status="down", reason="tunnel network can reach the LAN", stats=stats,
                    interval=INTERVAL, updated=updated, **CARDS["tunnel_isolation"])
    else:
        return card("tunnel_isolation", status="unknown", reason="unexpected state", interval=INTERVAL,
                    updated=updated, **CARDS["tunnel_isolation"])


def images_card(data, updated, now=None):
    now = time.time() if now is None else now
    ages = []
    for c in data["containers"]:
        try:
            t = datetime.fromisoformat(c["created"][:19]).replace(tzinfo=timezone.utc).timestamp()
        except (KeyError, ValueError):
            continue
        ages.append((int((now - t) // 86400), c["name"]))
    young = sum(1 for d, _ in ages if d < 30)
    mid = sum(1 for d, _ in ages if 30 <= d <= 90)
    old = sum(1 for d, _ in ages if d > 90)
    very_old = sum(1 for d, _ in ages if d > IMAGE_OLD_D)
    stats = [{"label": "<30d", "value": young, "tone": "good"}, {"label": "30–90d", "value": mid},
             {"label": ">90d", "value": old, "tone": "warn" if old else "neutral"},
             {"label": f">{IMAGE_OLD_D}d", "value": very_old, "tone": "warn" if very_old else "neutral"}]
    rows = [[name, f"{d}d"] for d, name in sorted(ages, reverse=True)[:3]]
    return card("images", status="up", stats=stats, interval=INTERVAL, updated=updated,
                table={"columns": ["Oldest", "Age"], "rows": rows}, **CARDS["images"])


BUILDERS = {"falco": ("falco", falco_card), "dnssec": ("dnssec", dnssec_card),
            "falco_feed": ("falco", falco_feed_card), "backup_history": ("backup_history", backup_history_card),
            "jobs": ("jobs", jobs_card), "tunnel_isolation": ("tunnel_isolation", tunnel_card),
            "images": ("images", images_card)}


async def fetch(client, env):
    out = []
    for cid, (name, build) in BUILDERS.items():
        data, updated = load(name)
        if data is None:
            out.append(card(cid, status="degraded", reason="export missing", interval=INTERVAL, **CARDS[cid]))
        elif "error" in data:
            out.append(card(cid, status="degraded", reason=f"export error: {data['error']}", interval=INTERVAL,
                            updated=updated, **CARDS[cid]))
        else:
            try:
                out.append(build(data, updated))
            except (KeyError, TypeError, ValueError):  # malformed export: degrade this card only
                out.append(card(cid, status="degraded", reason="export malformed", interval=INTERVAL,
                                updated=updated, **CARDS[cid]))
    return out
