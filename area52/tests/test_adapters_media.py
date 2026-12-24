from types import SimpleNamespace

import httpx
import pytest

from backend.adapters import arr, jellyfin, jellyseerr, qbittorrent
from backend.adapters._http import LoginBackoff, LoginFailed, LoginGate, MissingConfig
from tests.helpers import by_id, mock_client, run, stat

ENV = {"SONARR_KEY": "k", "RADARR_KEY": "k", "PROWLARR_KEY": "k", "JELLYSEERR_KEY": "k",
       "QBIT_USER": "u", "QBIT_PASS": "p", "JELLYFIN_KEY": "k"}


def test_sonarr(monkeypatch):
    monkeypatch.setitem(arr.BASES, "sonarr", "http://test/api/v3")
    client = mock_client({("GET", "/api/v3/series"): (200, [{}] * 142),
                          ("GET", "/api/v3/queue"): (200, {"totalRecords": 2}),
                          ("GET", "/api/v3/wanted/missing"): (200, {"totalRecords": 3})})
    c = run(arr.sonarr.fetch(client, ENV))[0]
    assert (c["id"], c["status"], stat(c, "Series"), stat(c, "Queue"), stat(c, "Missing")) == ("sonarr", "up", 142, 2, 3)


def test_radarr_missing_key():
    with pytest.raises(MissingConfig):
        run(arr.radarr.fetch(mock_client({}), {}))


def test_prowlarr_failing(monkeypatch):
    monkeypatch.setitem(arr.BASES, "prowlarr", "http://test/api/v1")
    client = mock_client({("GET", "/api/v1/indexer"): (200, [{"enable": True}, {"enable": True}, {"enable": False}]),
                          ("GET", "/api/v1/indexerstatus"): (200, [{"indexerId": 1}])})
    clock = [1000.0]
    monkeypatch.setattr(arr, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(arr, "_failing_since", None)
    c = run(arr.prowlarr.fetch(client, ENV))[0]
    assert (stat(c, "Indexers"), stat(c, "Failing")) == (2, 1)
    assert (c["status"], c["reason"]) == ("up", "")  # visible in the stats, not an alarm yet
    clock[0] += arr.FAILING_GRACE_S
    c = run(arr.prowlarr.fetch(client, ENV))[0]
    assert (c["status"], c["reason"]) == ("degraded", "1 indexer failing")


def test_prowlarr_recovery_restarts_grace(monkeypatch):
    monkeypatch.setitem(arr.BASES, "prowlarr", "http://test/api/v1")
    monkeypatch.setattr(arr, "_failing_since", 0.0)
    client = mock_client({("GET", "/api/v1/indexer"): (200, [{"enable": True}]),
                          ("GET", "/api/v1/indexerstatus"): (200, [])})
    assert run(arr.prowlarr.fetch(client, ENV))[0]["status"] == "up"
    assert arr._failing_since is None


def test_prowlarr_all_failing_skips_grace(monkeypatch):
    monkeypatch.setitem(arr.BASES, "prowlarr", "http://test/api/v1")
    monkeypatch.setattr(arr, "_failing_since", None)
    client = mock_client({("GET", "/api/v1/indexer"): (200, [{"enable": True}, {"enable": True}]),
                          ("GET", "/api/v1/indexerstatus"): (200, [{"indexerId": 1}, {"indexerId": 2}])})
    c = run(arr.prowlarr.fetch(client, ENV))[0]
    assert (c["status"], c["reason"]) == ("degraded", "2 indexers failing")


def test_jellyseerr(monkeypatch):
    monkeypatch.setattr(jellyseerr, "BASE", "http://test")
    monkeypatch.setattr(jellyseerr, "_titles", {})
    client = mock_client({("GET", "/api/v1/request/count"): (200, {"pending": 1, "approved": 27, "available": 300}),
                          ("GET", "/api/v1/request"): (200, {"results": []})})
    c = by_id(run(jellyseerr.fetch(client, ENV)))["jellyseerr"]
    assert (stat(c, "Pending"), stat(c, "Approved"), stat(c, "Available")) == (1, 27, 300)


def qbit_routes(status="connected", login_body="Ok."):
    return {("POST", "/api/v2/auth/login"): (200, login_body),
            ("GET", "/api/v2/transfer/info"): (200, {"dl_info_speed": 12_400_000, "up_info_speed": 1_100_000,
                                                     "connection_status": status}),
            ("GET", "/api/v2/torrents/info"): (200, [{"name": "a", "progress": 0.5, "eta": 60, "dlspeed": 0},
                                                     {"name": "b", "progress": 0.2, "eta": 120, "dlspeed": 0}])}


def test_qbit_connected(monkeypatch):
    monkeypatch.setattr(qbittorrent, "_client", mock_client(qbit_routes()))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate())
    c = run(qbittorrent.fetch(None, ENV))[0]
    assert (c["status"], stat(c, "↓"), stat(c, "↑"), stat(c, "Active"), stat(c, "Net")) == \
           ("up", "12.4 MB/s", "1.1 MB/s", 2, "connected")


