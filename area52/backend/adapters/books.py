"""LazyLibrarian, Mylar3, Suwayomi."""
from types import SimpleNamespace

from ..cards import card, lan
from . import reach
from ._http import get_json, need

INTERVAL = 300
BASES = {
    "lazylibrarian": "http://host.docker.internal:5299",
    "mylar3": "http://host.docker.internal:8095",
    "suwayomi": "http://host.docker.internal:4567",
}
META = {
    "lazylibrarian": {"title": "LazyLibrarian", "link": lan("lazylibrarian")},
    "mylar3": {"title": "Mylar3", "icon": "mylar.png", "link": lan("mylar3")},
    "suwayomi": {"title": "Suwayomi", "link": lan("suwayomi")},
}
KEYS = {"lazylibrarian": "LAZYLIBRARIAN_KEY", "mylar3": "MYLAR3_KEY"}


def count_items(payload):
    """getWanted returns a list, or a dict wrapping one (shape varies by app/version)."""
    if isinstance(payload, list):
        return len(payload)
    if isinstance(payload, dict):
        inner = payload.get("data", payload)
        if isinstance(inner, list):
            return len(inner)
        if isinstance(inner, dict):
            return next((len(v) for v in inner.values() if isinstance(v, list)), 0)
    return 0


def _wanted(cid):
    async def fetch(client, env):
        # apikey rides in the query string: describe() + the quiet httpx logger keep it out of cards/logs
        payload = await get_json(client, f"{BASES[cid]}/api", params={"cmd": "getWanted", "apikey": need(env, KEYS[cid])})
        n = count_items(payload)
        return [card(cid, status="up", stats=[{"label": "Wanted", "value": n, "tone": "info" if n else "neutral"}],
                     interval=INTERVAL, **META[cid])]
    return fetch


async def _suwayomi(client, env):
    # Suwayomi's auth is deliberately on and this task has no credential for it:
    # SPA-root reachability stands in for a real data check (controller ruling).
    return [await reach.http_card(client, "suwayomi", f"{BASES['suwayomi']}/", meta=META["suwayomi"], interval=INTERVAL)]


def _adapter(cid, fetch):
    return SimpleNamespace(__name__=f"books.{cid}", INTERVAL=INTERVAL, CARDS={cid: META[cid]}, fetch=fetch)


lazylibrarian = _adapter("lazylibrarian", _wanted("lazylibrarian"))
mylar3 = _adapter("mylar3", _wanted("mylar3"))
suwayomi = _adapter("suwayomi", _suwayomi)
