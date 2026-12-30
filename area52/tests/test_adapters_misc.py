import pytest

from backend.adapters import books, pihole, uptime_kuma
from backend.adapters._http import LoginBackoff, LoginFailed, LoginGate
from tests.helpers import by_id, mock_client, run, stat

ENV = {"LAZYLIBRARIAN_KEY": "k", "MYLAR3_KEY": "k", "UPTIME_KUMA_KEY": "k", "PIHOLE_PASSWORD": "p"}


def test_count_items_shapes():
    assert books.count_items([1, 2, 3]) == 3
    assert books.count_items({"data": [1, 2]}) == 2
    assert books.count_items({"success": True, "data": {"issues": [1, 2, 3, 4]}}) == 4
    assert books.count_items({}) == 0


def test_lazylibrarian(monkeypatch):
    monkeypatch.setitem(books.BASES, "lazylibrarian", "http://test")
    c = run(books.lazylibrarian.fetch(mock_client({("GET", "/api"): (200, [{}, {}, {}, {}])}), ENV))[0]
    assert (c["id"], stat(c, "Wanted")) == ("lazylibrarian", 4)


def test_suwayomi_up(monkeypatch):
    monkeypatch.setitem(books.BASES, "suwayomi", "http://test")
    client = mock_client({("GET", "/"): (200, {})})
    c = run(books.suwayomi.fetch(client, ENV))[0]
    assert (c["id"], c["status"]) == ("suwayomi", "up")


def test_suwayomi_down(monkeypatch):
    monkeypatch.setitem(books.BASES, "suwayomi", "http://test")
    client = mock_client({("GET", "/"): (503, {})})
    c = run(books.suwayomi.fetch(client, ENV))[0]
    assert (c["status"], c["reason"]) == ("down", "HTTP 503")


METRICS = '''# HELP monitor_status Monitor Status (1 = UP, 0= DOWN, 2= PENDING, 3= MAINTENANCE)
monitor_status{monitor_name="Sonarr",monitor_type="http",monitor_url="https://sonarr.area52.lan",monitor_hostname="null",monitor_port="null"} 1
monitor_status{monitor_name="iVentoy",monitor_type="http",monitor_url="x",monitor_hostname="null",monitor_port="null"} 0
monitor_status{monitor_name="Paused one",monitor_type="http",monitor_url="x",monitor_hostname="null",monitor_port="null"} 3
monitor_response_time{monitor_name="Sonarr"} 12
'''


def test_parse_metrics():
    assert uptime_kuma.parse_metrics(METRICS) == {"Sonarr": 1, "iVentoy": 0, "Paused one": 3}


def test_uptime_kuma_card(monkeypatch):
    monkeypatch.setattr(uptime_kuma, "BASE", "http://test")
    c = run(uptime_kuma.fetch(mock_client({("GET", "/metrics"): (200, METRICS)}), ENV))[0]
    assert (stat(c, "Up"), stat(c, "Down"), stat(c, "Total")) == (1, 1, 3)
    assert (c["status"], c["reason"]) == ("degraded", "down: iVentoy")


def pihole_routes(auth_status=200, summary_status=200):
    return {("POST", "/api/auth"): (auth_status, {"session": {"valid": auth_status == 200, "sid": "s"}}),
            ("GET", "/api/stats/summary"): (summary_status, {"queries": {"total": 48213, "percent_blocked": 18.4}}),
            ("GET", "/api/dns/blocking"): (200, {"blocking": "enabled"}),
            ("GET", "/api/stats/top_domains"): (200, {"domains": []}),
            ("GET", "/api/stats/top_clients"): (200, {"clients": []})}


def test_pihole(monkeypatch):
    monkeypatch.setattr(pihole, "BASE", "http://test/api")
    monkeypatch.setattr(pihole, "_gate", LoginGate())
    monkeypatch.setattr(pihole, "_sid", None)
    c = run(pihole.fetch(mock_client(pihole_routes()), ENV))[0]
    assert (c["status"], stat(c, "Queries"), stat(c, "Blocked")) == ("up", 48213, "18%")


def test_pihole_blocking_disabled(monkeypatch):
    monkeypatch.setattr(pihole, "BASE", "http://test/api")
    monkeypatch.setattr(pihole, "_gate", LoginGate())
    monkeypatch.setattr(pihole, "_sid", None)
    routes = pihole_routes()
    routes[("GET", "/api/dns/blocking")] = (200, {"blocking": "disabled"})
    c = run(pihole.fetch(mock_client(routes), ENV))[0]
    assert (c["status"], c["reason"]) == ("degraded", "blocking disabled")


