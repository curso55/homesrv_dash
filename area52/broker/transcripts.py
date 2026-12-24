"""Read-only Claude Code transcript parsing for the AI tab (spec §5).
Returns metadata + short text only; never tool inputs/outputs."""
import json
import re
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path.home() / ".claude" / "projects" / str(Path.home()).replace("/", "-")
ACTIVE_S = 300          # session transcript touched within 5 min -> active
RUNNING_S = 120         # subagent transcript touched within 2 min -> running (unless completed)
_MSG = re.compile(r'<agent-message from="([^"]+)">(.*?)(?:</agent-message>|$)', re.S)
_DONE = re.compile(r"<task-id>([^<]+)</task-id>.*?<status>completed</status>", re.S)
_cache = {}


def tail_records(path, max_bytes=262144):
    st = path.stat()
    key = (str(path), max_bytes)
    stamp = (st.st_mtime_ns, st.st_size)
    cached = _cache.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    with open(path, "rb") as f:
        start = max(0, st.st_size - max_bytes)
        f.seek(start)
        chunks = f.read().split(b"\n")
    if start:
        chunks = chunks[1:]  # first line is likely cut mid-record
    recs = []
    for c in chunks:
        if c.strip():
            try:
                parsed = json.loads(c)
                if isinstance(parsed, dict):
                    recs.append(parsed)
            except ValueError:
                continue
    if len(_cache) > 512:
        _cache.clear()
    _cache[key] = (stamp, recs)
    return recs


def text_of(rec):
    message = rec.get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def _epoch(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _ts(v):
    return v if isinstance(v, str) and _epoch(v) is not None else None


def session_info(path, now):
    recs = tail_records(path)
    title = next((r["aiTitle"] for r in reversed(recs) if r.get("type") == "ai-title" and r.get("aiTitle")), None)
    prompt = next((r["lastPrompt"] for r in reversed(recs) if r.get("type") == "last-prompt" and r.get("lastPrompt")), "")
    last_ts = next((_ts(r["timestamp"]) for r in reversed(recs) if r.get("timestamp")), None)
    return {"id": path.stem, "title": title or path.stem[:8], "last_prompt": prompt, "last_ts": last_ts,
            "active": now - path.stat().st_mtime < ACTIVE_S, "records": recs}


def completed_ids(recs):
    return {m.group(1) for r in recs if r.get("type") == "user" for m in _DONE.finditer(text_of(r))}


def subagents(session_dir, now, done):
    out = []
    for meta in sorted((session_dir / "subagents").glob("agent-*.meta.json")):
        aid = meta.name[len("agent-"):-len(".meta.json")]
        try:
            m = json.loads(meta.read_text())
            if not isinstance(m, dict):
                continue
        except (OSError, ValueError):
            continue
        j = meta.with_name(f"agent-{aid}.jsonl")
        started = last = None
        mtime = meta.stat().st_mtime
        if j.exists():
            with open(j, "rb") as f:
                try:
                    first = json.loads(f.readline())
                except ValueError:
                    first = None
                if isinstance(first, dict):
                    started = _ts(first.get("timestamp"))
            last = next((_ts(r["timestamp"]) for r in reversed(tail_records(j, 65536)) if r.get("timestamp")), None)
            mtime = j.stat().st_mtime
        out.append({"id": aid, "description": m.get("description") or aid, "type": m.get("agentType", "?"),
                    "model": m.get("model", "?"), "started": started, "last_ts": last,
                    "running": aid not in done and now - mtime < RUNNING_S})
    return out


def agent_messages(recs):
    out = []
    for r in recs:
        if r.get("type") != "user":
            continue
        for m in _MSG.finditer(text_of(r)):
            body = m.group(2)
            if "The report follows:" in body:
                body = body.split("The report follows:", 1)[1]
            first = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
            out.append({"from": m.group(1), "text": first, "ts": _ts(r.get("timestamp"))})
    return out
