# tests/helpers.py
import asyncio
import json

import httpx


def mock_client(routes, calls=None):
    """routes: {(METHOD, path): (status, body)}; body dict/list -> JSON, str -> text."""
    def handler(request):
        if calls is not None:
            calls.append((request.method, request.url.path))
        status, body = routes.get((request.method, request.url.path), (404, {"error": "no route"}))
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test")


def run(coro):
    return asyncio.run(coro)


def by_id(cards):
    return {c["id"]: c for c in cards}


def stat(card, label):
    return next(s["value"] for s in card["stats"] if s["label"] == label)
