"""AI broker HTTP surface (spec §3-4). Runs on a unix socket behind Caddy basic_auth."""
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import tab

ALLOWED_ORIGINS = {"https://dash.area52.lan", "https://mc.area52.lan"}
CACHE_S = 5


def create_app(build=tab.build_tab, clock=time.time):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    cache = {"at": None, "data": None}

    @app.middleware("http")
    async def csrf_guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.headers.get("x-area52") != "1" or request.headers.get("origin") not in ALLOWED_ORIGINS:
                return JSONResponse({"detail": "forbidden"}, status_code=403)
        return await call_next(request)

    @app.get("/api/ai/health")
    def health():
        return {"ok": True}

    @app.get("/api/ai/tab")
    def ai_tab():
        now = clock()
        if cache["at"] is None or now - cache["at"] >= CACHE_S:
            cache.update(at=now, data=build(now))
        return cache["data"]

    return app


app = create_app()
