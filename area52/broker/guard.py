"""AGENT CREW card: recent denials from the agent guard hook's log (~/.local/state/area52/agent-guard.jsonl)."""
from pathlib import Path

from backend.cards import card

from . import transcripts

GUARD_LOG = Path.home() / ".local/state/area52/agent-guard.jsonl"
DAY_S = 86400


def read_denials(path, now):
    path = Path(path)
    if not path.exists():
        return []
    out = []
    # ponytail: last 64 KB only (~400 denials); count undercounts past that, read more if the log ever grows
    for r in transcripts.tail_records(path, 65536):
        if not isinstance(r, dict):
            continue
        ts = r.get("ts")
        epoch = transcripts._epoch(ts)
        if epoch is None:
            continue
        out.append({"ts": ts, "epoch": epoch, **{k: str(r.get(k) or "") for k in ("mode", "tool", "what", "reason")}})
    out.sort(key=lambda d: d["epoch"], reverse=True)
    return out


def guard_card(denials, now):
    from .tab import _short  # tab imports this module; import here to avoid a cycle
    recent = sum(now - d["epoch"] < DAY_S for d in denials)
    stats = [{"label": "Denials 24h", "value": recent, "tone": "warn" if recent else "neutral"},
             {"label": "Last", "value": denials[0]["ts"] if denials else "—"}]
    # `what` (the raw command/path) stays off the page: clean_reason misses forms like "sshpass -p x".
    feed = [{"time": d["ts"], "text": _short(f'{d["mode"]} {d["tool"]}: {d["reason"]}', 120), "tone": "warn"}
            for d in denials[:5]]
    return card("ai_guard", "Agent guard", "up", stats, icon="claude.png", interval=5, feed=feed)


def build_card(now, log=None):
    return guard_card(read_denials(log or GUARD_LOG, now), now)
