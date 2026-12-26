import asyncio
import gc
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from backend.adapters import ids, unifi
from backend.adapters._http import LoginBackoff, LoginGate
from tests.helpers import by_id, mock_client, run, stat

ENV = {"UNIFI_USER": "u", "UNIFI_PASS": "p"}
HEALTH = {"data": [{"subsystem": "wan", "status": "ok", "rx_bytes-r": 51_500_000, "tx_bytes-r": 2_000_000},
                   {"subsystem": "lan", "num_user": 14}, {"subsystem": "wlan", "num_user": 24},
                   {"subsystem": "vpn", "remote_user_enabled": True, "remote_user_num_active": 1}]}
DEVICES = {"data": [{"type": "uap", "uptime": 5}, {"type": "udm", "uptime": 6 * 86400 + 3 * 3600}]}


def unifi_routes(health=HEALTH, login_status=200):
    return {("POST", "/api/auth/login"): (login_status, {}),
            ("GET", "/proxy/network/api/s/default/stat/health"): (200, health),
            ("GET", "/proxy/network/api/s/default/stat/device"): (200, DEVICES),
            ("GET", "/proxy/network/api/s/default/stat/sta"): (200, {"data": []})}


def setup(monkeypatch, routes, calls=None, gate=None):
    monkeypatch.setattr(unifi, "_client", mock_client(routes, calls))
    monkeypatch.setattr(unifi, "_gate", gate or LoginGate(cooldown=1800))
    monkeypatch.setattr(unifi, "_logged_in", False)
    monkeypatch.setattr(unifi, "_slow_cache", {})
    monkeypatch.setattr(unifi, "_slow_task", None)


def fetch_settled():
    """A poll, the background refresh it starts, then the poll that shows its answers."""
    async def scenario():
        await unifi.fetch(None, ENV)
        if unifi._slow_task:
            await unifi._slow_task
        return await unifi.fetch(None, ENV)
    return by_id(run(scenario()))


def test_unifi_cards(monkeypatch):
    setup(monkeypatch, unifi_routes())
    cards = by_id(run(unifi.fetch(None, ENV)))
    u = cards["udm"]
    assert (u["status"], stat(u, "Uptime"), stat(u, "WAN ↓"), stat(u, "WAN ↑"), stat(u, "Clients")) == \
           ("up", "6d 3h", "412 Mb/s", "16 Mb/s", 38)
    assert u["metrics"] == {"wan_rx_bps": 51_500_000, "wan_tx_bps": 2_000_000, "clients": 38}
    w = cards["wireguard"]
    assert (w["status"], stat(w, "Active")) == ("up", 1)


def test_unifi_wan_down(monkeypatch):
    health = {"data": [{"subsystem": "wan", "status": "error", "rx_bytes-r": 0, "tx_bytes-r": 0}]}
    setup(monkeypatch, unifi_routes(health))
    cards = by_id(run(unifi.fetch(None, ENV)))
    assert (cards["udm"]["status"], cards["udm"]["reason"]) == ("degraded", "WAN error")
    assert (cards["wireguard"]["status"], cards["wireguard"]["reason"]) == ("unknown", "VPN server not reported")


def test_unifi_no_relogin_during_cooldown(monkeypatch):
    calls = []
    setup(monkeypatch, unifi_routes(login_status=401), calls)
    with pytest.raises(Exception) as first:
        run(unifi.fetch(None, ENV))
    assert type(first.value).__name__ == "LoginFailed"
    with pytest.raises(LoginBackoff):
        run(unifi.fetch(None, ENV))
    assert calls.count(("POST", "/api/auth/login")) == 1


def test_unifi_data_401_after_fresh_login_backs_off(monkeypatch):
    # Existing session (_logged_in True, like the live container) + health endpoint stuck on 401
    # even after a successful relogin: must not retry a login every poll (UniFi OS lockout risk).
    calls = []
    routes = unifi_routes()
    routes[("GET", "/proxy/network/api/s/default/stat/health")] = (401, {})
    setup(monkeypatch, routes, calls)
    monkeypatch.setattr(unifi, "_logged_in", True)
    with pytest.raises(Exception):
        run(unifi.fetch(None, ENV))
    with pytest.raises(LoginBackoff):
        run(unifi.fetch(None, ENV))
    assert calls.count(("POST", "/api/auth/login")) == 1


