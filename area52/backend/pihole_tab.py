"""The Pi-hole tab: the last 24 hours of lookups kept in memory for the page to filter. View only: nothing here changes Pi-hole."""
import asyncio
import json
import re
import time

import httpx

from .adapters import pihole
from .cards import clean_reason

WINDOW_S = 86400
OVERLAP_S = 60  # a lookup's answer can still change shortly after it was asked
FRESH_S = 4  # several open pages share one question to Pi-hole
INFO_S = 60
PAGE = 10000  # the most Pi-hole gives per request
MAX_PAGES = 40  # shortcut: a day above 400,000 lookups loses its oldest part, today it is about 40,000
RANGES = {"7d": (7 * 86400, 3600), "30d": (30 * 86400, 14400)}
HISTORY_S = 600
BLOCKED = {"GRAVITY", "REGEX", "DENYLIST", "SPECIAL_DOMAIN"}
DOMAIN = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
IPV6 = re.compile(r"(?i)(?<![\w:])(?=[0-9a-f:]*::|(?:[0-9a-f]+:){4})[0-9a-f:]{3,}(?!\w)")  # a time like 12:30:05 stays
MAC = re.compile(r"(?i)\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b")
LISTS = [("adblock/pro", "HaGeZi Pro", "ads and trackers"), ("tif", "HaGeZi Threats", "malware and phishing"),
         ("adblock/fake", "HaGeZi Fake", "scam shops"), ("stalkerware", "Stalkerware", "spying apps"),
         ("android-tracking", "Android tracking", "phones"), ("smarttv", "Smart TV", "TV tracking"),
         ("amazonfiretv", "Fire TV", "Amazon tracking"), ("urlhaus", "URLhaus", "active malware hosts"),
         ("phishing", "Phishing", "fake login pages"), ("anudeepnd/whitelist", "Always allowed", "keeps sites working")]


class NotADomain(ValueError):
    pass


def kind(status):
    """b blocked, x blocked because of a name behind it (CNAME), c from memory, f looked up."""
    if status.endswith("_CNAME"):
        return "x"
    if status in BLOCKED or status.startswith("EXTERNAL_BLOCKED"):
        return "b"
    return "c" if status.startswith("CACHE") else "f"


def rule_of(q, k):
    """Which rule blocked it. Pi-hole counts lists as -(id + 2) and own rules as id. 0: built into Pi-hole or unknown."""
    v = q.get("list_id")
    return v if k in "bx" and isinstance(v, int) else 0


def list_name(address):
    for part, name, what in LISTS:
        if part in address.lower():
            return name, what
    return clean_reason(address.rstrip("/").rsplit("/", 1)[-1]) or "List", ""


def verdict(domain, found):
    """What Pi-hole does with a domain for a device in the default group, in the order FTL decides it:
    allowed by name, allowed by pattern, blocked by name, on an allow list, on a block list, blocked by pattern."""
    def live(rows):
        return [r for r in rows if r.get("enabled") and 0 in r.get("groups", [])]
    rules, lists = live(found.get("domains", [])), live(found.get("gravity", []))

    def rule(type_, how):
        return next((r for r in rules if (r["type"], r["kind"]) == (type_, how)), None)
    out = {"domain": domain, "blocked": False, "by": ""}
    for type_, how, by in (("allow", "exact", "rule"), ("allow", "regex", "pattern"), ("deny", "exact", "rule")):
        if rule(type_, how):
            return out | {"blocked": type_ == "deny", "by": by}
    for type_ in ("allow", "block"):
        hit = next((r for r in lists if r["type"] == type_), None)
        if hit:
            return out | {"blocked": type_ == "block", "by": "list", "list": list_name(hit["address"])[0]}
    return out | {"blocked": True, "by": "pattern"} if rule("deny", "regex") else out


