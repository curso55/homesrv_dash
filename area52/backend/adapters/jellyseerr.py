"""Jellyseerr request counts + request list (titles cached by mediaType+tmdbId; titles never change)."""
import httpx

from ..cards import card, lan
from ._http import get_json, need

INTERVAL = 60
BASE = "http://host.docker.internal:5055"
CARDS = {"jellyseerr": {"title": "Jellyseerr", "link": lan("requests")},
         "requests": {"title": "Requests", "icon": "jellyseerr.png", "link": lan("requests")}}
STATUS = {1: "pending", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}
_titles = {}  # (mediaType, tmdbId) -> title; titles never change, so only new requests cost a lookup


async def _title(client, h, media):
    key = (media.get("mediaType"), media.get("tmdbId"))
    if key not in _titles:
        kind = "movie" if key[0] == "movie" else "tv"
        try:
            d = await get_json(client, f"{BASE}/api/v1/{kind}/{key[1]}", headers=h)
        except httpx.HTTPError:
            return "?"  # not cached: a deleted/bad tmdbId gets retried next poll instead of staying "?" forever
        if len(_titles) > 500:
            _titles.clear()
        _titles[key] = d.get("title") or d.get("name") or "?"
    return _titles[key]


async def fetch(client, env):
    h = {"X-Api-Key": need(env, "JELLYSEERR_KEY")}
    c = await get_json(client, f"{BASE}/api/v1/request/count", headers=h)
    stats = [{"label": "Pending", "value": c["pending"], "tone": "warn" if c["pending"] else "neutral"},
             {"label": "Approved", "value": c["approved"]},
             {"label": "Available", "value": c["available"]}]
    reqs = await get_json(client, f"{BASE}/api/v1/request", headers=h, params={"take": 10, "skip": 0, "sort": "added"})
    rows = [[await _title(client, h, r.get("media") or {}), (r.get("requestedBy") or {}).get("displayName", "?"),
             STATUS.get(r.get("status"), "?"), r.get("createdAt", "")] for r in reqs.get("results", [])]
    requests_card = card("requests", status="up", table={"columns": ["Title", "By", "Status", "Requested"], "rows": rows, "empty": "No requests"},
                         interval=INTERVAL, **CARDS["requests"])
    return [card("jellyseerr", status="up", stats=stats, interval=INTERVAL, **CARDS["jellyseerr"]), requests_card]
