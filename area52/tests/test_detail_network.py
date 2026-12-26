import json
import time

from backend.adapters import ids, myspeed, pihole, unifi
from backend.adapters._http import LoginGate
from tests.helpers import by_id, mock_client, run, stat

STAS = {"data": [
    {"hostname": "homesrv", "ip": "192.0.2.245", "is_wired": True, "rx_bytes": 1_000_000, "tx_bytes": 31_200_000_000},
    {"name": "<img src=x onerror=alert(1)>", "ip": "192.0.2.77", "is_wired": False, "rx_bytes": 5, "tx_bytes": 12_000_000},
    {"is_wired": False, "rx_bytes": 0, "tx_bytes": 0},
]}
HEALTH = {"data": [{"subsystem": "wan", "status": "ok", "rx_bytes-r": 1, "tx_bytes-r": 1}]}
DEVICES = {"data": [{"type": "udm", "uptime": 5}]}


def test_unifi_clients(monkeypatch):
    routes = {("POST", "/api/auth/login"): (200, {}),
              ("GET", "/proxy/network/api/s/default/stat/health"): (200, HEALTH),
              ("GET", "/proxy/network/api/s/default/stat/device"): (200, DEVICES),
              ("GET", "/proxy/network/api/s/default/stat/sta"): (200, STAS)}
    monkeypatch.setattr(unifi, "_client", mock_client(routes))
    monkeypatch.setattr(unifi, "_gate", LoginGate(cooldown=1800))
    monkeypatch.setattr(unifi, "_logged_in", False)
    monkeypatch.setattr(unifi, "_slow_cache", {})
    c = by_id(run(unifi.fetch(None, {"UNIFI_USER": "u", "UNIFI_PASS": "p"})))["unifi_clients"]
    assert c["table"]["columns"] == ["Name", "IP", "Link", "Down", "Up"]
    assert c["table"]["rows"][0] == ["homesrv", "192.0.2.245", "wired", "31.2 GB", "1.0 MB"]
    assert c["table"]["rows"][1][0] == "<img src=x onerror=alert(1)>"  # data, rendered as text by the frontend
    assert c["table"]["rows"][2][:2] == ["—", "—"]
    assert (stat(c, "Wired"), stat(c, "Wi-Fi")) == (1, 2)


def test_pihole_top_cards(monkeypatch):
    monkeypatch.setattr(pihole, "BASE", "http://test/api")
    monkeypatch.setattr(pihole, "_gate", LoginGate())
    monkeypatch.setattr(pihole, "_sid", None)
    routes = {("POST", "/api/auth"): (200, {"session": {"valid": True, "sid": "s"}}),
              ("GET", "/api/stats/summary"): (200, {"queries": {"total": 10, "percent_blocked": 5.0}}),
              ("GET", "/api/dns/blocking"): (200, {"blocking": "enabled"}),
              ("GET", "/api/stats/top_domains"): (200, {"domains": [{"domain": "ads.example", "count": 99}]}),
              ("GET", "/api/stats/top_clients"): (200, {"clients": [{"name": "tv", "ip": "192.0.2.50", "count": 7}]})}
    cards = by_id(run(pihole.fetch(mock_client(routes), {"PIHOLE_PASSWORD": "p"})))
    assert cards["pihole_blocked"]["table"]["rows"] == [["ads.example", 99]]
    assert cards["pihole_clients"]["table"]["rows"] == [["tv", "192.0.2.50", 7]]
    assert cards["pihole"]["status"] == "up"


def test_ids_feed(tmp_path, monkeypatch):
    now = int(time.time() * 1000)
    lines = [json.dumps({"time": now - i * 1000, "action": "allowed", "risk": r, "ips": {"signature": f"SIG {i}"}})
             for i, r in enumerate(["high", "medium", "low"])]
    (tmp_path / "ips-2026-09.jsonl").write_text("\n".join(lines + ["garbage"]) + "\n")
    monkeypatch.setattr(ids, "ARCHIVE", tmp_path)
    f = by_id(run(ids.fetch(None, {})))["ids_feed"]
    assert [e["text"] for e in f["feed"]] == ["SIG 0 · allowed", "SIG 1 · allowed", "SIG 2 · allowed"]
    assert [e.get("tone") for e in f["feed"]] == ["bad", "warn", "neutral"]
    assert f["feed"][0]["time"].endswith("Z")


def test_ids_feed_missing_time_is_blank(tmp_path, monkeypatch):
    lines = [json.dumps({"action": "allowed", "risk": "low", "ips": {"signature": "SIG"}})]
    (tmp_path / "ips-2026-09.jsonl").write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(ids, "ARCHIVE", tmp_path)
    f = by_id(run(ids.fetch(None, {})))["ids_feed"]
    assert f["feed"][0]["time"] == ""


def test_ids_survives_non_utf8_byte(tmp_path, monkeypatch):
    now = int(time.time() * 1000)
    line = json.dumps({"time": now, "action": "allowed", "risk": "low", "ips": {"signature": "SIG"}})
    (tmp_path / "ips-2026-09.jsonl").write_bytes(b"\xff\n" + (line + "\n").encode())
    monkeypatch.setattr(ids, "ARCHIVE", tmp_path)
    cards = by_id(run(ids.fetch(None, {})))
    assert cards["ids"]["status"] == "up"
    assert len(cards["ids_feed"]["feed"]) == 1


def test_speed_graph(monkeypatch):
    monkeypatch.setattr(myspeed, "BASE", "http://test")
    tests = [{"ping": 19, "download": 600.0, "upload": 100.0, "created": "2026-09-27T01:00:00.000Z"},
             {"ping": 18, "download": 590.0, "upload": 110.0, "created": "2026-09-27T00:00:00.000Z"}]
    cards = by_id(run(myspeed.fetch(mock_client({("GET", "/api/speedtests"): (200, tests)}), {})))
    g = cards["speed_graph"]
    assert g["series"]["lines"][0]["values"] == [590.0, 600.0]  # oldest first
    assert g["series"]["x"][0] < g["series"]["x"][1]
    assert stat(cards["myspeed"], "Down") == "600 Mb/s"
