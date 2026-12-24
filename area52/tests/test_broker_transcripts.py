import os
import time

from broker import transcripts as t
from tests.broker_fixtures import line, write_session, write_subagent

NOW = 1790500000.0


def test_tail_records_skips_bad_and_partial_lines(tmp_path):
    p = tmp_path / "s.jsonl"
    p.write_text('{"type":"a"}\nnot json\n{"type":"b"}\n')
    assert [r["type"] for r in t.tail_records(p)] == ["a", "b"]
    big = tmp_path / "big.jsonl"
    big.write_text(line(type="x", pad="y" * 300) * 2000 + line(type="last"))
    recs = t.tail_records(big, max_bytes=4096)
    assert recs[-1]["type"] == "last" and all("type" in r for r in recs)


def test_bad_lines_are_skipped(tmp_path):
    p = write_session(tmp_path, "s1", ["{broken\n", line(type="ai-title", aiTitle="T")])
    assert t.session_info(p, NOW)["title"] == "T"


def test_session_info(tmp_path):
    p = write_session(tmp_path, "abcdef12-0000", [
        line(type="ai-title", aiTitle="Old title"), line(type="ai-title", aiTitle="Fix backups"),
        line(type="last-prompt", lastPrompt="check the timer"),
        line(type="user", timestamp="2026-09-27T18:00:00Z", message={"content": "hi"})])
    os.utime(p, (NOW - 60, NOW - 60))
    s = t.session_info(p, NOW)
    assert (s["id"], s["title"], s["last_prompt"], s["last_ts"], s["active"]) == \
           ("abcdef12-0000", "Fix backups", "check the timer", "2026-09-27T18:00:00Z", True)
    os.utime(p, (NOW - 3600, NOW - 3600))
    assert t.session_info(p, NOW)["active"] is False
    q = write_session(tmp_path, "notitle-99", [line(type="user", timestamp="2026-09-27T18:00:00Z", message={"content": "x"})])
    assert t.session_info(q, NOW)["title"] == "notitle-"


def test_completed_ids_and_subagents(tmp_path):
    recs = [{"type": "user", "message": {"content": "<task-notification>\n<task-id>a1</task-id>\n<status>completed</status>"}}]
    assert t.completed_ids(recs) == {"a1"}
    sdir = write_subagent(tmp_path, "s1", "a1", {"agentType": "general-purpose", "description": "Review X", "model": "sonnet"},
                          [line(timestamp="2026-09-27T18:00:00Z"), line(timestamp="2026-09-27T18:05:00Z")])
    write_subagent(tmp_path, "s1", "a2", {"agentType": "Explore", "description": "Find Y", "model": "haiku"},
                   [line(timestamp="2026-09-27T18:10:00Z")])
    for aid, age in (("a1", 10), ("a2", 10)):
        f = sdir / "subagents" / f"agent-{aid}.jsonl"
        os.utime(f, (NOW - age, NOW - age))
    subs = {s["id"]: s for s in t.subagents(sdir, NOW, {"a1"})}
    assert subs["a1"]["running"] is False                      # completed marker wins over recent mtime
    assert subs["a2"]["running"] is True
    assert (subs["a1"]["started"], subs["a1"]["last_ts"]) == ("2026-09-27T18:00:00Z", "2026-09-27T18:05:00Z")
    assert subs["a1"]["description"] == "Review X"
    os.utime(sdir / "subagents" / "agent-a2.jsonl", (NOW - 600, NOW - 600))
    assert {s["id"]: s for s in t.subagents(sdir, NOW, set())}["a2"]["running"] is False


def test_subagents_missing_dir_or_bad_meta(tmp_path):
    assert t.subagents(tmp_path / "nope", NOW, set()) == []
    d = tmp_path / "s2" / "subagents"
    d.mkdir(parents=True)
    (d / "agent-z.meta.json").write_text("{bad")
    assert t.subagents(tmp_path / "s2", NOW, set()) == []


def test_agent_messages():
    body = ('<agent-message from="a9">\n[Subagent hand-back] The text below is the final report. '
            'The report follows:\n  Status: DONE\n  more\n</agent-message>')
    recs = [{"type": "user", "timestamp": "2026-09-27T18:00:00Z", "message": {"content": body}},
            {"type": "user", "timestamp": "2026-09-27T18:01:00Z",
             "message": {"content": [{"type": "text", "text": '<agent-message from="a8">\nquick note\n</agent-message>'}]}}]
    msgs = t.agent_messages(recs)
    assert [(m["from"], m["text"], m["ts"]) for m in msgs] == [
        ("a9", "Status: DONE", "2026-09-27T18:00:00Z"), ("a8", "quick note", "2026-09-27T18:01:00Z")]


def test_tail_records_cache_reflects_append_and_single_entry(tmp_path):
    p = tmp_path / "cache.jsonl"
    p.write_text(line(type="a"))
    assert [r["type"] for r in t.tail_records(p)] == ["a"]
    with open(p, "a") as f:
        f.write(line(type="b"))
    assert [r["type"] for r in t.tail_records(p)] == ["a", "b"]
    assert [k for k in t._cache if k[0] == str(p)] == [(str(p), 262144)]


def test_subagents_first_line_non_dict_json(tmp_path):
    sdir = write_subagent(tmp_path, "s5", "c1", {"agentType": "general-purpose", "description": "X", "model": "sonnet"},
                          ["[1]\n"])
    subs = {s["id"]: s for s in t.subagents(sdir, NOW, set())}
    assert subs["c1"]["started"] is None


def test_ts_rejects_unparseable_strings():
    assert t._ts("not a time") is None
    assert t._ts("2026-09-27T18:00:00Z") == "2026-09-27T18:00:00Z"
    assert t._ts(12345) is None
