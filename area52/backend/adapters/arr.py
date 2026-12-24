"""Sonarr / Radarr / Prowlarr: one adapter each so one being down never blanks the others."""
import time
from types import SimpleNamespace

from ..cards import card, lan
from ._http import get_json, need

INTERVAL = 120
FAILING_GRACE_S = 15 * 60  # Prowlarr benches a flaky indexer for a few minutes many times a day
BASES = {
    "sonarr": "http://host.docker.internal:8989/api/v3",
    "radarr": "http://host.docker.internal:7878/api/v3",
    "prowlarr": "http://host.docker.internal:9696/api/v1",
}
META = {
    "sonarr": {"title": "Sonarr", "link": lan("sonarr")},
    "radarr": {"title": "Radarr", "link": lan("radarr")},
    "prowlarr": {"title": "Prowlarr", "link": lan("prowlarr")},
}
LIBRARY = {"sonarr": ("series", "Series", "SONARR_KEY"), "radarr": ("movie", "Movies", "RADARR_KEY")}


def _library_fetch(cid):
    resource, label, keyname = LIBRARY[cid]

    async def fetch(client, env):
        h = {"X-Api-Key": need(env, keyname)}
        base = BASES[cid]
        items = await get_json(client, f"{base}/{resource}", headers=h)
        queue = await get_json(client, f"{base}/queue", headers=h, params={"pageSize": 1})
        missing = await get_json(client, f"{base}/wanted/missing", headers=h, params={"pageSize": 1})
        stats = [{"label": label, "value": len(items)},
                 {"label": "Queue", "value": queue["totalRecords"], "tone": "info" if queue["totalRecords"] else "neutral"},
                 {"label": "Missing", "value": missing["totalRecords"], "tone": "warn" if missing["totalRecords"] else "good"}]
        return [card(cid, status="up", stats=stats, interval=INTERVAL, **META[cid])]
    return fetch


_failing_since = None  # when Prowlarr last went from no failing indexers to some


async def _prowlarr(client, env):
    global _failing_since
    h = {"X-Api-Key": need(env, "PROWLARR_KEY")}
    indexers = await get_json(client, f"{BASES['prowlarr']}/indexer", headers=h)
    failing = await get_json(client, f"{BASES['prowlarr']}/indexerstatus", headers=h)
    enabled = sum(1 for i in indexers if i.get("enable"))
    n = len(failing)
    now = time.monotonic()
    _failing_since = (now if _failing_since is None else _failing_since) if n else None
    # Every indexer failing means searches find nothing, so that skips the grace period.
    bad = n and (n >= enabled or now - _failing_since >= FAILING_GRACE_S)
    stats = [{"label": "Indexers", "value": enabled},
             {"label": "Failing", "value": n, "tone": "bad" if bad else "warn" if n else "good"}]
    status, reason = ("degraded", f"{n} indexer{'s' if n != 1 else ''} failing") if bad else ("up", "")
    return [card("prowlarr", status=status, reason=reason, stats=stats, interval=INTERVAL, **META["prowlarr"])]


def _adapter(cid, fetch):
    return SimpleNamespace(__name__=f"arr.{cid}", INTERVAL=INTERVAL, CARDS={cid: META[cid]}, fetch=fetch)


sonarr = _adapter("sonarr", _library_fetch("sonarr"))
radarr = _adapter("radarr", _library_fetch("radarr"))
prowlarr = _adapter("prowlarr", _prowlarr)
