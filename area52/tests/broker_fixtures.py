"""Synthetic Claude Code transcripts shaped like the real schema (no real content)."""
import json


def line(**kw):
    return json.dumps(kw) + "\n"


def write_session(dirpath, sid, lines):
    p = dirpath / f"{sid}.jsonl"
    p.write_text("".join(lines))
    return p


def write_subagent(dirpath, sid, aid, meta, lines):
    d = dirpath / sid / "subagents"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"agent-{aid}.meta.json").write_text(json.dumps(meta))
    (d / f"agent-{aid}.jsonl").write_text("".join(lines))
    return d.parent
