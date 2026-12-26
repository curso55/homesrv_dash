"""SQLite history (spec v1 §7, v2 §5.1/§6.7): 5-minute metric samples, status-change events and first-seen
LAN clients. sample_loop is the only writer; API reads use read-only connections. Losing the file only
loses graphs, the event log and new-client memory."""
import asyncio
import logging
import sqlite3
import time
from pathlib import Path

log = logging.getLogger("area52.history")
DB = Path("/data/history.db")
RETENTION_S = 30 * 86400
SAMPLE_S = 300
TICK_S = 30
EVENTS_CAP = 500  # poller-side queue cap between drains
RECORDED = ("up", "degraded")  # degraded cards still carry real numbers (e.g. Falco's critical count)
SPARK_KEYS = ("cpu_pct", "ram_pct", "gpu_pct", "cpu_temp", "gpu_temp", "load1", "swap_pct", "disk_pct",
              "wan_rx_bps", "wan_tx_bps", "dns_queries", "blocked_pct", "clients", "ids_events", "falco_critical")


def connect(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS samples (ts INTEGER NOT NULL, key TEXT NOT NULL, value REAL NOT NULL)")
    con.execute("CREATE INDEX IF NOT EXISTS samples_key_ts ON samples (key, ts)")
    con.execute("CREATE TABLE IF NOT EXISTS events (ts INTEGER NOT NULL, card_id TEXT NOT NULL, title TEXT NOT NULL,"
                " from_status TEXT NOT NULL, to_status TEXT NOT NULL, reason TEXT NOT NULL, kind TEXT NOT NULL)")
    con.execute("CREATE INDEX IF NOT EXISTS events_ts ON events (ts)")
    con.execute("CREATE TABLE IF NOT EXISTS clients_seen (mac TEXT PRIMARY KEY, first_seen INTEGER NOT NULL)")
    return con


def connect_ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def record(con, cards, now=None):
    now = int(now if now is not None else time.time())
    rows = [(now, k, float(v)) for c in cards.values() if c.get("status") in RECORDED
            for k, v in c.get("metrics", {}).items() if isinstance(v, (int, float))]
    con.executemany("INSERT INTO samples VALUES (?, ?, ?)", rows)
    con.execute("DELETE FROM samples WHERE ts < ?", (now - RETENTION_S,))
    con.commit()
    return len(rows)


def record_events(con, events, now=None):
    now = int(now if now is not None else time.time())
    con.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(e["ts"], e["card_id"], e["title"], e["from"], e["to"], e["reason"], e["kind"]) for e in events])
    con.execute("DELETE FROM events WHERE ts < ?", (now - RETENTION_S,))
    con.commit()


def read_events(path, limit=100, kind=None, now=None):
    now = int(now if now is not None else time.time())
    try:
        con = connect_ro(path)
    except sqlite3.Error:
        return []
    try:
        sql, args = "SELECT ts, title, from_status, to_status, reason, kind FROM events WHERE ts >= ?", [now - RETENTION_S]
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        rows = con.execute(sql + " ORDER BY ts DESC, rowid DESC LIMIT ?", (*args, limit)).fetchall()
    except sqlite3.Error:  # fresh DB: no events table yet
        return []
    finally:
        con.close()
    return [{"ts": r[0], "title": r[1], "from": r[2], "to": r[3], "reason": r[4], "kind": r[5]} for r in rows]


def read_card_events(path, days=7, now=None):
    """Status changes per card, oldest first. Client events are left out (they carry device names)."""
    now = int(now if now is not None else time.time())
    try:
        con = connect_ro(path)
    except sqlite3.Error:
        return {}
    try:
        rows = con.execute("SELECT card_id, ts, from_status, to_status, reason FROM events"
                           " WHERE ts >= ? AND ts <= ? AND kind != 'client' ORDER BY ts, rowid",
                           (now - days * 86400, now)).fetchall()
    except sqlite3.Error:  # fresh DB: no events table yet
        return {}
    finally:
        con.close()
    out = {}
    for cid, ts, frm, to, reason in rows:
        out.setdefault(cid, []).append({"ts": ts, "from": frm, "to": to, "reason": reason})
    return out


def note_clients(con, macs, now=None):
    now = int(now if now is not None else time.time())
    seeded = con.execute("SELECT 1 FROM clients_seen LIMIT 1").fetchone() is not None
    new = []
    for mac, name in macs.items():
        if con.execute("INSERT OR IGNORE INTO clients_seen VALUES (?, ?)", (mac, now)).rowcount and seeded:
            new.append(name or "unnamed")
    con.commit()
    return new


def new_clients_since(path, window_s, now=None):
    now = int(now if now is not None else time.time())
    try:
        con = connect_ro(path)
    except sqlite3.Error:
        return None
    try:
        seeded_at = con.execute("SELECT MIN(first_seen) FROM clients_seen").fetchone()[0]
        if seeded_at is None:
            return 0
        return con.execute("SELECT COUNT(*) FROM clients_seen WHERE first_seen >= ? AND first_seen > ?",
                           (now - window_s, seeded_at)).fetchone()[0]
    except sqlite3.Error:
        return None
    finally:
        con.close()


def client_event(name, now=None):
    return {"ts": int(now if now is not None else time.time()), "card_id": "unifi_clients",
            "title": f"New client: {name}", "from": "", "to": "new", "reason": "", "kind": "client"}


def query(con, key, since_s, bucket_s, now=None):
    now = int(now if now is not None else time.time())
    rows = con.execute(
        "SELECT (ts / ?) * ? AS b, AVG(value) FROM samples WHERE key = ? AND ts >= ? GROUP BY b ORDER BY b",
        (bucket_s, bucket_s, key, now - since_s)).fetchall()
    return [r[0] for r in rows], [r[1] for r in rows]


async def sample_loop(poller, path, every=SAMPLE_S, tick=TICK_S):
    tick = min(tick, every)
    con = None
    last_sample = time.monotonic()
    try:
        while True:
            await asyncio.sleep(tick)
            # ponytail: events drained before a failed write are dropped; add a retry buffer if DB errors ever recur.
            events = poller.drain_events() if hasattr(poller, "drain_events") else []
            try:
                if con is None:  # lazy: a failed connect retries next tick instead of killing the sampler
                    con = connect(path)
                snap = poller.snapshot()
                macs = {m: n for c in snap.values() for m, n in (c.get("client_macs") or {}).items()}
                if macs:
                    events += [client_event(n) for n in note_clients(con, macs)]
                if events:
                    record_events(con, events)
                if time.monotonic() - last_sample >= every:
                    last_sample = time.monotonic()
                    record(con, snap)
            except sqlite3.Error as exc:
                log.warning("history write failed: %s", type(exc).__name__)
                if con is not None:
                    con.close()
                con = None
    finally:
        if con is not None:
            con.close()
