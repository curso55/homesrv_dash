"""Runs every adapter on its own interval and keeps the latest card per id (spec section 5)."""
import asyncio
import logging
import time
from datetime import datetime, timezone

import httpx

from . import history, layout
from .cards import card, clean_reason, iso

log = logging.getLogger("area52.poller")
DEFAULT_TIMEOUT = 8
RECHECK_S = 30  # a working card's first failed poll is confirmed this soon before it goes down


# Cards in any Security section, plus the IDS summary and the tunnel isolation check (v2 spec §5.1).
SECURITY_IDS = frozenset({i for secs in layout.TABS.values() for label, ids in secs if label == "Security" for i in ids}
                         | {"ips", "ids", "falco", "tunnel_isolation"})


def kind_of(card_id):
    return "security" if card_id in SECURITY_IDS else "change"


def describe(exc):
    # Only a status code, "timeout", or a class name: never exception text (it can hold URLs/keys).
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, (asyncio.TimeoutError, httpx.TimeoutException)):
        return "timeout"
    return type(exc).__name__


class Poller:
    def __init__(self, adapters, client, env):
        self.adapters = list(adapters)
        self.client = client
        self.env = env
        self.cards = {}
        self._tasks = []
        self._events = []
        self._reported = set()  # ids that have reported at least once since start (first report is not an event)
        self.since = {}
        self._unconfirmed = set()  # adapters whose last poll failed once after a good one
        for a in self.adapters:
            for cid, meta in a.CARDS.items():
                self.cards[cid] = card(cid, status="unknown", reason="not polled yet", interval=a.INTERVAL, **meta)

    def _set(self, c):
        cid, prev = c["id"], self.cards.get(c["id"])
        if cid in self._reported and prev is not None and prev["status"] != c["status"]:
            now = time.time()
            self._events.append({"ts": int(now), "card_id": cid, "title": c.get("title") or cid, "from": prev["status"],
                                 "to": c["status"], "reason": c.get("reason", ""), "kind": kind_of(cid)})
            del self._events[:-history.EVENTS_CAP]
            self.since[cid] = iso(datetime.fromtimestamp(now, timezone.utc))
        self._reported.add(cid)
        self.cards[cid] = c

    def drain_events(self):
        out, self._events = self._events, []
        return out

    async def run_once(self, adapter):
        from .adapters._http import LoginBackoff, LoginFailed, MissingConfig  # lazy: adapters import poller (reach.describe)
        name = getattr(adapter, "__name__", repr(adapter))
        try:
            cards = await asyncio.wait_for(adapter.fetch(self.client, self.env), getattr(adapter, "TIMEOUT", DEFAULT_TIMEOUT))
        except Exception as exc:  # one adapter's failure never touches the others
            reason = describe(exc)
            expected = isinstance(exc, (httpx.HTTPError, asyncio.TimeoutError, MissingConfig, LoginFailed, LoginBackoff))
            log.warning("adapter %s failed: %s", name, reason, exc_info=not expected)
            # One failed poll is usually a blip: keep the last good cards until the recheck fails too.
            # Config and login errors are definite, so they show at once.
            definite = isinstance(exc, (MissingConfig, LoginFailed, LoginBackoff))
            working = any(self.cards[cid]["status"] in ("up", "degraded") for cid in adapter.CARDS)
            if working and not definite and name not in self._unconfirmed:
                self._unconfirmed.add(name)
                return
            self._unconfirmed.discard(name)
            for cid, meta in adapter.CARDS.items():
                prev = self.cards.get(cid)
                if prev and prev["status"] != "unknown":
                    self._set({**prev, "status": "down", "reason": clean_reason(reason)})
                else:
                    self._set(card(cid, status="down", reason=reason, interval=adapter.INTERVAL, **meta))
            return
        self._unconfirmed.discard(name)
        for c in cards:
            self._set(c)

    async def _loop(self, adapter):
        while True:
            await self.run_once(adapter)
            name = getattr(adapter, "__name__", repr(adapter))
            await asyncio.sleep(min(adapter.INTERVAL, RECHECK_S) if name in self._unconfirmed else adapter.INTERVAL)

    def start(self):
        self._tasks = [asyncio.create_task(self._loop(a)) for a in self.adapters]

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []

    def snapshot(self):
        return dict(self.cards)
