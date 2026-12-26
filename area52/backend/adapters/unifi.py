"""UDM stats + WireGuard/VPN server clients, via a View-Only local account.
Login failures back off 30 min: UniFi OS locks accounts after repeated failed logins."""
import asyncio
import os
import time

import httpx

from .. import history
from ..cards import card
from ..fmt import duration, mbit, size
from ._http import LoginFailed, LoginGate, get_json, need
from .router_map import build

INTERVAL = 30
HISTORY_DB = history.DB
BASE = os.environ.get("UNIFI_URL") or "https://192.168.1.1"
CARDS = {
    "udm": {"title": "Router", "icon": "unifi.png"},
    "ips": {"title": "IPS", "icon": "unifi.png"},
    "wireguard": {"title": "WireGuard", "icon": "wireguard.png"},
    "unifi_clients": {"title": "Clients", "icon": "unifi.png"},
    "topology": {"title": "Network map", "icon": "unifi.png"},
}
SLOW_PATHS = tuple(f"/proxy/network/api/s/default/rest/{p}" for p in ("user", "networkconf", "portforward"))
SLOW_TTL_S = 600
SLOW_RETRY_S = 60
SLOW_BUDGET_S = 20  # hard limit for one whole background refresh
_client = httpx.AsyncClient(base_url=BASE, timeout=5, verify=False)  # UDM self-signed cert, LAN-only
_gate = LoginGate(cooldown=1800)
_logged_in = False
_slow_cache = {}  # path -> (next try, last good value or None)
_slow_task = None  # the one background refresh


async def _login(env):
    global _logged_in
    _gate.check()
    r = await _client.post("/api/auth/login", json={"username": need(env, "UNIFI_USER"), "password": need(env, "UNIFI_PASS")})
    if r.status_code != 200:
        _gate.failed()
        _logged_in = False
        raise LoginFailed()
    _gate.ok()
    _logged_in = True


async def _get(env, path, optional=False):
    """optional: a refusal just raises. It never logs in or trips the gate (account lockout risk)."""
    if not _logged_in and not optional:
        await _login(env)
    r = await _client.get(path)
    if optional and r.status_code != 200:
        raise httpx.HTTPStatusError("not 200", request=r.request, response=r)
    if r.status_code == 401:
        await _login(env)
        r = await _client.get(path)
        if r.status_code == 401:  # fresh login didn't fix it: don't relogin every poll (account lockout risk)
            _gate.failed()
    r.raise_for_status()
    return r.json()["data"]


def udm_card(health, devices):
    sub = {h["subsystem"]: h for h in health}
    wan = sub.get("wan", {})
    udm = next((d for d in devices if d.get("type") == "udm"), devices[0] if devices else {})
    clients = sub.get("lan", {}).get("num_user", 0) + sub.get("wlan", {}).get("num_user", 0)
    stats = [{"label": "Uptime", "value": duration(udm.get("uptime", 0))},
             {"label": "WAN ↓", "value": mbit(wan.get("rx_bytes-r", 0)), "tone": "info", "spark": "wan_rx_bps"},
             {"label": "WAN ↑", "value": mbit(wan.get("tx_bytes-r", 0)), "spark": "wan_tx_bps"},
             {"label": "Clients", "value": clients, "spark": "clients", "delta": True}]
    ok = wan.get("status") == "ok"
    metrics = {"wan_rx_bps": wan.get("rx_bytes-r", 0), "wan_tx_bps": wan.get("tx_bytes-r", 0), "clients": clients}
    return card("udm", status="up" if ok else "degraded", reason="" if ok else f"WAN {wan.get('status', 'missing')}",
                stats=stats, interval=INTERVAL, metrics=metrics, **CARDS["udm"])


IPS_MODES = {"ips": ("Blocking", "good", "up", ""), "ipsInline": ("Blocking inline", "good", "up", ""),
             "ids": ("Detect only", "warn", "degraded", "IPS is not blocking"),
             "disabled": ("Off", "bad", "down", "IPS is off")}
RULES_STALE_S = 7 * 86400  # the router normally refreshes its rules daily


def ips_card(setting, devices, now):
    """Configured mode and rule freshness. It can't prove blocking works; only a test hit does that."""
    mode = setting.get("ips_mode")
    label, tone, status, reason = IPS_MODES.get(mode, ("Unknown", "warn", "unknown", "IPS mode not reported"))
    sig = next((d["ids_ips_signature"] for d in devices if d.get("ids_ips_signature")), {})
    stats = [{"label": "Mode", "value": label, "tone": tone}, {"label": "Rules", "value": sig.get("rule_count", "—")}]
    age = now - sig["update_time"] / 1000 if sig.get("update_time") else None
    stale = age is not None and age > RULES_STALE_S
    stats.append({"label": "Rules age", "value": "—" if age is None else duration(max(0, int(age))), "tone": "warn" if stale else "neutral"})
    if status == "up" and (age is None or stale or not sig.get("rule_count")):
        status, reason = "degraded", "IPS rules are old" if stale else "IPS rules not reported"
    return card("ips", status=status, reason=reason, stats=stats, interval=INTERVAL, **CARDS["ips"])


