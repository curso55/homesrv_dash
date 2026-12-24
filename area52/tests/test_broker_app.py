import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from broker import tab
from broker.app import create_app
from tests.broker_fixtures import line, write_session, write_subagent

NOW = 1790532600.0


def seeded(tmp_path):
    s = write_session(tmp_path, "sess-1111", [
        line(type="ai-title", aiTitle="Area work"), line(type="last-prompt", lastPrompt="use apikey=hunter2abc now"),
        line(type="assistant", timestamp="2026-09-27T18:09:00Z", message={"content": [
            {"type": "tool_use", "id": "g1", "name": "mcp__gemini-advisor__gemini_review", "input": {"prompt": "Review compose"}}]}),
        line(type="user", timestamp="2026-09-27T18:09:30Z", message={"content": '<agent-message from="a1">\nThe report follows:\n  token=zzz999 done\n</agent-message>'}),
    ])
    os.utime(s, (NOW - 30, NOW - 30))
    write_subagent(tmp_path, "sess-1111", "a1", {"agentType": "general-purpose", "description": "Build thing", "model": "sonnet"},
                   [line(timestamp="2026-09-27T18:00:00Z")])
    return tmp_path


def by_id(data):
    return {c["id"]: c for s in data["sections"] for c in s["cards"]}


def test_build_tab_sections(tmp_path):
    data = tab.build_tab(NOW, seeded(tmp_path))
    assert data["tab"] == "ai"
    assert [s["label"] for s in data["sections"]] == ["CLAUDE SESSIONS", "SUBAGENTS", "AGENT MESSAGES", "AGENT CREW"]
    cards = by_id(data)
    assert cards["ai_sessions"]["table"]["rows"][0][0] == "Area work"
    assert cards["ai_sessions"]["table"]["rows"][0][1] == "active"
    assert cards["ai_subagents"]["table"]["rows"][0][0] == "Build thing"


def test_tab_text_is_redacted(tmp_path):
    data = tab.build_tab(NOW, seeded(tmp_path))
    blob = str(data)
    assert "hunter2abc" not in blob and "zzz999" not in blob


def test_build_tab_survives_vanishing_transcript(tmp_path, monkeypatch):
    seeded(tmp_path)
    ghost = write_session(tmp_path, "sess-vanish", [line(type="ai-title", aiTitle="Ghost")])
    os.utime(ghost, (NOW - 10, NOW - 10))
    orig_stat = Path.stat

    def flaky_stat(self, *a, **k):
        if self.name == "sess-vanish.jsonl":
            raise OSError("vanished")
        return orig_stat(self, *a, **k)
    monkeypatch.setattr(Path, "stat", flaky_stat)
    data = tab.build_tab(NOW, tmp_path)
    assert by_id(data)["ai_sessions"]["status"] == "up"




def test_empty_project_dir(tmp_path):
    cards = by_id(tab.build_tab(NOW, tmp_path / "missing"))
    assert cards["ai_sessions"]["table"]["rows"] == []


def test_health_and_tab_cache():
    calls = []

    def build(now):
        calls.append(now)
        return {"tab": "ai", "sections": []}
    t = [100.0]
    c = TestClient(create_app(build=build, clock=lambda: t[0]))
    assert c.get("/api/ai/health").json() == {"ok": True}
    c.get("/api/ai/tab"); c.get("/api/ai/tab")
    t[0] += 6
    c.get("/api/ai/tab")
    assert calls == [100.0, 106.0]


def test_subagents_card_crash_degrades_only_that_card(tmp_path, monkeypatch):
    seeded(tmp_path)

    def boom(*a, **k):
        raise ValueError("boom")
    monkeypatch.setattr(tab, "_subagents_card", boom)
    data = tab.build_tab(NOW, tmp_path)
    assert [s["label"] for s in data["sections"]] == ["CLAUDE SESSIONS", "SUBAGENTS", "AGENT MESSAGES", "AGENT CREW"]
    cards = by_id(data)
    assert cards["ai_subagents"]["status"] == "degraded"
    assert cards["ai_sessions"]["status"] == "up"
    assert cards["ai_messages"]["status"] == "up"


def test_csrf_guard():
    c = TestClient(create_app(build=lambda now: {"tab": "ai", "sections": []}))
    assert c.post("/api/ai/tab").status_code == 403
    assert c.post("/api/ai/tab", headers={"X-AREA52": "1", "Origin": "https://evil.lan"}).status_code == 403
    assert c.post("/api/ai/tab", headers={"X-AREA52": "1", "Origin": "https://dash.area52.lan"}).status_code == 405