def test_ids_summarize():
    now = int(time.time() * 1000)
    lines = [json.dumps({"time": now - 3600_000, "action": "allowed", "risk": "medium", "ips": {"signature": "A"}}),
             json.dumps({"time": now - 7200_000, "action": "blocked", "risk": "high", "ips": {"signature": "B"}}),
             json.dumps({"time": now - 30 * 3600_000, "action": "blocked", "risk": "high", "ips": {"signature": "C"}}),
             "not json"]
    assert ids.summarize(lines, now) == {"events": 2, "blocked": 1, "high": 1}


def test_ids_card(tmp_path, monkeypatch):
    now = int(time.time() * 1000)
    (tmp_path / "ips-2026-08.jsonl").write_text(json.dumps({"time": now - 1000, "action": "allowed", "risk": "low", "ips": {}}) + "\n")
    (tmp_path / "ips-2026-09.jsonl").write_text(json.dumps({"time": now - 2000, "action": "blocked", "risk": "high", "ips": {}}) + "\n")
    monkeypatch.setattr(ids, "ARCHIVE", tmp_path)
    c = run(ids.fetch(None, {}))[0]
    assert (stat(c, "Events"), stat(c, "Blocked"), stat(c, "High")) == (2, 1, 1)


def test_ids_missing_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(ids, "ARCHIVE", tmp_path)
    c = run(ids.fetch(None, {}))[0]
    assert (c["status"], c["reason"]) == ("degraded", "no IDS archive")


def test_clients_card_macs_and_new_24h(monkeypatch, tmp_path):
    from backend import history
    path = tmp_path / "h.db"
    con = history.connect(path)
    history.note_clients(con, {"aa": "Mac"}, now=1)
    history.note_clients(con, {"bb": "Printer"})
    con.close()
    monkeypatch.setattr(unifi, "HISTORY_DB", path)
    stas = [{"mac": "aa", "name": "Mac", "is_wired": False}, {"mac": "bb", "hostname": "Printer", "is_wired": True},
            {"name": "no-mac"}]
    routes = unifi_routes()
    routes[("GET", "/proxy/network/api/s/default/stat/sta")] = (200, {"data": stas})
    setup(monkeypatch, routes)
    c = by_id(run(unifi.fetch(None, ENV)))["unifi_clients"]
    assert c["client_macs"] == {"aa": "Mac", "bb": "Printer"}
    assert stat(c, "New 24h") == 1


def ips_fetch(monkeypatch, mode="ips", age_days=1, status=200):
    sig = {"rule_count": 23837, "update_time": (time.time() - age_days * 86400 - 60) * 1000}
    routes = unifi_routes()
    routes[("GET", "/proxy/network/api/s/default/stat/device")] = (200, {"data": [{"type": "udm", "uptime": 5, "ids_ips_signature": sig}]})
    routes[("GET", "/proxy/network/api/s/default/get/setting/ips")] = (status, {"data": [{"key": "ips", "ips_mode": mode}]})
    setup(monkeypatch, routes)
    return by_id(run(unifi.fetch(None, ENV)))


@pytest.mark.parametrize("mode,age,label,status,reason", [
    ("ips", 1, "Blocking", "up", ""), ("ids", 1, "Detect only", "degraded", "IPS is not blocking"),
    ("disabled", 1, "Off", "down", "IPS is off"), ("new-mode", 1, "Unknown", "unknown", "IPS mode not reported"),
    ("ips", 8, "Blocking", "degraded", "IPS rules are old")])
def test_ips_card(monkeypatch, mode, age, label, status, reason):
    c = ips_fetch(monkeypatch, mode, age)["ips"]
    assert (stat(c, "Mode"), stat(c, "Rules"), c["status"], c["reason"]) == (label, 23837, status, reason)


def test_ips_setting_failure_keeps_other_cards(monkeypatch):
    cards = ips_fetch(monkeypatch, status=500)
    assert (cards["ips"]["status"], cards["udm"]["status"]) == ("unknown", "up")


SLOW = "/proxy/network/api/s/default/rest/"


