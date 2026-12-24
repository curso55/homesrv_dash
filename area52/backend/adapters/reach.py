"""Simple reachability cards. A failed check IS the data, so each check returns a card instead of raising."""
import asyncio
import time
from types import SimpleNamespace

from ..cards import card, lan
from ..poller import describe
from ._http import need

INTERVAL = 30
META = {
    "gamingpc": {"title": "Gaming PC", "icon": "windows.png"},
    "calibre_web": {"title": "Calibre-Web", "icon": "calibre-web.png", "link": lan("books")},
}


async def tcp_card(cid, host, port, timeout=3, off="down"):
    t0 = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        writer.close()
        await writer.wait_closed()
    except Exception as exc:
        return card(cid, status=off, reason=describe(exc), interval=INTERVAL, **META[cid])
    ms = (time.monotonic() - t0) * 1000
    return card(cid, status="up", stats=[{"label": "State", "value": "online", "tone": "good"},
                                         {"label": "Latency", "value": f"{ms:.0f} ms"}], interval=INTERVAL, **META[cid])


async def http_card(client, cid, url, meta=None, interval=INTERVAL):
    meta = meta if meta is not None else META[cid]
    try:
        r = await client.get(url)
        if r.status_code >= 500:
            r.raise_for_status()
    except Exception as exc:
        return card(cid, status="down", reason=describe(exc), interval=interval, **meta)
    return card(cid, status="up", stats=[{"label": "State", "value": "up", "tone": "good"}], interval=interval, **meta)


def _adapter(cid, check):
    return SimpleNamespace(__name__=f"reach.{cid}", INTERVAL=INTERVAL, CARDS={cid: META[cid]}, fetch=check)


async def _gamingpc(client, env):
    # A desktop that is off/asleep is not an outage: unknown (○) stays out of the pill and attention strip.
    return [await tcp_card("gamingpc", need(env, "GAMINGPC_HOST"), 22, off="unknown")]


async def _calibre(client, env):
    return [await http_card(client, "calibre_web", "http://host.docker.internal:8083/")]


gamingpc = _adapter("gamingpc", _gamingpc)
calibre_web = _adapter("calibre_web", _calibre)