class PiholeTab:
    def __init__(self, client, env, clock=time.time):
        self.client, self.env, self.clock = client, env, clock
        self._rows = []  # (time, id, domain, ip, kind, rule), oldest first
        self._names = {}
        self._upto = 0  # everything before this second has been read
        self._info = (0, None)
        self._history = {}
        self._read, self._long = asyncio.Lock(), asyncio.Lock()

    async def _get(self, path):
        return await pihole.get(self.client, self.env, path)

    async def _refresh(self):
        now = int(self.clock())
        if now < self._upto:  # the clock was set back: read the day again
            self._upto = 0
        if now - self._upto < FRESH_S:
            return
        start = max(now - WINDOW_S, self._upto - OVERLAP_S)
        got = {}
        for page in range(MAX_PAGES):
            qs = (await self._get(f"/queries?from={start}&until={now + 1}&length={PAGE}&start={page * PAGE}"))["queries"]
            for q in qs:
                k, c = kind(q["status"]), q["client"]
                got[int(q["time"]), q["id"]] = (int(q["time"]), q["id"], q["domain"], c["ip"], k, rule_of(q, k))
                self._names[c["ip"]] = c.get("name") or ""
            if len(qs) < PAGE:
                break
        kept = [r for r in self._rows if now - WINDOW_S <= r[0] < start]
        self._rows = kept + sorted(got.values())  # by time, then id: ids can start again after a restart
        self._upto = now

    async def _state(self):
        b = await self._get("/dns/blocking")
        timer = b.get("timer")
        return {"blocking": b["blocking"], "until": None if timer is None else self.clock() + timer}

    async def _about(self):
        at, info = self._info
        if info and self.clock() - at < INFO_S:
            return info
        async def ask(path):
            try:
                return await self._get(path)
            except httpx.HTTPError:
                return None  # a missing detail must not take the page down; the page says "not known"
        summary, lists, version, messages, ups = await asyncio.gather(
            *(ask(p) for p in ("/stats/summary", "/lists", "/info/version", "/info/messages", "/stats/upstreams")))
        core = version["version"]["core"] if version else {}
        local, remote = ((core.get(k) or {}).get("version") for k in ("local", "remote"))
        up = max((u for u in ups["upstreams"] if u["port"] > 0), key=lambda u: u["count"], default=None) if ups else None
        info = {
            "gravity": summary and summary["gravity"]["domains_being_blocked"],
            "lists": lists and [dict(zip(("name", "what"), list_name(x["address"]))) | {
                "rule": -(x["id"] + 2), "allow": x["type"] == "allow", "on": bool(x["enabled"]), "number": x["number"],
                "updated": x["date_updated"], "ok": x["status"] in (1, 2)} for x in lists["lists"]],  # 1 downloaded, 2 unchanged
            "version": local, "newer": remote if remote and remote != local else None,
            "messages": messages and [{"text": clean_reason(IPV6.sub("[host]", MAC.sub("[device]", m.get("plain") or m["type"]))), "at": m["timestamp"]}
                                      for m in messages["messages"]][-5:],
            "answer_ms": round((up["statistics"]["response"] or 0) * 1000) if up else None}
        if None not in (summary, lists, version, messages, ups):
            self._info = (self.clock(), info)
        return info

    async def view(self, since=0):
        """Lookups from shortly before `since` on (0: all 24 hours). The page replaces everything it has from `from` on."""
        async with self._read:
            await self._refresh()
            rows, names, upto = self._rows, dict(self._names), self._upto
            info = await self._about()
        state = await self._state()
        return await asyncio.to_thread(self._pack, rows, names, upto, since, info | state | {"now": self.clock()})

    @staticmethod
    def _pack(rows, names, upto, since, more):
        start = max(0, int(since) - OVERLAP_S)
        domains, devices, out = {}, {}, []
        for t, i, d, ip, k, rule in rows:
            if t >= start:
                out.append((t, i, domains.setdefault(d, len(domains)), devices.setdefault(ip, len(devices)), k, rule))
        return json.dumps(more | {"from": start, "upto": upto, "domains": list(domains), "rows": out,
                                  "devices": [{"ip": ip, "name": names.get(ip, "")} for ip in devices]}, separators=(",", ":"))

    async def history(self, rng):
        async with self._long:  # several open pages: one question to Pi-hole's database
            return await self._history_of(rng)

    async def _history_of(self, rng):
        at, bars = self._history.get(rng, (0, None))
        now = int(self.clock())
        if bars is None or now - at > HISTORY_S:
            length, step = RANGES[rng]
            sums = {}
            for h in (await self._get(f"/history/database?from={now - length}&until={now}"))["history"]:
                s = sums.setdefault(int(h["timestamp"]) // step * step, [0, 0, 0])
                for i, v in enumerate((h["blocked"], h["cached"], max(0, h["total"] - h["blocked"] - h["cached"]))):
                    s[i] += v
            bars = [[t, *s] for t, s in sorted(sums.items())]
            self._history[rng] = (now, bars)
        return {"step": RANGES[rng][1], "bars": bars}

    async def domain(self, name):
        name = name.strip().lower().rstrip(".")
        if not DOMAIN.fullmatch(name):  # it becomes part of a path
            raise NotADomain("That is not a full domain name")
        return verdict(name, (await self._get(f"/search/{name}?N=100"))["search"])
