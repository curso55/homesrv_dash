import json

from backend.adapters import jeeves
from backend.app import summarize
from hostexport import export
from tests.helpers import run

NOW = 1_798_400_000


def bot(**more):
    return {"ts": NOW - 5, "started": NOW - 100, "connected": True, "doing": [], "waiting": [], **more}


def checks(**more):
    return {"ts": NOW - 60, "stood_down": False, "open": [], "closed": [], "repairs": {"ok": 1, "failed": 0},
            "calls": {"used": 6, "cap": 60, "keep": 24}, **more}


def build(b, c, host=None):
    return jeeves.build(b, c, host, NOW)


def test_status_is_about_jeeves_himself():
    for b, c, status in ((bot(), checks(), "up"), (None, None, "unknown"), (None, checks(), "unknown"),
                         (bot(ts=NOW - 91), checks(), "down"), (bot(connected=False), checks(), "down"),
                         (bot(), None, "degraded"), (bot(), checks(ts=NOW - 601), "degraded"),
                         (bot(), checks(stood_down=True), "degraded"), (bot(), checks(stood_down=None), "degraded"), (bot(ts=NOW + 500), checks(), "down"),
                         (bot(), checks(open="x"), "degraded"),
                         (bot(), checks(open=[{"kind": "problem", "what": "x"}]), "up")):
        assert build(b, c)["status"] == status, (b, c)


def test_offline_shows_no_old_activity():
    doing = {"doing": [{"kind": "alert", "about": "x", "since": NOW}], "waiting": [{"what": "Restart caddy", "at": NOW, "until": NOW + 9}]}
    on, off = build(bot(**doing), checks()), build(bot(ts=NOW - 500, **doing), checks())
    assert len(on["jeeves"]["doing"]) == len(on["jeeves"]["waiting"]) == on["badge"] == 1
    assert off["jeeves"]["doing"] == off["jeeves"]["waiting"] == [] and off["badge"] == 0


def test_overview_counts_him_and_names_him():
    down = {**build(bot(ts=NOW - 500), checks()), "updated": "2026-12-27T20:00:00Z"}
    s = summarize({"jeeves": down}, now=1_798_401_600)
    assert s["counts"]["down"] == 1
    assert [(a["id"], a["tab"], a["reason"]) for a in s["attention"]] == [("jeeves", "jeeves", "no sign of life")]


def test_expired_request_is_gone():
    assert build(bot(waiting=[{"what": "Restart caddy", "until": NOW - 1}]), checks())["jeeves"]["waiting"] == []


def test_badge_counts_problems_not_watch_jobs():
    c = build(bot(), checks(open=[{"kind": k, "what": k} for k in ("problem", "repairing", "watching", "reminder")]))
    assert c["badge"] == 2
    assert summarize({"jeeves": {**c, "updated": "2026-12-27T20:00:00Z"}}, now=1_798_401_600)["per_tab"]["jeeves"] == 2


def test_damaged_files_never_raise():
    for junk in (5, "x", [1, None, {}], {"a": 1}, [{"kind": "problem", "what": 5, "note": [], "at": "x"}], [{"kind": []}], [{"kind": {}}]):
        c = build(bot(doing=junk, waiting=junk, started=junk), checks(open=junk, closed=junk, repairs=junk, calls=junk, stood_down=junk))
        json.dumps(c)


def test_texts_are_cleaned():
    c = build(bot(), checks(open=[{"kind": "problem", "what": "at 192.0.2.9 token=abcdefgh " + "x" * 400}]))
    what = c["jeeves"]["checks"]["open"][0]["what"]
    assert "192.0.2.9" not in what and "abcdefgh" not in what and len(what) <= 120


def test_fetch_reads_files(tmp_path, monkeypatch):
    monkeypatch.setattr(jeeves, "FILES", tmp_path)
    monkeypatch.setattr(jeeves.hostexports, "EXPORTS", tmp_path)
    assert run(jeeves.fetch(None, {}))[0]["status"] == "unknown"
    (tmp_path / "bot.json").write_text("{broken")
    (tmp_path / "checks.json").write_text("[]")
    assert run(jeeves.fetch(None, {}))[0]["status"] == "unknown"
    monkeypatch.setattr(jeeves.time, "time", lambda: NOW)
    (tmp_path / "bot.json").write_text(json.dumps(bot()))
    (tmp_path / "checks.json").write_text(json.dumps(checks()))
    c = run(jeeves.fetch(None, {}))[0]
    assert c["status"] == "up" and c["jeeves"]["host"] is None


def test_host_export(tmp_path, monkeypatch):
    out = {"for-each-ref": "v2.5\t\ta plain tag\nv2.4\t1798418228\tseeing trouble coming\nv2.3\t1798171758\twatch jobs, investigations\n", "rev-list": "2\n", "log": "1798418945\n"}

    def fake(*cmd):
        if cmd[0] == "git":
            return out[cmd[3]]
        return "active\n" if "--value" in cmd else "Result=success\nExecMainStartTimestamp=@1798419196\nExecMainExitTimestamp=@1798419200\n"
    monkeypatch.setattr(export, "run", fake)
    monkeypatch.setattr(export, "OUT", tmp_path)
    monkeypatch.setattr(jeeves.hostexports, "EXPORTS", tmp_path)
    export.write("jeeves", export.jeeves())
    host = jeeves._host()
    assert [(v["number"], v["date"]) for v in host["versions"]] == [("2.4", 1798418228), ("2.3", 1798171758)]
    assert host["changes"] == 2 and host["routines"]["state-backup"] == {"last": 1798419196, "ok": True, "on": True}
    export.write("jeeves", {"error": "CalledProcessError"})
    assert jeeves._host() is None


def test_no_version_tags_yet(monkeypatch):
    monkeypatch.setattr(export, "run", lambda *c: {"for-each-ref": "", "rev-list": "9", "log": "5"}[c[3]] if c[0] == "git" else "")
    assert export.jeeves()["versions"] == []
