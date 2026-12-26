import asyncio
import sqlite3

from backend import history


def cards(up=True):
    return {"udm": {"status": "up" if up else "down", "metrics": {"wan_rx_bps": 100.0, "wan_tx_bps": 50}},
            "homesrv": {"status": "up", "metrics": {"cpu_pct": 12.5}},
            "x": {"status": "up"}}


def test_record_up_and_degraded_cards_with_numeric_metrics(tmp_path):
    con = history.connect(tmp_path / "h.db")
    assert history.record(con, cards(), now=1000) == 3
    assert history.record(con, cards(up=False), now=1300) == 1  # udm down -> only cpu
    deg = {"falco": {"status": "degraded", "metrics": {"falco_critical": 22}}}
    assert history.record(con, deg, now=1400) == 1
    assert history.query(con, "wan_rx_bps", 3600, 300, now=1500) == ([900], [100.0])


def test_retention(tmp_path):
    con = history.connect(tmp_path / "h.db")
    history.record(con, cards(), now=1000)
    history.record(con, cards(), now=1000 + history.RETENTION_S + 10)
    assert con.execute("SELECT COUNT(*) FROM samples WHERE ts = 1000").fetchone()[0] == 0


def test_query_buckets_average(tmp_path):
    con = history.connect(tmp_path / "h.db")
    for ts, v in [(3600, 10), (3900, 20), (7200, 30)]:
        con.execute("INSERT INTO samples VALUES (?,?,?)", (ts, "disk_pct", v))
    xs, ys = history.query(con, "disk_pct", 10_000, 3600, now=8000)
    assert xs == [3600, 7200] and ys == [15.0, 30.0]


def test_sample_loop_retries_after_failed_connect(tmp_path, monkeypatch):
    path = tmp_path / "h.db"
    real_connect = history.connect
    calls = {"n": 0}

    def flaky_connect(p):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("boom")
        return real_connect(p)

    monkeypatch.setattr(history, "connect", flaky_connect)

    class FakePoller:
        def snapshot(self):
            return {"x": {"status": "up", "metrics": {"cpu_pct": 1.0}}}

    async def run():
        task = asyncio.create_task(history.sample_loop(FakePoller(), path, every=0.01))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    assert calls["n"] >= 2  # first connect failed, a later one succeeded
    con = real_connect(path)
    assert con.execute("SELECT COUNT(*) FROM samples").fetchone()[0] >= 1


def test_sample_loop_closes_connection_when_record_fails(tmp_path, monkeypatch):
    path = tmp_path / "h.db"

    class FakeConn:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    fake = FakeConn()
    monkeypatch.setattr(history, "connect", lambda p: fake)

    def raise_record(con, cards, now=None):
        raise sqlite3.OperationalError("boom")

    monkeypatch.setattr(history, "record", raise_record)

    class FakePoller:
        def snapshot(self):
            return {}

    async def run():
        task = asyncio.create_task(history.sample_loop(FakePoller(), path, every=0.01))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    assert fake.closed is True


def ev(ts, title="Falco", to="degraded", kind="security"):
    return {"ts": ts, "card_id": "falco", "title": title, "from": "up", "to": to, "reason": "22 critical", "kind": kind}


def test_events_roundtrip_newest_first_and_kind_filter(tmp_path):
    path = tmp_path / "h.db"
    con = history.connect(path)
    history.record_events(con, [ev(100), ev(200, "Router", "down", "change"), ev(300)], now=400)
    con.close()
    got = history.read_events(path, now=400)
    assert [e["ts"] for e in got] == [300, 200, 100]
    assert got[0] == {"ts": 300, "title": "Falco", "from": "up", "to": "degraded", "reason": "22 critical", "kind": "security"}
    assert [e["ts"] for e in history.read_events(path, limit=1, now=400)] == [300]
    assert [e["title"] for e in history.read_events(path, kind="change", now=400)] == ["Router"]


