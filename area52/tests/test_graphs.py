import pytest
from backend import history
from backend.adapters import graphs
from tests.helpers import by_id, run, stat


def seeded(tmp_path, now):
    path = tmp_path / "h.db"
    con = history.connect(path)
    for i in range(3):
        ts = now - 900 + i * 300
        con.execute("INSERT INTO samples VALUES (?,?,?)", (ts, "wan_rx_bps", 1_000_000))
        con.execute("INSERT INTO samples VALUES (?,?,?)", (ts, "wan_tx_bps", 500_000))
        con.execute("INSERT INTO samples VALUES (?,?,?)", (ts, "cpu_pct", 10 + i))
    con.commit()
    con.close()
    return path


def test_graph_cards(tmp_path):
    import time
    now = int(time.time())
    path = seeded(tmp_path, now)
    cards = by_id(graphs.build_all(path, now=now))
    w = cards["wan_graph"]
    assert w["status"] == "up"
    assert [l["label"] for l in w["series"]["lines"]] == ["Down", "Up"]
    assert w["series"]["unit"] == "Mb/s"
    # the current (still-open) bucket has no sample yet -> trailing gap; last real sample is one bucket back.
    assert w["series"]["lines"][0]["values"][-2:] == [8.0, None]  # 1e6 B/s * 8 / 1e6
    assert len(w["series"]["x"]) == len(w["series"]["lines"][0]["values"])
    assert cards["cpu_graph"]["series"]["lines"][0]["values"][-2:] == [12.0, None]


def test_graph_card_empty_history(tmp_path, monkeypatch):
    monkeypatch.setattr(graphs, "DB_PATH", tmp_path / "empty.db")
    d = by_id(run(graphs.fetch(None, {})))["disk_graph"]
    assert (d["status"], d["reason"]) == ("unknown", "collecting history")


def test_graph_card_shows_gap_as_none(tmp_path):
    path = tmp_path / "h.db"
    con = history.connect(path)
    t0 = 1_800_000_000  # bucket-aligned (multiple of 300)
    con.execute("INSERT INTO samples VALUES (?,?,?)", (t0, "cpu_pct", 10))
    con.execute("INSERT INTO samples VALUES (?,?,?)", (t0 + 900, "cpu_pct", 20))
    con.commit()
    con.close()
    con = history.connect(path)
    c = graphs.graph_card(con, "cpu_graph", now=t0 + 900)
    con.close()
    assert c["series"]["x"] == [t0, t0 + 300, t0 + 600, t0 + 900]
    assert c["series"]["lines"][0]["values"] == [10.0, None, None, 20.0]


def test_spark_48_buckets_with_gaps(tmp_path):
    now = 1_800_000_900  # mid-bucket, so now - 60 lands in the last 30-min bucket
    path = tmp_path / "h.db"
    con = history.connect(path)
    con.execute("INSERT INTO samples VALUES (?,?,?)", (now - 60, "cpu_pct", 5.0))
    con.commit()
    s = graphs.spark(con, now=now)
    assert len(s["x"]) == 48 and s["x"][-1] == 1_800_000_000
    assert s["series"]["cpu_pct"][-1] == 5.0 and s["series"]["cpu_pct"][0] is None
    assert set(s["series"]) == set(history.SPARK_KEYS)


def test_spark_missing_db_is_empty(tmp_path):
    assert graphs.read_spark(tmp_path / "nope.db") == {"x": [], "series": {}}


def test_graph_card_window_override_and_ranges(tmp_path):
    now = 1_800_000_000
    path = tmp_path / "h.db"
    con = history.connect(path)
    for d in range(10):
        con.execute("INSERT INTO samples VALUES (?,?,?)", (now - 60 - d * 86400, "cpu_pct", 10.0 + d))
    con.commit()
    c24 = graphs.graph_card(con, "cpu_graph", now=now)
    c30 = graphs.graph_card(con, "cpu_graph", now=now, window=graphs.RANGES["30d"])
    assert c24["ranges"] == ["24h", "7d", "30d"]
    assert sum(v is not None for v in c30["series"]["lines"][0]["values"]) == 10
    assert sum(v is not None for v in c24["series"]["lines"][0]["values"]) == 1


def test_graph_missing_db_is_unknown(tmp_path):
    c = graphs.read_graph(tmp_path / "nope.db", "cpu_graph", "7d")
    assert (c["status"], c["reason"]) == ("unknown", "history unavailable")


def test_graph_card_reports_served_range(tmp_path):
    now = 1_800_000_000
    con = history.connect(tmp_path / "h.db")
    con.execute("INSERT INTO samples VALUES (?,?,?)", (now - 60, "cpu_pct", 5.0))
    con.execute("INSERT INTO samples VALUES (?,?,?)", (now - 60, "disk_pct", 5.0))
    con.commit()
    assert graphs.graph_card(con, "cpu_graph", now=now)["range"] == "24h"
    assert graphs.graph_card(con, "disk_graph", now=now)["range"] == "30d"
    assert graphs.graph_card(con, "cpu_graph", now=now, window=graphs.RANGES["7d"])["range"] == "7d"


def test_full_in_days():
    day = 86400
    xs = [i * day for i in range(10)]
    assert graphs.full_in_days(xs, [1e12 - 1e9 * i for i in range(10)]) == pytest.approx(991.0)
    assert graphs.full_in_days(xs[:5], [1e12 - 1e9 * i for i in range(5)]) is None  # <7 days
    assert graphs.full_in_days(xs, [1e12] * 10) is None  # flat
    assert graphs.full_in_days(xs, [1e12 + 1e9 * i for i in range(10)]) is None  # growing free space


def test_media_disk_card(tmp_path):
    now = 1_800_000_000
    con = history.connect(tmp_path / "h.db")
    for d in range(10):
        con.execute("INSERT INTO samples VALUES (?,?,?)", (now - (9 - d) * 86400, "disk_free_bytes", 2.8e12 - d * 1e10))
    con.commit()
    c = graphs.media_disk_card(con, now=now)
    assert (c["status"], stat(c, "Free")) == ("up", "2.7 TB")
    assert stat(c, "Full in").startswith("~")


def test_full_in_days_ignores_float_noise():
    day = 86400
    xs = [i * day for i in range(10)]
    ys = [2.8e12 - 1e-2 * i for i in range(10)]
    assert graphs.full_in_days(xs, ys) is None


def test_build_all_missing_db_is_unknown_and_not_created(tmp_path):
    cards = graphs.build_all(tmp_path / "nope.db")
    assert len(cards) == 4 and all(c["status"] == "unknown" for c in cards)
    assert not (tmp_path / "nope.db").exists()