def test_pihole_bad_password_backs_off(monkeypatch):
    calls = []
    monkeypatch.setattr(pihole, "BASE", "http://test/api")
    monkeypatch.setattr(pihole, "_gate", LoginGate(cooldown=900))
    monkeypatch.setattr(pihole, "_sid", None)
    client = mock_client(pihole_routes(auth_status=401), calls)
    with pytest.raises(Exception):
        run(pihole.fetch(client, ENV))
    with pytest.raises(LoginBackoff):
        run(pihole.fetch(client, ENV))
    assert calls.count(("POST", "/api/auth")) == 1


@pytest.mark.parametrize("answer", ["<html>starting</html>", [], "null", {}, {"session": None}, {"session": "x"},
                                    {"session": {"valid": True}}, {"session": {"valid": True, "sid": None}},
                                    {"session": {"valid": True, "sid": 123}}, {"session": {"valid": True, "sid": "é"}},
                                    {"session": {"valid": True, "sid": "a\n"}}])
def test_pihole_malformed_login_answer_backs_off(monkeypatch, answer):
    calls = []
    monkeypatch.setattr(pihole, "BASE", "http://test/api")
    monkeypatch.setattr(pihole, "_gate", LoginGate(cooldown=900))
    monkeypatch.setattr(pihole, "_sid", None)
    client = mock_client(pihole_routes() | {("POST", "/api/auth"): (200, answer)}, calls)
    with pytest.raises(LoginFailed):
        run(pihole.fetch(client, ENV))
    with pytest.raises(LoginBackoff):
        run(pihole.fetch(client, ENV))
    assert calls == [("POST", "/api/auth")]


def test_pihole_data_401_after_fresh_login_backs_off(monkeypatch):
    # Stale session (existing sid) + data endpoint stuck on 401 even after a successful relogin:
    # must not retry a login on every poll (storm risk), so the second fetch should hit the gate.
    calls = []
    monkeypatch.setattr(pihole, "BASE", "http://test/api")
    monkeypatch.setattr(pihole, "_gate", LoginGate(cooldown=900))
    monkeypatch.setattr(pihole, "_sid", "stale-sid")
    routes = pihole_routes()
    routes[("GET", "/api/stats/summary")] = (401, {})
    client = mock_client(routes, calls)
    with pytest.raises(Exception):
        run(pihole.fetch(client, ENV))
    with pytest.raises(LoginBackoff):
        run(pihole.fetch(client, ENV))
    assert calls.count(("POST", "/api/auth")) == 1


KUMA2 = '''monitor_cert_days_remaining{monitor_name="AREA52",monitor_type="keyword",monitor_url="u"} 0
monitor_cert_is_valid{monitor_name="AREA52",monitor_type="keyword",monitor_url="u"} 1
monitor_response_time{monitor_name="AREA52",monitor_type="keyword",monitor_url="u"} 20
monitor_response_time{monitor_name="WAN",monitor_type="ping",monitor_url="u"} 20.6
monitor_status{monitor_name="AREA52",monitor_type="keyword",monitor_url="u"} 1
monitor_status{monitor_name="WAN",monitor_type="ping",monitor_url="u"} 0
'''


def test_parse_all():
    m = uptime_kuma.parse_all(KUMA2)
    assert m["WAN"] == {"response_time": 20.6, "status": 0}
    assert m["AREA52"]["cert_days_remaining"] == 0 and m["AREA52"]["cert_is_valid"] == 1


def test_internal_cert_zero_days_is_not_degraded():
    c = uptime_kuma.monitors_card(uptime_kuma.parse_all(KUMA2))
    assert c["status"] == "up"  # cert days 0 (tls internal) and a down monitor don't degrade this card
    assert c["table"]["rows"][0] == ["AREA52", "up", 20, "—"]
    assert c["wide"] is False


def test_untrusted_internal_cert_does_not_degrade():
    # Live Kuma reports cert_is_valid 0 for tls-internal sites (it doesn't trust Caddy's local CA), so certs
    # never degrade this card; down monitors already degrade the uptime_kuma summary card.
    bad = KUMA2.replace('monitor_cert_is_valid{monitor_name="AREA52",monitor_type="keyword",monitor_url="u"} 1',
                        'monitor_cert_is_valid{monitor_name="AREA52",monitor_type="keyword",monitor_url="u"} 0')
    c = uptime_kuma.monitors_card(uptime_kuma.parse_all(bad))
    assert (c["status"], c["reason"]) == ("up", "")
    assert c["table"]["rows"][0][3] == "—"


def test_kuma_fetch_returns_both_cards(monkeypatch):
    monkeypatch.setattr(uptime_kuma, "BASE", "http://test")
    cards = by_id(run(uptime_kuma.fetch(mock_client({("GET", "/metrics"): (200, KUMA2)}), ENV)))
    assert set(cards) == {"uptime_kuma", "kuma_monitors"}
