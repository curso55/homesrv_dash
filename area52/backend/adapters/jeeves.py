"""Jeeves's own tab: his two status files (written by him), plus versions and routines from the host exporter.
The card's status is about Jeeves himself; open problems and requests go in "badge", so they are not counted as his fault."""
import json
import time
from pathlib import Path

from ..cards import card, clean_reason, stale
from . import hostexports

INTERVAL = 15
FILES = Path("/host/jeeves")
CARDS = {"jeeves": {"title": "Jeeves", "icon": "", "link": ""}}
SILENT_S = 90  # the bot signs every 15 s
CHECKS_S = 600  # the checker runs about every 2 min
OPEN = {"problem", "repairing", "watching", "reminder"}
CLOSED = {"repaired", "repair-failed", "order", "order-failed", "looked", "told", "reminded"}
DOING = {"alert", "question", "order"}


def _read(name):
    try:
        data = json.loads((FILES / f"{name}.json").read_text())
        return data if isinstance(data, dict) and _num(data.get("ts")) else None
    except (OSError, ValueError):
        return None


def _num(v):
    return v if type(v) in (int, float) and 0 <= v < 1e11 else None


def _rows(v):
    return [r for r in v if isinstance(r, dict) and isinstance(r.get("kind", ""), str)][:40] if isinstance(v, list) else []


def _text(v):
    return clean_reason(v) if isinstance(v, str) else ""


def _tasks(v, kinds):
    return [{"kind": r["kind"], "what": _text(r.get("what")), "note": _text(r.get("note")), "at": _num(r.get("at"))}
            for r in _rows(v) if r.get("kind") in kinds]


def build(bot, checks, host, now):
    out = {"online": None, "seen": None, "started": None, "doing": [], "waiting": [], "checks": None, "host": host}
    if bot:
        fresh = abs(now - bot["ts"]) <= SILENT_S
        out |= {"online": fresh and bot.get("connected") is True, "seen": bot["ts"], "started": _num(bot.get("started"))}
        if out["online"]:  # an old file says nothing about now
            out["doing"] = [{"kind": r["kind"], "about": _text(r.get("about")), "since": _num(r.get("since"))}
                            for r in _rows(bot.get("doing")) if r.get("kind") in DOING]
            out["waiting"] = [{"what": _text(r.get("what")), "at": _num(r.get("at")), "until": r["until"]}
                              for r in _rows(bot.get("waiting")) if (_num(r.get("until")) or 0) > now]
    if checks and isinstance(checks.get("open"), list) and isinstance(checks.get("closed"), list):
        calls = checks.get("calls") if isinstance(checks.get("calls"), dict) else {}
        repairs = checks.get("repairs") if isinstance(checks.get("repairs"), dict) else {}
        stood = checks.get("stood_down")
        out["checks"] = {"ts": checks["ts"], "late": abs(now - checks["ts"]) > CHECKS_S, "stood_down": stood if isinstance(stood, bool) else None,
                         "open": _tasks(checks.get("open"), OPEN), "closed": _tasks(checks.get("closed"), CLOSED),
                         "repairs": {k: _num(repairs.get(k)) for k in ("ok", "failed")},
                         "calls": {k: _num(calls.get(k)) for k in ("used", "cap", "keep")}}
    status, reason = "up", ""
    if out["online"] is None:
        status, reason = "unknown", "no status from him yet"
    elif not out["online"]:
        status, reason = "down", "not connected to Discord" if fresh else "no sign of life"
    elif not out["checks"] or out["checks"]["late"]:
        status, reason = "degraded", "his health check is not running"
    elif out["checks"]["stood_down"]:
        status, reason = "degraded", "stood down: he repairs nothing"
    elif out["checks"]["stood_down"] is None:
        status, reason = "degraded", "can't tell whether he may repair"
    problems = sum(t["kind"] in ("problem", "repairing") for t in (out["checks"] or {}).get("open", []))
    return card("jeeves", status=status, reason=reason, interval=INTERVAL, badge=problems + len(out["waiting"]), jeeves=out, **CARDS["jeeves"])


def _host():
    data, _ = hostexports.load("jeeves")
    if not data or "error" in data or stale(data["generated"], 3 * hostexports.INTERVAL):
        return None
    try:
        return {"versions": [{"number": str(v["number"])[:12], "date": _num(v["date"]), "what": _text(v["what"])} for v in data["versions"][:2]],
                "changes": _num(data["changes"]), "changed": _num(data["changed"]),
                "routines": {str(k)[:20]: {"last": _num(r["last"]), "ok": r["ok"] is True, "on": r["on"] is True} for k, r in data["routines"].items()}}
    except (KeyError, TypeError, AttributeError):
        return None


async def fetch(client, env):
    return [build(_read("bot"), _read("checks"), _host(), time.time())]
