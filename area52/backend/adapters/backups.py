"""Backups card: Drive + disk usage from backup-stats, unit results from the host export."""
import json
import time
from pathlib import Path

from ..cards import card, stale
from ..fmt import duration, pct
from ._http import get_json

INTERVAL = 300
BASE = "http://backup-stats"
EXPORT_FILE = Path("/host/exports/backups.json")
MAX_AGE = 26 * 3600
EXPORT_STALE_S = 15 * 60
CARDS = {"backups": {"title": "Backups", "icon": "google-drive.png"}}


async def fetch(client, env):
    s = await get_json(client, f"{BASE}/stats.json")
    stats, status, reason = [], "up", ""
    try:
        raw = json.loads(EXPORT_FILE.read_text())
        units = raw["units"]
    except (OSError, ValueError, KeyError):
        raw, units = None, None
        status, reason = "degraded", "backup status export missing"
    if units:
        failed = [f"{u}: {r['result']}" for u, r in units.items() if r["result"] != "success"]
        oldest = min(r["finished"] for r in units.values())  # staleness = the least-recently-completed unit
        age = time.time() - oldest
        stats.append({"label": "Last run", "value": f"{duration(age)} ago"})
        if failed:
            status, reason = "degraded", failed[0]
        elif age > MAX_AGE:
            status, reason = "degraded", "last backup over 26h ago"
        elif stale(raw.get("generated"), EXPORT_STALE_S):
            status, reason = "degraded", "backup status export stale"
    stats.append({"label": "Drive", "value": pct(s["gdrive_percent"])})
    stats.append({"label": "Disk", "value": pct(s["local_disk_percent"]),
                  "tone": "warn" if s["local_disk_percent"] >= 85 else "neutral"})
    return [card("backups", status=status, reason=reason, stats=stats, interval=INTERVAL,
                 metrics={"disk_pct": s["local_disk_percent"]}, **CARDS["backups"])]