def wireguard_card(health):
    vpn = next((h for h in health if h["subsystem"] == "vpn"), None)
    if not vpn or "remote_user_num_active" not in vpn:
        return card("wireguard", status="unknown", reason="VPN server not reported", interval=INTERVAL, **CARDS["wireguard"])
    n = vpn["remote_user_num_active"]
    return card("wireguard", status="up", stats=[{"label": "Active", "value": n, "tone": "info" if n else "neutral"}],
                interval=INTERVAL, **CARDS["wireguard"])


def clients_card(stas, new_24h=None):
    rows = sorted(stas, key=lambda s: s.get("tx_bytes", 0) + s.get("rx_bytes", 0), reverse=True)[:50]
    table = {"columns": ["Name", "IP", "Link", "Down", "Up"],
             # UDM-side counters: tx = sent TO the client (its download), rx = its upload
             "rows": [[s.get("name") or s.get("hostname") or "—", s.get("ip") or "—",
                       "wired" if s.get("is_wired") else "wifi", size(s.get("tx_bytes", 0)), size(s.get("rx_bytes", 0))]
                      for s in rows]}
    wired = sum(1 for s in stas if s.get("is_wired"))
    stats = [{"label": "Wired", "value": wired}, {"label": "Wi-Fi", "value": len(stas) - wired},
             {"label": "New 24h", "value": "—" if new_24h is None else new_24h, "tone": "warn" if new_24h else "neutral"}]
    macs = {s["mac"]: s.get("name") or s.get("hostname") or "" for s in stas if s.get("mac")}
    return card("unifi_clients", status="up", stats=stats, table=table, interval=INTERVAL, client_macs=macs,
                **CARDS["unifi_clients"])


async def _part(env, path):
    data = await _get(env, path, optional=True)
    if not isinstance(data, list) or not all(isinstance(d, dict) for d in data):
        raise ValueError("not a list of objects")
    return data


async def _refresh_part(env, path):
    """403 is None for 600 s. A 401 or any other failure keeps the last good value and is retried after 60 s."""
    value, keep = _slow_cache.get(path, (0, None))[1], SLOW_RETRY_S
    try:
        value, keep = await _part(env, path), SLOW_TTL_S
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 403:
            value, keep = None, SLOW_TTL_S
    except Exception:  # optional data: whatever went wrong, the next refresh asks again
        pass
    finally:  # also when the limit cuts the request off
        _slow_cache[path] = (time.monotonic() + keep, value)


async def _refresh(env, paths):
    try:
        async with asyncio.timeout(SLOW_BUDGET_S):
            await asyncio.gather(*(_refresh_part(env, p) for p in paths))
    except TimeoutError:
        pass  # every unanswered part has set its own retry time


def _slow(env):
    """(users, networks, forwards) as last answered. They change rarely and never hold up the router cards:
    whatever is due is fetched by one background task, and shows from a later poll on."""
    global _slow_task
    if _slow_task is None or _slow_task.done():
        now = time.monotonic()
        due = [p for p in SLOW_PATHS if now >= _slow_cache.get(p, (0, None))[0]]
        if due:
            _slow_task = asyncio.create_task(_refresh(env, due))
    return tuple(_slow_cache.get(p, (0, None))[1] for p in SLOW_PATHS)


async def close():
    """Shutdown: stop a refresh that is still running, before its client closes."""
    if _slow_task and not _slow_task.done():
        _slow_task.cancel()
        await asyncio.gather(_slow_task, return_exceptions=True)


def topology_card(health, devices, stas, slow, now):
    try:
        return card("topology", status="up", interval=INTERVAL, topology=build(health, devices, stas, *slow, now),
                    **CARDS["topology"])
    except Exception as exc:  # odd router data must not take the other router cards down
        return card("topology", status="degraded", reason=f"Map data unreadable ({type(exc).__name__})",
                    interval=INTERVAL, **CARDS["topology"])


async def fetch(client, env):
    health = await _get(env, "/proxy/network/api/s/default/stat/health")
    devices = await _get(env, "/proxy/network/api/s/default/stat/device")
    stas = await _get(env, "/proxy/network/api/s/default/stat/sta")
    try:
        setting = (await _get(env, "/proxy/network/api/s/default/get/setting/ips"))[0]
    except (httpx.HTTPError, ValueError, KeyError, IndexError):  # must not take the other router cards down
        setting = {}
    slow = _slow(env)  # after the calls above: they are what logs the session in
    new_24h = await asyncio.to_thread(history.new_clients_since, HISTORY_DB, 86400)
    return [udm_card(health, devices), ips_card(setting, devices, time.time()), wireguard_card(health), clients_card(stas, new_24h),
            topology_card(health, devices, stas, slow, time.time())]
