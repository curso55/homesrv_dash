"""Pi-hole v6: reuse one API session (FTL caps concurrent sessions); re-auth only on 401, through LoginGate."""
import asyncio
import math

import httpx

from ..cards import card, lan
from ..fmt import pct
from ._http import LoginFailed, LoginGate, need

INTERVAL = 30
BASE = "http://host.docker.internal:8080/api"
CARDS = {"pihole": {"title": "Pi-hole", "icon": "pi-hole.png", "link": lan("dns")},
         "pihole_blocked": {"title": "Top blocked domains", "icon": "pi-hole.png", "link": lan("dns")},
         "pihole_clients": {"title": "Top clients", "icon": "pi-hole.png", "link": lan("dns")}}
_gate = LoginGate(cooldown=900)
_sid = None
_login_lock = asyncio.Lock()


async def _login(client, env):
    global _sid
    _gate.check()
    r = await client.post(f"{BASE}/auth", json={"password": need(env, "PIHOLE_PASSWORD")})
    try:
        session = r.json()["session"] if r.status_code == 200 else {}
        sid = session["sid"] if session.get("valid") else None
    except (ValueError, KeyError, TypeError, AttributeError):  # not the answer Pi-hole documents
        sid = None
    if not (isinstance(sid, str) and sid and sid.isascii() and sid.isprintable()):  # must fit in a header
        _gate.failed()
        raise LoginFailed()
    _gate.ok()
    _sid = sid


async def get(client, env, path):
    """One reading with the shared session. Also used by the Pi-hole tab, so a login must not run twice at once."""
    async with _login_lock:
        if _sid is None:
            await _login(client, env)
        sid = _sid
    r = await client.get(f"{BASE}{path}", headers={"X-FTL-SID": sid})
    if r.status_code == 401:
        async with _login_lock:
            if _sid == sid:  # nobody else renewed it meanwhile
                await _login(client, env)
            sid = _sid
        r = await client.get(f"{BASE}{path}", headers={"X-FTL-SID": sid})
        if r.status_code == 401:  # fresh login didn't fix it: don't relogin every poll (session-storm risk)
            if _sid == sid:
                _gate.failed()
    r.raise_for_status()
    try:
        return r.json()
    except ValueError as exc:
        raise httpx.DecodingError("not JSON", request=r.request) from exc


async def fetch(client, env):
    summary = await get(client, env, "/stats/summary")
    state = await get(client, env, "/dns/blocking")
    blocking, timer = state["blocking"], state.get("timer")
    top = await get(client, env, "/stats/top_domains?blocked=true&count=10")
    clients = await get(client, env, "/stats/top_clients?count=10")
    q = summary["queries"]
    stats = [{"label": "Queries", "value": q["total"], "spark": "dns_queries", "delta": True},
             {"label": "Blocked", "value": pct(q["percent_blocked"]), "tone": "good", "spark": "blocked_pct"}]
    status, reason = ("up", "") if blocking == "enabled" else ("degraded", f"blocking {blocking}")
    if status == "degraded" and timer:
        reason = f"blocking paused, {math.ceil(timer / 60)} min left"
    blocked_card = card("pihole_blocked", status="up", interval=INTERVAL, **CARDS["pihole_blocked"],
                        table={"columns": ["Domain", "Hits"], "rows": [[d["domain"], d["count"]] for d in top["domains"]]})
    clients_card = card("pihole_clients", status="up", interval=INTERVAL, **CARDS["pihole_clients"],
                        table={"columns": ["Client", "IP", "Queries"],
                               "rows": [[c.get("name") or "—", c.get("ip") or "—", c["count"]] for c in clients["clients"]]})
    return [card("pihole", status=status, reason=reason, stats=stats, interval=INTERVAL,
                 metrics={"dns_queries": q["total"], "blocked_pct": q["percent_blocked"]}, **CARDS["pihole"]),
            blocked_card, clients_card]
