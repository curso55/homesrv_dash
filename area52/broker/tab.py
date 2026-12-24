"""Builds the AI tab's cards (same shape as /api/tab/{name}) from transcripts (spec §5)."""
from backend.cards import card, clean_reason

from . import transcripts, guard
from .transcripts import PROJECT_DIR

DAY_S = 86400


def _short(text, n):
    return clean_reason(" ".join(str(text or "").split()))[:n]


def build_tab(now, project_dir=PROJECT_DIR):
    sessions, subs, msgs, errors = [], [], [], {}
    stamped = []
    if project_dir.is_dir():
        for p in project_dir.glob("*.jsonl"):
            try:
                stamped.append((p, p.stat().st_mtime))
            except OSError:
                continue
    stamped.sort(key=lambda ps: ps[1], reverse=True)
    for p, mtime in stamped:
        if now - mtime > DAY_S:
            break
        try:
            s = transcripts.session_info(p, now)
        except Exception as exc:  # one bad file never blanks the tab
            errors["sessions"] = type(exc).__name__
            continue
        done = set()
        try:
            done = transcripts.completed_ids(s["records"])
            msgs += transcripts.agent_messages(s["records"])
        except Exception as exc:
            errors["messages"] = type(exc).__name__
        try:
            s["subagents"] = transcripts.subagents(project_dir / s["id"], now, done)
            subs += [{**a, "session": s["title"]} for a in s["subagents"]]
        except Exception as exc:
            s["subagents"] = []
            errors["subagents"] = type(exc).__name__
        sessions.append(s)
    return {"tab": "ai", "sections": [
        {"label": "CLAUDE SESSIONS", "cards": [_safe(_sessions_card, "ai_sessions", "Claude sessions (24h)", sessions, errors)]},
        {"label": "SUBAGENTS", "cards": [_safe(_subagents_card, "ai_subagents", "Subagents", subs, errors)]},
        {"label": "AGENT MESSAGES", "cards": [_safe(_messages_card, "ai_messages", "Agent messages", msgs, subs, errors)]},
        {"label": "AGENT CREW", "cards": [_safe(guard.build_card, "ai_guard", "Agent guard", now)]},
    ]}


def _safe(fn, id, title, *args):
    try:
        return fn(*args)
    except Exception as exc:
        return card(id, title, "degraded", reason=f"build error: {type(exc).__name__}", icon="claude.png", interval=5)


def _status(errors, key):
    return ("degraded", f"parse error: {errors[key]}") if key in errors else ("up", "")


def _sessions_card(sessions, errors):
    rows = [[_short(s["title"], 60), "active" if s["active"] else "idle", s["last_ts"] or "—", _short(s["last_prompt"], 80),
             f'{sum(a["running"] for a in s["subagents"])}/{len(s["subagents"])}'] for s in sessions]
    active = sum(s["active"] for s in sessions)
    status, reason = _status(errors, "sessions")
    return card("ai_sessions", "Claude sessions (24h)", status, reason=reason, icon="claude.png", interval=5,
                stats=[{"label": "Active", "value": active, "tone": "good" if active else "neutral"},
                       {"label": "Idle", "value": len(sessions) - active}],
                table={"columns": ["Session", "State", "Last activity", "Last prompt", "Subagents"], "rows": rows})


def _subagents_card(subs, errors):
    subs = sorted(subs, key=lambda a: a["started"] or "", reverse=True)[:20]
    rows = [[_short(a["description"], 60), _short(a["type"], 20), _short(a["model"], 20), "running" if a["running"] else "done",
             a["started"] or "—", _short(a["session"], 40)] for a in subs]
    running = sum(a["running"] for a in subs)
    status, reason = _status(errors, "subagents")
    return card("ai_subagents", "Subagents", status, reason=reason, icon="claude.png", interval=5,
                stats=[{"label": "Running", "value": running, "tone": "info" if running else "neutral"}],
                table={"columns": ["Task", "Type", "Model", "State", "Started", "Session"], "rows": rows})


def _messages_card(msgs, subs, errors):
    names = {a["id"]: a["description"] for a in subs}
    msgs = sorted(msgs, key=lambda m: m["ts"] or "", reverse=True)[:20]
    feed = [{"time": m["ts"] or "", "text": _short(f'{names.get(m["from"], m["from"])}: {m["text"]}', 160)} for m in msgs]
    status, reason = _status(errors, "messages")
    return card("ai_messages", "Agent messages", status, reason=reason, icon="claude.png", interval=5, feed=feed)