def slow_routes(user=200):
    routes = unifi_routes()
    routes[("GET", SLOW + "user")] = (user, {"data": []})
    routes[("GET", SLOW + "networkconf")] = (200, {"data": []})
    routes[("GET", SLOW + "portforward")] = (200, {"data": []})
    return routes


@pytest.mark.parametrize("status", [401, 403])
def test_topology_card_survives_refused_calls(monkeypatch, status):
    calls, gate = [], LoginGate(cooldown=1800)
    setup(monkeypatch, slow_routes(user=status), calls, gate)
    cards = fetch_settled()
    t = cards["topology"]["topology"]
    assert cards["topology"]["status"] == "up" and t["offline"] is None
    assert (t["networks"], t["forwards"]) == ([], [])
    assert cards["udm"]["status"] == "up"
    assert calls.count(("POST", "/api/auth/login")) == 1 and gate.until == 0   # no relogin, gate not tripped


def test_slow_router_calls_are_cached(monkeypatch):           # two fetches in a row
    calls = []
    setup(monkeypatch, slow_routes(user=403), calls)
    clock = clock_at(monkeypatch)
    fetch_settled()
    fetch_settled()
    assert calls.count(("GET", SLOW + "user")) == 1
    clock[0] += 601
    fetch_settled()
    assert calls.count(("GET", SLOW + "user")) == 2


