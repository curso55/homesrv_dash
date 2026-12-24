"""Trend graph cards from the SQLite history (WAN + CPU 24h, disk 30d)."""
import asyncio
import sqlite3
import time

from .. import history
from ..cards import card
from ..fmt import size

INTERVAL = 300
DB_PATH = history.DB
RANGES = {"24h": (86400, 300), "7d": (7 * 86400, 1800), "30d": (30 * 86400, 3600)}
CARDS = {
    "wan_graph": {"title": "WAN throughput", "icon": "unifi.png"},
    "cpu_graph": {"title": "homesrv CPU", "icon": "glances.png"},
    "disk_graph": {"title": "homesrv disk", "icon": "glances.png"},
    "media_disk": {"title": "Media disk", "icon": "jellyfin.png"},
}
# card id -> (window seconds, bucket seconds, unit, [(metric key, label, tone, scale)])
GRAPHS = {
    "wan_graph": (86400, 300, "Mb/s", [("wan_rx_bps", "Down", "info", 8 / 1e6), ("wan_tx_bps", "Up", "good", 8 / 1e6)]),
    "cpu_graph": (86400, 300, "%", [("cpu_pct", "CPU", "warn", 1)]),
    "disk_graph": (30 * 86400, 3600, "%", [("disk_pct", "Disk", "info", 1)]),
}


def graph_card(con, cid, now=None, window=None):
    since, bucket, unit, lines = GRAPHS[cid]
    if window is not None:
        since, bucket = window
    now = int(now if now is not None else time.time())
    per = {key: dict(zip(*history.query(con, key, since, bucket, now))) for key, *_ in lines}
    data_ts = set().union(*per.values())
    if not data_ts:
        return card(cid, status="unknown", reason="collecting history", interval=INTERVAL, **CARDS[cid])
    # fixed bucket grid, aligned like history.query's (ts // bucket) * bucket, so an outage is a gap not a slope.
    # starts at the first bucket with data, not the front of `since`, so a young DB isn't padded with leading Nones.
    start, end = min(data_ts), (now // bucket) * bucket
    xs = list(range(start, end + 1, bucket))
    out, stats = [], []
    for key, label, tone, scale in lines:
        values = [round(per[key][x] * scale, 2) if x in per[key] else None for x in xs]
        out.append({"label": label, "tone": tone, "values": values})
        last = next((v for v in reversed(values) if v is not None), None)
        stats.append({"label": label, "value": "—" if last is None else f"{last:g} {unit}", "tone": tone})
    served = next((name for name, (secs, _) in RANGES.items() if secs == since), None)
    return card(cid, status="up", stats=stats, interval=INTERVAL,
                series={"x": xs, "unit": unit, "lines": out}, ranges=list(RANGES), range=served, **CARDS[cid])


FULL_MIN_SPAN_S = 7 * 86400
MIN_DRAIN_BPS = 1.0  # shrinking <1 B/s (~86 KB/day) counts as flat


def full_in_days(xs, ys):
    if len(xs) < 2 or xs[-1] - xs[0] < FULL_MIN_SPAN_S:
        return None
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx  # free bytes per second
    if slope > -MIN_DRAIN_BPS:
        return None
    return ys[-1] / -slope / 86400


def media_disk_card(con, now=None):
    xs, ys = history.query(con, "disk_free_bytes", 30 * 86400, 3600, now)
    if not ys:
        return card("media_disk", status="unknown", reason="collecting history", interval=INTERVAL, **CARDS["media_disk"])
    days = full_in_days(xs, ys)
    full = "—" if days is None else (f"~{days:.0f} d" if days < 60 else f"~{days / 30:.0f} mo")
    return card("media_disk", status="up", interval=INTERVAL, **CARDS["media_disk"],
                stats=[{"label": "Free", "value": size(ys[-1])}, {"label": "Full in", "value": full}])


def build_all(path, now=None):
    try:
        con = history.connect_ro(path)  # read-only: this adapter must not create or write the DB
    except sqlite3.Error:
        return [card(cid, status="unknown", reason="collecting history", interval=INTERVAL, **CARDS[cid])
                for cid in (*GRAPHS, "media_disk")]
    try:
        return [*(graph_card(con, cid, now) for cid in GRAPHS), media_disk_card(con, now)]
    finally:
        con.close()


SPARK_BUCKET = 1800
SPARK_POINTS = 48


def spark(con, now=None):
    now = int(now if now is not None else time.time())
    end = (now // SPARK_BUCKET) * SPARK_BUCKET
    xs = [end - (SPARK_POINTS - 1 - i) * SPARK_BUCKET for i in range(SPARK_POINTS)]
    series = {}
    for key in history.SPARK_KEYS:
        got = dict(zip(*history.query(con, key, SPARK_POINTS * SPARK_BUCKET, SPARK_BUCKET, now)))
        series[key] = [round(got[x], 2) if x in got else None for x in xs]
    return {"x": xs, "series": series}


def read_spark(path, now=None):
    try:
        con = history.connect_ro(path)
    except sqlite3.Error:
        return {"x": [], "series": {}}
    try:
        return spark(con, now)
    except sqlite3.Error:
        return {"x": [], "series": {}}
    finally:
        con.close()


def read_graph(path, cid, rng, now=None):
    try:
        con = history.connect_ro(path)
    except sqlite3.Error:
        return card(cid, status="unknown", reason="history unavailable", interval=INTERVAL, **CARDS[cid])
    try:
        return graph_card(con, cid, now, RANGES[rng])
    except sqlite3.Error:
        return card(cid, status="unknown", reason="history unavailable", interval=INTERVAL, **CARDS[cid])
    finally:
        con.close()


async def fetch(client, env):
    return await asyncio.to_thread(build_all, DB_PATH)