def test_events_retention(tmp_path):
    path = tmp_path / "h.db"
    con = history.connect(path)
    history.record_events(con, [ev(100)], now=100 + history.RETENTION_S + 1)
    assert con.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_read_events_missing_db_is_empty(tmp_path):
    assert history.read_events(tmp_path / "nope.db") == []


def test_note_clients_seeds_silently_then_reports_new(tmp_path):
    path = tmp_path / "h.db"
    con = history.connect(path)
    assert history.note_clients(con, {"aa": "Mac", "bb": ""}, now=1000) == []  # seed
    assert history.note_clients(con, {"aa": "Mac", "cc": ""}, now=2000) == ["unnamed"]
    assert history.note_clients(con, {"cc": ""}, now=3000) == []
    con.close()
    assert history.new_clients_since(path, 86400, now=3000) == 1  # seed batch never counts
    assert history.new_clients_since(tmp_path / "nope.db", 86400) is None


def test_client_event_shape():
    e = history.client_event("Nest", now=5)
    assert e == {"ts": 5, "card_id": "unifi_clients", "title": "New client: Nest", "from": "", "to": "new",
                 "reason": "", "kind": "client"}


def test_sample_loop_writes_drained_events_and_new_clients(tmp_path):
    path = tmp_path / "h.db"
    import time
    batches = [[ev(int(time.time()))], []]

    class FakePoller:
        def __init__(self):
            self.macs = {"aa": "Mac"}

        def drain_events(self):
            return batches.pop(0) if batches else []

        def snapshot(self):
            return {"unifi_clients": {"status": "up", "client_macs": self.macs}}

    fake = FakePoller()

    async def go():
        task = asyncio.create_task(history.sample_loop(fake, path, every=10, tick=0.01))
        await asyncio.sleep(0.03)
        fake.macs = {"aa": "Mac", "zz": "Printer"}
        await asyncio.sleep(0.03)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(go())
    titles = [e["title"] for e in history.read_events(path)]
    assert "Falco" in titles and "New client: Printer" in titles and "New client: Mac" not in titles


def test_read_events_hides_rows_past_retention(tmp_path):
    path = tmp_path / "h.db"
    con = history.connect(path)
    history.record_events(con, [ev(100), ev(200)], now=200)
    con.close()
    assert [e["ts"] for e in history.read_events(path, now=200)] == [200, 100]
    assert history.read_events(path, now=150 + history.RETENTION_S) == [{"ts": 200, "title": "Falco", "from": "up", "to": "degraded", "reason": "22 critical", "kind": "security"}]


def test_read_card_events_window_order_and_kind(tmp_path):
    path, now = tmp_path / "h.db", 10 * 86400

    def row(ts, frm, to, reason="", card_id="udm", kind="change"):
        return {"ts": ts, "card_id": card_id, "title": card_id, "from": frm, "to": to, "reason": reason, "kind": kind}

    con = history.connect(path)
    history.record_events(con, [row(now - 30, "down", "up"), row(now - 90, "up", "down", "timeout"),
                                row(now - 8 * 86400, "up", "down", card_id="old"),
                                row(now - 10, "", "new", card_id="unifi_clients", kind="client")], now=now)
    con.close()
    assert history.read_card_events(path, now=now) == {
        "udm": [{"ts": now - 90, "from": "up", "to": "down", "reason": "timeout"},
                {"ts": now - 30, "from": "down", "to": "up", "reason": ""}]}


def test_read_card_events_without_db(tmp_path):
    assert history.read_card_events("/nonexistent/x.db") == {}
    sqlite3.connect(tmp_path / "empty.db").close()  # fresh DB: no events table yet
    assert history.read_card_events(tmp_path / "empty.db") == {}


def test_card_events_later_than_now_are_ignored(tmp_path):
    con = history.connect(tmp_path / "h.db")
    change = {"card_id": "udm", "title": "Router", "from": "up", "to": "down", "reason": "", "kind": "change"}
    history.record_events(con, [{**change, "ts": 900}, {**change, "ts": 1001}], now=1000)
    con.close()
    assert [e["ts"] for e in history.read_card_events(tmp_path / "h.db", now=1000)["udm"]] == [900]