def clock_at(monkeypatch, start=1000.0):
    clock = [start]  # only unifi's view of time: asyncio's timers use the real monotonic clock
    monkeypatch.setattr(unifi, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
    return clock


USER = [{"mac": "u1", "name": "Watch", "last_seen": int(time.time()) - 60, "last_ip": "192.0.2.9"}]


@pytest.mark.parametrize("status,body", [
    (500, {}), (206, {"data": []}), (404, {}), (200, "not json"), (200, {}), (200, []), (200, {"data": None}),
    (200, {"data": {"a": 1}}), (200, {"data": ["not a dict"]})])
def test_failed_slow_part_keeps_last_good_and_retries_after_60s(monkeypatch, status, body):
    calls, routes = [], slow_routes()
    routes[("GET", SLOW + "user")] = (200, {"data": USER})
    setup(monkeypatch, routes, calls)
    clock = clock_at(monkeypatch)

    def topology():
        card = fetch_settled()["topology"]
        assert card["status"] == "up"
        return card["topology"]

    assert [o["name"] for o in topology()["offline"]] == ["Watch"]
    routes[("GET", SLOW + "user")] = (status, body)
    clock[0] += 601
    t = topology()
    assert [o["name"] for o in t["offline"]] == ["Watch"] and t["networks"] == [] and t["radios"] == []
    clock[0] += 59
    topology()
    assert calls.count(("GET", SLOW + "user")) == 2
    clock[0] += 2
    topology()
    assert calls.count(("GET", SLOW + "user")) == 3
    assert calls.count(("GET", SLOW + "networkconf")) == 2   # per part: the good ones keep their 600 s


def test_failed_slow_part_without_last_good_is_none(monkeypatch):
    routes = slow_routes(user=500)
    setup(monkeypatch, routes)
    t = fetch_settled()["topology"]["topology"]
    assert (t["offline"], t["networks"], t["forwards"]) == (None, [], [])


def test_refusal_drops_last_good(monkeypatch):
    routes = slow_routes()
    setup(monkeypatch, routes)
    clock = clock_at(monkeypatch)
    fetch_settled()
    routes[("GET", SLOW + "user")] = (403, {})
    clock[0] += 601
    assert fetch_settled()["topology"]["topology"]["offline"] is None


def hanging(monkeypatch, routes, calls):
    """A router whose slow paths in the returned set never answer."""
    hang = set()

    async def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path in hang:
            await asyncio.sleep(30)
        status, body = routes.get((request.method, request.url.path), (404, {}))
        return httpx.Response(status, json=body)

    setup(monkeypatch, routes)
    monkeypatch.setattr(unifi, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test"))
    return hang


def test_a_hanging_refresh_delays_nothing_runs_once_ends_and_is_retried(monkeypatch):
    assert unifi.SLOW_BUDGET_S == 20
    routes, calls = slow_routes(), []
    routes[("GET", SLOW + "user")] = (200, {"data": USER})
    hang = hanging(monkeypatch, routes, calls)
    hang.add(SLOW + "user")
    monkeypatch.setattr(unifi, "SLOW_BUDGET_S", 0.2)
    clock = clock_at(monkeypatch)

    async def poll():
        return by_id(await asyncio.wait_for(unifi.fetch(None, ENV), 0.1))   # under the limit: never waited for

    async def scenario():
        first = await poll()
        task = unifi._slow_task
        await asyncio.sleep(0.02)
        clock[0] += 10_000                          # however old it looks, no second one while it is alive
        second = await poll()
        assert unifi._slow_task is task and not task.done()
        assert calls.count(("GET", SLOW + "user")) == 1
        await asyncio.wait_for(task, 1)             # it ends by itself
        assert first["topology"]["topology"]["offline"] is None and len(second) == 5
        assert second["topology"]["topology"]["networks"] == []   # the answered parts are kept
        hang.clear()
        clock[0] += 59
        await poll()
        await unifi._slow_task
        assert calls.count(("GET", SLOW + "user")) == 1   # not yet due
        clock[0] += 2
        await poll()
        await unifi._slow_task
        assert calls.count(("GET", SLOW + "user")) == 2
        assert [o["name"] for o in (await poll())["topology"]["topology"]["offline"]] == ["Watch"]

    run(scenario())


def test_401_keeps_last_good_and_retries_after_60s(monkeypatch):
    calls, routes, gate = [], slow_routes(), LoginGate(cooldown=1800)
    routes[("GET", SLOW + "user")] = (200, {"data": USER})
    setup(monkeypatch, routes, calls, gate)
    clock = clock_at(monkeypatch)
    fetch_settled()
    routes[("GET", SLOW + "user")] = (401, {})
    clock[0] += 601
    assert [o["name"] for o in fetch_settled()["topology"]["topology"]["offline"]] == ["Watch"]
    clock[0] += 61
    fetch_settled()
    assert calls.count(("GET", SLOW + "user")) == 3
    assert calls.count(("POST", "/api/auth/login")) == 1 and gate.until == 0


def test_refresh_does_not_wait_for_a_request_that_ignores_cancellation(monkeypatch):
    async def get(env, path, optional=False):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            await asyncio.sleep(0.2)
            raise ValueError("late failure")   # must be retrieved, or asyncio logs it

    setup(monkeypatch, slow_routes())
    monkeypatch.setattr(unifi, "_get", get)
    monkeypatch.setattr(unifi, "SLOW_BUDGET_S", 0.05)
    logged = []

    async def scenario():
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda loop, context: logged.append(context["message"]))
        parts = unifi._slow(ENV)
        await asyncio.wait_for(unifi._slow_task, 1)
        gc.collect()
        return parts

    assert run(scenario()) == (None, None, None) and logged == []


def test_close_cancels_a_running_refresh(monkeypatch):
    routes, calls = slow_routes(), []
    hang = hanging(monkeypatch, routes, calls)
    hang.update(SLOW + p for p in ("user", "networkconf", "portforward"))
    logged = []

    async def scenario():
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: logged.append(context["message"]))
        await unifi.fetch(None, ENV)
        await asyncio.sleep(0.02)
        task = unifi._slow_task
        await asyncio.wait_for(unifi.close(), 1)
        gc.collect()
        assert task.cancelled()
        await unifi.close()                       # safe to call twice

    run(scenario())
    assert logged == []


def test_unreadable_map_does_not_take_router_cards_down(monkeypatch):
    setup(monkeypatch, slow_routes())
    monkeypatch.setattr(unifi, "build", lambda *a: {}["x"])
    cards = by_id(run(unifi.fetch(None, ENV)))
    assert (cards["topology"]["status"], cards["topology"]["reason"]) == ("degraded", "Map data unreadable (KeyError)")
    assert cards["udm"]["status"] == "up"


def test_ids_feed_names_device_and_destination():
    e = {"action": "blocked", "ips": {"signature": "SIG"}, "source": {"client_name": "homesrv"}, "destination": {"domains": ["example.com"]}}
    assert ids.feed([json.dumps(e)])[0]["text"] == "SIG · blocked · homesrv → example.com"
