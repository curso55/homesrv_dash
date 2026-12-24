import json

from broker import guard

NOW = 1790532600.0  # 2026-09-27T18:10:00Z


def write_log(path, recs, extra=""):
    path.write_text("".join(json.dumps(r) + "\n" for r in recs) + extra)
    return path


def stat(card, label):
    return next(s["value"] for s in card["stats"] if s["label"] == label)


def test_missing_file(tmp_path):
    c = guard.build_card(NOW, log=tmp_path / "none.jsonl")
    assert (c["id"], c["status"], stat(c, "Denials 24h"), stat(c, "Last")) == ("ai_guard", "up", 0, "—")
    assert c["feed"] == []


def test_counts_24h_and_orders_newest_first(tmp_path):
    log = write_log(tmp_path / "g.jsonl", [
        {"ts": "2026-09-26T12:10:00+00:00", "mode": "edit", "tool": "Write", "what": "w", "reason": "old"},
        {"ts": "2026-09-27T16:10:00+00:00", "mode": "edit", "tool": "Bash", "what": "w", "reason": "new"},
    ])
    c = guard.build_card(NOW, log=log)
    assert stat(c, "Denials 24h") == 1
    assert c["stats"][0]["tone"] == "warn"
    assert stat(c, "Last") == "2026-09-27T16:10:00+00:00"
    assert [("new" in f["text"], "old" in f["text"]) for f in c["feed"]] == [(True, False), (False, True)]


def test_skips_malformed_and_bad_ts(tmp_path):
    log = write_log(tmp_path / "g.jsonl", [
        {"ts": "not-a-time", "tool": "x"},
        {"tool": "no ts"},
        [1, 2],
        {"ts": "2026-09-27T17:00:00-0400", "mode": "m", "tool": "ok", "what": "w", "reason": "r"},
    ], extra='{"torn": \n')
    assert [d["tool"] for d in guard.read_denials(log, NOW)] == ["ok"]


def test_redacts_and_caps_text(tmp_path):
    log = write_log(tmp_path / "g.jsonl", [
        {"ts": "2026-09-27T17:00:00+00:00", "mode": "m", "tool": "Bash", "what": "curl token=abc123 " + "x" * 300, "reason": "r"},
    ])
    c = guard.build_card(NOW, log=log)
    assert "abc123" not in json.dumps(c) and len(c["feed"][0]["text"]) <= 120


def test_feed_never_shows_raw_command(tmp_path):
    log = write_log(tmp_path / "g.jsonl", [
        {"ts": "2026-09-27T17:00:00+00:00", "mode": "logs", "tool": "Bash", "what": "sshpass -p hunter2 ssh x", "reason": "command not allowed: sshpass"}])
    text = guard.build_card(NOW, log=log)["feed"][0]["text"]
    assert "hunter2" not in text and text.startswith("logs Bash: command not allowed")