def test_qbit_disconnected_is_degraded(monkeypatch):
    monkeypatch.setattr(qbittorrent, "_client", mock_client(qbit_routes("disconnected")))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate())
    c = run(qbittorrent.fetch(None, ENV))[0]
    assert (c["status"], c["reason"]) == ("degraded", "no connectivity (VPN down?)")


def test_qbit_logs_in_on_403(monkeypatch):
    calls, state = [], {"authed": False}

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/v2/auth/login":
            state["authed"] = True
            return httpx.Response(200, text="Ok.", headers={"set-cookie": "SID=abc; Path=/"})
        if not state["authed"]:
            return httpx.Response(403, text="Forbidden")
        if request.url.path == "/api/v2/transfer/info":
            return httpx.Response(200, json={"dl_info_speed": 0, "up_info_speed": 0, "connection_status": "connected"})
        return httpx.Response(200, json=[])
    monkeypatch.setattr(qbittorrent, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test"))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate())
    c = run(qbittorrent.fetch(None, ENV))[0]
    assert c["status"] == "up"
    assert calls.count(("POST", "/api/v2/auth/login")) == 1


def test_qbit_login_204_empty_body_with_cookie_is_success(monkeypatch):
    # Real qBittorrent: successful login is 204 + empty body + Set-Cookie QBT_SID_<port>, not "Ok.".
    def handler(request):
        return httpx.Response(204, headers={"set-cookie": "QBT_SID_8090=x; Path=/"})
    monkeypatch.setattr(qbittorrent, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test"))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate())
    run(qbittorrent._login(ENV))
    qbittorrent._gate.check()  # would raise LoginBackoff if _gate.failed() had fired instead of _gate.ok()


def test_qbit_login_200_ok_with_sid_cookie_is_success(monkeypatch):
    def handler(request):
        return httpx.Response(200, text="Ok.", headers={"set-cookie": "SID=abc; Path=/"})
    monkeypatch.setattr(qbittorrent, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test"))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate())
    run(qbittorrent._login(ENV))
    qbittorrent._gate.check()


def test_qbit_login_fails_body_no_cookie_raises(monkeypatch):
    def handler(request):
        return httpx.Response(200, text="Fails.")
    monkeypatch.setattr(qbittorrent, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test"))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate())
    with pytest.raises(LoginFailed):
        run(qbittorrent._login(ENV))


def test_qbit_no_relogin_during_cooldown(monkeypatch):
    calls = []
    routes = qbit_routes(login_body="Fails.")
    routes[("GET", "/api/v2/transfer/info")] = (403, "Forbidden")
    monkeypatch.setattr(qbittorrent, "_client", mock_client(routes, calls))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate(cooldown=900))
    with pytest.raises(Exception) as first:
        run(qbittorrent.fetch(None, ENV))
    assert type(first.value).__name__ == "LoginFailed"
    with pytest.raises(LoginBackoff):
        run(qbittorrent.fetch(None, ENV))
    assert calls.count(("POST", "/api/v2/auth/login")) == 1


def test_jellyfin(monkeypatch):
    monkeypatch.setattr(jellyfin, "BASE", "http://test")
    client = mock_client({("GET", "/Items/Counts"): (200, {"MovieCount": 611, "SeriesCount": 142, "EpisodeCount": 9000}),
                          ("GET", "/Sessions"): (200, [{"NowPlayingItem": {}}, {}]),
                          ("GET", "/Items"): (200, {"Items": []})})
    c = by_id(run(jellyfin.fetch(client, ENV)))["jellyfin"]
    assert (stat(c, "Movies"), stat(c, "Series"), stat(c, "Streams")) == (611, 142, 1)


def test_qbit_still_403_after_login_trips_gate(monkeypatch):
    # login succeeds but the API still refuses: must not log in again every 10s poll (session churn)
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/v2/auth/login":
            return httpx.Response(200, text="Ok.", headers={"set-cookie": "SID=abc; Path=/"})
        return httpx.Response(403, text="Forbidden")
    monkeypatch.setattr(qbittorrent, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test"))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate(cooldown=900))
    with pytest.raises(httpx.HTTPStatusError):
        run(qbittorrent.fetch(None, ENV))
    with pytest.raises(LoginBackoff):
        run(qbittorrent.fetch(None, ENV))
    assert calls.count(("POST", "/api/v2/auth/login")) == 1
