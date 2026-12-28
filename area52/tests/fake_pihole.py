"""A made-up Pi-hole for tests and scripts/preview.py: answers the calls the dashboard makes, and refuses any change."""
import math
import random

import httpx

PRO, ALLOWLIST = "https://lists.example/adblock/pro.txt", "https://lists.example/anudeepND/whitelist.txt"
DEVICES = [("192.0.2.10", "server"), ("192.0.2.50", "blue-phone"), ("192.0.2.20", "desk-pc"), ("192.0.2.51", "tv-stick"),
           ("192.0.2.52", ""), ("192.0.2.53", "<img src=x onerror=alert(1)>")]
ADS = ["telemetry.example.net", "ads.example.net", "metrics.example.org"]
SITES = ["news.example.com", "video.example.com", "mail.example.org", "updates.example.net", "shop.example.com", "cdn.example.net"]


def made_up_day(now, n=6000):
    rnd, out = random.Random(52), []
    for i in range(n):
        t = now - 86400 + 86400 * i / n
        busy = 0.5 + 0.5 * math.sin(t / 86400 * 2 * math.pi)
        if i % 5 == 0:
            ip, domain, status, rule = DEVICES[1][0], ADS[0], "GRAVITY", -3
        elif rnd.random() < 0.1:
            ip, domain, status, rule = rnd.choice(DEVICES)[0], rnd.choice(ADS), "GRAVITY", -3
        else:
            ip, domain = rnd.choice(DEVICES)[0], rnd.choice(SITES)
            status, rule = ("CACHE" if rnd.random() < 0.5 + 0.3 * busy else "FORWARDED"), None
        out.append(query(i + 1, t, domain, ip, status, rule))
    return out


def query(i, t, domain, ip="192.0.2.50", status="CACHE", rule=None):
    return {"id": i, "time": t, "type": "A", "status": status, "domain": domain, "list_id": rule,
            "client": {"ip": ip, "name": dict(DEVICES).get(ip) or None}}


class FakePihole:
    def __init__(self, clock, queries=()):
        self.clock, self.queries = clock, list(queries)
        self.blocking, self.until = "enabled", None
        self.rules = []  # as /domains returns them
        self.on_lists = {d: [("block", PRO)] for d in ADS}
        self.calls = []
        self.fail = None  # path that answers 500

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.answer))

    def answer(self, request):
        path, p, now = request.url.path.removeprefix("/api"), request.url.params, self.clock()
        self.calls.append((request.method, path))
        if path == self.fail:
            return httpx.Response(500, json={})
        if self.until and now >= self.until:
            self.blocking, self.until = "enabled", None
        return httpx.Response(200, json=self.route(request.method, path, p, now))

    def route(self, method, path, p, now):
        if path == "/auth":
            return {"session": {"valid": True, "sid": "s"}}
        assert method == "GET", f"the dashboard must not change Pi-hole: {method} {path}"
        if path == "/dns/blocking":
            return {"blocking": self.blocking, "timer": self.until and self.until - now}
        if path == "/queries":
            rows = [q for q in reversed(self.queries) if int(p["from"]) <= q["time"] <= int(p["until"])]
            start = int(p["start"])
            return {"queries": rows[start:start + min(int(p["length"]), 10000)]}
        if path.startswith("/search/"):
            d = path.removeprefix("/search/")
            return {"search": {"domains": [r for r in self.rules if r["domain"] == d],
                               "gravity": [{"type": t, "address": a, "enabled": True, "groups": [0]} for t, a in self.on_lists.get(d, [])]}}
        if path == "/history/database":
            return {"history": [{"timestamp": t, "total": 100, "blocked": 20, "cached": 70, "forwarded": 5}
                                for t in range(int(p["from"]) // 600 * 600, int(p["until"]), 600)]}
        lists = [(1, PRO, "block", 239510, 1), (2, ALLOWLIST, "allow", 191, 2), (3, "https://lists.example/urlhaus.txt", "block", 689, 4)]
        blocked = sum(q["status"] == "GRAVITY" for q in self.queries)
        return {
            "/lists": {"lists": [{"id": i, "address": a, "type": t, "enabled": True, "number": n, "status": s,
                                  "date_updated": int(now) - 40000} for i, a, t, n, s in lists]},
            "/info/version": {"version": {"core": {"local": {"version": "v6.7"}, "remote": {"version": None}}}},
            "/info/messages": {"messages": [{"type": "NTP", "timestamp": now - 7200, "plain":
                                             "Error in NTP client: no answer from 192.0.2.77 (aa:bb:cc:00:00:01)"}]},
            "/stats/upstreams": {"upstreams": [{"port": -1, "count": 9, "statistics": {"response": 0}},
                                               {"port": 5335, "count": 5, "statistics": {"response": 0.0421}}]},
            "/stats/summary": {"gravity": {"domains_being_blocked": 240199},
                               "queries": {"total": len(self.queries), "percent_blocked": 100 * blocked / max(1, len(self.queries))}},
            "/stats/top_domains": {"domains": []}, "/stats/top_clients": {"clients": []}}[path]
