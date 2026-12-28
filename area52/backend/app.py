"""HTTP surface: /api/tab/{name}, /api/topology, /api/history, /api/health, and the static frontend."""
import asyncio
import hmac
import http.cookiejar
import logging
import os
import time
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import history, layout, pihole_tab
from .adapters import graphs
from .adapters._http import LoginBackoff, LoginFailed, MissingConfig
from .cards import card
from .poller import Poller, describe

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
logging.getLogger("httpx").setLevel(logging.WARNING)  # INFO lines carry full URLs incl. apikey= params


STRIP = ("client_macs",)  # server-only card fields (MACs never reach the browser)
SPARK_TTL_S = 300
HISTORY_TTL_S = 60
HISTORY_DAYS = 7
ATTENTION_ORDER = {"down": 0, "stale": 1, "degraded": 2}


def _ids(tab):
    return list(dict.fromkeys(i for _, ids in layout.TABS[tab] for i in ids))


def _get(cards_by_id, i):
    return cards_by_id.get(i) or card(i, i, "unknown", reason="no data yet")


def effective(c, now):
    """Server-side staleness (v2 spec §11): up/degraded cards silent for > 3 intervals count as stale."""
    try:
        age = now - datetime.fromisoformat(c["updated"].replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError, AttributeError):
        age = 0
    if c["status"] in ("up", "degraded") and age > 3 * (c.get("interval") or 60):
        return "stale", f"no update for {int(age // 60)} min"
    return c["status"], c.get("reason", "")


def summarize(cards_by_id, since=None, now=None):
    now = time.time() if now is None else now
    since = since or {}
    counts = dict.fromkeys(("up", "degraded", "stale", "down", "unknown"), 0)
    attention = []
    for tab, i in [*(("dashboard", i) for i in _ids("dashboard")), ("jeeves", "jeeves")]:  # he guards the rest: down is news
        c = _get(cards_by_id, i)
        status, reason = effective(c, now)
        counts[status] += 1
        if status in ("down", "stale", "degraded"):
            attention.append({"id": i, "title": c["title"], "status": status, "reason": reason,
                              "since": None if status == "stale" else since.get(i), "tab": tab})
    attention.sort(key=lambda a: ATTENTION_ORDER[a["status"]])
    per_tab = {t: sum((effective(c, now)[0] in ("down", "stale", "degraded")) + c.get("badge", 0)
                      for c in (_get(cards_by_id, i) for i in _ids(t))) for t in layout.TABS}
    return {"counts": counts, "per_tab": per_tab, "attention": attention}


def build_tab(name, cards_by_id, since=None):
    sections = []
    for label, ids in layout.TABS[name]:
        cards = [{k: v for k, v in _get(cards_by_id, i).items() if k not in STRIP} for i in ids]
        sections.append({"label": label, "cards": cards})
    return {"tab": name, "sections": sections, "summary": summarize(cards_by_id, since)}


@contextmanager
def pihole_errors():
    try:
        yield
    except pihole_tab.NotADomain as exc:
        raise HTTPException(422, str(exc)) from None
    except (httpx.HTTPError, MissingConfig, LoginFailed, LoginBackoff) as exc:
        raise HTTPException(502, f"Pi-hole did not answer ({describe(exc)})") from None


