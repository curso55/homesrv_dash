import json
import time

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


def test_ids_feed_names_device_and_destination():
    e = {"action": "blocked", "ips": {"signature": "SIG"}, "source": {"client_name": "homesrv"}, "destination": {"domains": ["example.com"]}}
    assert ids.feed([json.dumps(e)])[0]["text"] == "SIG · blocked · homesrv → example.com"