def create_app(source=dict, poller=None, history_path=None, gate=None, dns=None):
    @asynccontextmanager
    async def lifespan(app):
        if poller:
            poller.start()
        sampler = asyncio.create_task(history.sample_loop(poller, history_path)) if poller and history_path else None
        yield
        if sampler:
            sampler.cancel()
            await asyncio.gather(sampler, return_exceptions=True)
        if poller:
            await poller.stop()
            await poller.client.aclose()
            for a in getattr(poller, "adapters", []):
                close = getattr(a, "close", None)  # an adapter's own background task
                if close is not None:
                    await close()
                client = getattr(a, "_client", None)
                if client is not None:
                    await client.aclose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=10_000, compresslevel=5)  # a day of lookups is about 2 MB

    if gate is not None:
        # Every container on the compose network can reach area52:8000 directly, around Caddy's allowlist.
        # Only Caddy knows this secret (header_up in caddy/area52_gate.caddy).
        # Empty secret = misconfigured: deny everything but the healthcheck rather than fail open.
        @app.middleware("http")
        async def caddy_only(request, call_next):
            sent = request.headers.get("x-area52-gate", "").encode()
            if request.url.path != "/api/health" and not (gate and hmac.compare_digest(sent, gate.encode())):
                return JSONResponse({"detail": "forbidden"}, 403)
            return await call_next(request)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/tab/{name}")
    def tab(name: str):
        if name not in layout.TABS:
            raise HTTPException(404, "unknown tab")
        return build_tab(name, source(), getattr(poller, "since", None))

    @app.get("/api/events")
    async def events(limit: int = Query(100, ge=1, le=500),
                     kind: Literal["change", "security", "client"] | None = None):
        if history_path is None:
            return {"events": []}
        return {"events": await asyncio.to_thread(history.read_events, history_path, limit, kind)}

    spark_cache = {"at": None, "data": None}

    @app.get("/api/spark")
    async def spark():
        if history_path is None:
            return {"x": [], "series": {}}
        now = time.monotonic()
        if spark_cache["at"] is None or now - spark_cache["at"] > SPARK_TTL_S:
            spark_cache["data"] = await asyncio.to_thread(graphs.read_spark, history_path)
            spark_cache["at"] = now
        return spark_cache["data"]

    @app.get("/api/topology")
    def topology():
        cards, now = source(), time.time()  # snapshot only: never triggers a router request
        topo, containers = _get(cards, "topology"), _get(cards, "containers")
        status, reason = effective(topo, now)
        states = {}
        if effective(containers, now)[0] in ("up", "degraded"):
            rows = (containers.get("table") or {}).get("rows") or []
            states = {str(r[0]): str(r[1]) for r in rows if r and len(r) >= 2}
        return {"status": status, "reason": reason, "updated": topo.get("updated"), "interval": topo.get("interval"),
                "topology": topo.get("topology"), "containers": states}

    history_cache = {"at": None, "data": None}

    @app.get("/api/history")
    async def card_history():
        now = time.monotonic()
        if history_cache["at"] is None or now - history_cache["at"] > HISTORY_TTL_S:
            to = int(time.time())
            cards = {} if history_path is None else await asyncio.to_thread(
                history.read_card_events, history_path, HISTORY_DAYS, to)
            history_cache["data"] = {"from": to - HISTORY_DAYS * 86400, "to": to, "cards": cards}
            history_cache["at"] = now
        return history_cache["data"]

    @app.get("/api/graph/{cid}")
    async def graph(cid: str, rng: Literal["24h", "7d", "30d"] = Query("24h", alias="range")):
        if cid not in graphs.GRAPHS:
            raise HTTPException(404, "unknown graph")
        if history_path is None:
            raise HTTPException(503, "no history")
        return await asyncio.to_thread(graphs.read_graph, history_path, cid, rng)

    if dns is not None:
        @app.get("/api/pihole")
        async def pihole_view(since: int = Query(0, ge=0, le=10**11)):
            with pihole_errors():
                return Response(await dns.view(since), media_type="application/json")

        @app.get("/api/pihole/history")
        async def pihole_history(rng: Literal["7d", "30d"] = Query(alias="range")):
            with pihole_errors():
                return await dns.history(rng)

        @app.get("/api/pihole/domain")
        async def pihole_domain(name: str = Query(max_length=254)):
            with pihole_errors():
                return await dns.domain(name)

    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
    return app


def make_shared_client(transport=None):
    """Shared client for adapters with no per-service cookie jar of their own (spec: Pi-hole's X-FTL-SID
    session cookie, or Calibre-Web/Suwayomi cookies, must never ride along to another host.docker.internal
    service on the same client). allowed_domains=[] rejects every domain, so no cookie is ever stored/sent;
    Pi-hole keeps working because it authenticates via the X-FTL-SID header, not a cookie."""
    jar = http.cookiejar.CookieJar(policy=http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
    return httpx.AsyncClient(timeout=5, cookies=jar, transport=transport)


def build_live_app():
    from .adapters import ADAPTERS
    poller = Poller(ADAPTERS, make_shared_client(), os.environ)
    return create_app(source=poller.snapshot, poller=poller, history_path=history.DB,
                      dns=pihole_tab.PiholeTab(poller.client, os.environ),
                      gate=os.environ.get("AREA52_GATE", ""))


app = build_live_app()
