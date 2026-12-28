from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import history, layout
from backend.app import build_tab, create_app, make_shared_client, summarize
from backend.cards import card, iso
from tests.helpers import run


def test_health():
    assert TestClient(create_app(source=dict)).get("/api/health").json() == {"ok": True}


def test_unknown_tab_404():
    r = TestClient(create_app(source=dict)).get("/api/tab/bogus")
    assert r.status_code == 404
    assert r.json() == {"detail": "unknown tab"}


def test_missing_card_becomes_unknown_with_reason():
    first = build_tab("dashboard", {})["sections"][0]["cards"][0]
    assert first["status"] == "unknown"
    assert first["reason"]


def test_tabs_are_the_spec_tabs():
    assert list(layout.TABS) == ["dashboard", "network", "homelab", "media", "pihole", "jeeves"]


def test_every_layout_id_has_a_live_source():
    from backend.adapters import ADAPTERS
    produced = {cid for a in ADAPTERS for cid in a.CARDS}
    assert [i for secs in layout.TABS.values() for _, ids in secs for i in ids if i not in produced] == []


def test_every_tab_serves_and_non_up_cards_have_reasons():
    c = TestClient(create_app())
    for name in layout.TABS:
        r = c.get(f"/api/tab/{name}")
        assert r.status_code == 200
        body = r.json()
        assert body["tab"] == name
        for sec in body["sections"]:
            for cd in sec["cards"]:
                assert cd["status"] == "up" or cd["reason"], cd["id"]


def test_index_served():
    r = TestClient(create_app()).get("/")
    assert r.status_code == 200
    assert "AREA52" in r.text


def test_source_keyerror_is_500_not_masked_as_404():
    def boom():
        raise KeyError("bang")

    c = TestClient(create_app(source=boom), raise_server_exceptions=False)
    r = c.get("/api/tab/dashboard")
    assert r.status_code == 500


from types import SimpleNamespace


def test_lifespan_starts_and_stops_poller():
    events = []

    async def stop():
        events.append("stop")

    async def aclose():
        events.append("close")
    fake = SimpleNamespace(start=lambda: events.append("start"), stop=stop, client=SimpleNamespace(aclose=aclose))
    with TestClient(create_app(source=dict, poller=fake)) as c:
        assert c.get("/api/health").json() == {"ok": True}
    assert events == ["start", "stop", "close"]


def test_updates_card_removed_from_layout():
    ids = [i for _, secs in layout.TABS["dashboard"] for i in secs]
    assert "updates" not in ids


def test_shared_client_does_not_persist_cookies_across_hosts():
    def handler(request):
        if request.url.path == "/set":
            return httpx.Response(200, headers={"set-cookie": "sid=leaked; Path=/"})
        return httpx.Response(200, json={"cookie_seen": request.headers.get("cookie", "")})

    client = make_shared_client(transport=httpx.MockTransport(handler))
    run(client.get("http://pihole.test/set"))
    r = run(client.get("http://other-service.test/anything"))
    assert r.json()["cookie_seen"] == ""


def test_lifespan_closes_shared_and_adapter_clients():
    events = []

    async def stop():
        events.append("stop")

    async def aclose_shared():
        events.append("close-shared")

    async def aclose_qbit():
        events.append("close-qbit")

    async def close_task():
        events.append("close-task")

    with_client = SimpleNamespace(_client=SimpleNamespace(aclose=aclose_qbit), close=close_task)
    without_client = SimpleNamespace()
    fake = SimpleNamespace(start=lambda: events.append("start"), stop=stop,
                            client=SimpleNamespace(aclose=aclose_shared),
                            adapters=[with_client, without_client])
    with TestClient(create_app(source=dict, poller=fake)) as c:
        c.get("/api/health")
    assert events == ["start", "stop", "close-shared", "close-task", "close-qbit"]


def at(ts):
    return iso(datetime.fromtimestamp(ts, timezone.utc))


def test_summary_counts_attention_order_and_since():
    now = 10_000
    cards = {i: card(i, i.upper(), "up", updated=at(now)) for _, ids in layout.TABS["dashboard"] for i in ids}
    cards["falco"] = card("falco", "Falco", "degraded", reason="22 critical in 24h", updated=at(now))
    cards["udm"] = card("udm", "Router", "down", reason="WAN down", updated=at(now))
    cards["sonarr"] = card("sonarr", "Sonarr", "up", interval=60, updated=at(now - 600))  # 600s > 3*60 -> stale
    s = summarize(cards, since={"falco": "2026-10-03T17:02:00Z"}, now=now)
    assert s["counts"]["down"] == 1 and s["counts"]["degraded"] == 1 and s["counts"]["stale"] == 1
    assert [a["id"] for a in s["attention"]] == ["udm", "sonarr", "falco"]
    assert s["attention"][2]["since"] == "2026-10-03T17:02:00Z" and s["attention"][0]["since"] is None
    assert s["attention"][1]["reason"] == "no update for 10 min"
    assert s["per_tab"]["dashboard"] == 3 and "ai" not in s["per_tab"]


def test_summary_counts_each_dashboard_card_once():
    s = summarize({}, now=0)
    ids = {i for _, ids in layout.TABS["dashboard"] for i in ids}
    assert sum(s["counts"].values()) == len(ids) + 1  # and Jeeves, from his own tab


def test_build_tab_has_summary_and_strips_client_macs():
    c = card("unifi_clients", "Clients", "up", client_macs={"aa:bb": "Mac"})
    body = build_tab("network", {"unifi_clients": c})
    assert "summary" in body
    got = next(x for s in body["sections"] for x in s["cards"] if x["id"] == "unifi_clients")
    assert "client_macs" not in got


def test_events_endpoint(tmp_path):
    from backend import history as history_module
    import time
    path = tmp_path / "h.db"
    con = history_module.connect(path)
    now = int(time.time())
    history_module.record_events(con, [{"ts": now, "card_id": "x", "title": "X", "from": "up", "to": "down", "reason": "", "kind": "change"}], now=now)
    con.close()
    c = TestClient(create_app(source=dict, history_path=path))
    assert c.get("/api/events").json()["events"][0]["title"] == "X"
    assert c.get("/api/events?kind=security").json() == {"events": []}
    assert c.get("/api/events?kind=bogus").status_code == 422
    assert c.get("/api/events?limit=501").status_code == 422


def test_events_missing_db_is_empty(tmp_path):
    c = TestClient(create_app(source=dict, history_path=tmp_path / "nope.db"))
    assert c.get("/api/events").json() == {"events": []}
    assert TestClient(create_app(source=dict)).get("/api/events").json() == {"events": []}


def test_spark_endpoint_cached(tmp_path, monkeypatch):
    from backend.adapters import graphs
    calls = []
    monkeypatch.setattr(graphs, "read_spark", lambda p: calls.append(p) or {"x": [1], "series": {}})
    c = TestClient(create_app(source=dict, history_path=tmp_path / "h.db"))
    assert c.get("/api/spark").json() == {"x": [1], "series": {}}
    c.get("/api/spark")
    assert len(calls) == 1
    assert TestClient(create_app(source=dict)).get("/api/spark").json() == {"x": [], "series": {}}


def test_graph_endpoint(tmp_path):
    history.connect(tmp_path / "h.db").close()
    c = TestClient(create_app(source=dict, history_path=tmp_path / "h.db"))
    assert c.get("/api/graph/cpu_graph?range=7d").json()["id"] == "cpu_graph"
    assert c.get("/api/graph/nope").status_code == 404
    assert c.get("/api/graph/cpu_graph?range=1y").status_code == 422


def test_stale_attention_has_no_since():
    now = 10_000
    cards = {"sonarr": card("sonarr", "Sonarr", "up", interval=60, updated=at(now - 600))}
    s = summarize(cards, since={"sonarr": "2026-10-01T00:00:00Z"}, now=now)
    row = next(a for a in s["attention"] if a["id"] == "sonarr")
    assert row["status"] == "stale" and row["since"] is None


def test_unknown_cards_stay_out_of_attention_and_badges():
    s = summarize({}, now=0)  # every card missing -> unknown
    assert s["attention"] == []
    assert all(n == 0 for n in s["per_tab"].values())
    assert s["counts"]["unknown"] == sum(s["counts"].values())


def test_client_macs_stripped_even_on_down_copy():
    import json as _json
    prev = card("unifi_clients", "Clients", "up", client_macs={"aa:bb:cc": "Mac"})
    down = {**prev, "status": "down", "reason": "ConnectError"}  # what Poller.run_once builds on failure
    body = build_tab("network", {"unifi_clients": down})
    assert "aa:bb:cc" not in _json.dumps(body)


def test_gate_requires_caddy_secret_except_health():
    c = TestClient(create_app(gate="s3cret"))
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/tab/dashboard").status_code == 403
    assert c.get("/api/tab/dashboard", headers={"X-Area52-Gate": "wrong"}).status_code == 403
    assert c.get("/", headers={"X-Area52-Gate": "wrong"}).status_code == 403
    assert c.get("/api/tab/dashboard", headers={"X-Area52-Gate": "s3cret"}).status_code == 200


def test_gate_empty_secret_denies_all_but_health():
    c = TestClient(create_app(gate=""))
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/tab/dashboard", headers={"X-Area52-Gate": ""}).status_code == 403


def topology_cards(age=0):
    now = datetime.now(timezone.utc).timestamp() - age
    table = {"columns": ["Name", "State", "Uptime", "CPU", "Mem"],
             "rows": [["caddy", "running", "3 days", "0.1%", "20M"], ["gluetun", "healthy", "3 days", "0.2%", "30M"]]}
    return {"topology": card("topology", "Topology", "up", interval=60, updated=at(now), topology={"ports": [{"port": 1}]}),
            "containers": card("containers", "Containers", "up", interval=60, updated=at(now), table=table)}


def test_topology_endpoint_shape():
    cards = topology_cards()
    body = TestClient(create_app(source=lambda: cards)).get("/api/topology").json()
    assert body == {"status": "up", "reason": "", "updated": cards["topology"]["updated"], "interval": 60,
                    "topology": {"ports": [{"port": 1}]}, "containers": {"caddy": "running", "gluetun": "healthy"}}


def test_topology_before_first_poll():
    r = TestClient(create_app(source=dict)).get("/api/topology")
    body = r.json()
    assert (r.status_code, body["status"], body["topology"], body["containers"]) == (200, "unknown", None, {})


def test_stale_containers_are_not_reported():
    cards = topology_cards(age=3600)
    body = TestClient(create_app(source=lambda: cards)).get("/api/topology").json()
    assert body["containers"] == {}
    assert (body["status"], body["reason"]) == ("stale", "no update for 60 min")
    assert body["topology"]["ports"]  # last map still served, the page greys it


@pytest.mark.parametrize("table", [None, {"rows": None}, {"rows": [["lonely"], [], None, ["caddy", "running"]]}])
def test_odd_container_table_is_no_500(table):
    cards = topology_cards()
    cards["containers"]["table"] = table
    r = TestClient(create_app(source=lambda: cards)).get("/api/topology")
    assert r.status_code == 200 and r.json()["containers"] in ({}, {"caddy": "running"})


def test_down_topology_keeps_last_map_and_down_containers_are_not_reported():
    cards = {i: {**c, "status": "down", "reason": "timeout"} for i, c in topology_cards().items()}
    body = TestClient(create_app(source=lambda: cards)).get("/api/topology").json()
    assert (body["status"], body["reason"], body["containers"]) == ("down", "timeout", {})
    assert body["topology"]["ports"]


def test_new_endpoints_need_the_gate():
    c = TestClient(create_app(gate="s"))
    assert [c.get(p).status_code for p in ("/api/topology", "/api/history")] == [403, 403]


def test_history_endpoint_is_7_days_and_cached(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(history, "read_card_events", lambda p, days, now: calls.append((days, now)) or {"udm": []})
    c = TestClient(create_app(source=dict, history_path=tmp_path / "h.db"))
    body = c.get("/api/history").json()
    assert body["cards"] == {"udm": []} and body["to"] - body["from"] == 7 * 86400
    assert c.get("/api/history").json() == body and calls == [(7, body["to"])]


def test_history_endpoint_without_db():
    body = TestClient(create_app(source=dict)).get("/api/history").json()
    assert body["cards"] == {} and body["to"] - body["from"] == 7 * 86400


def test_overview_counts_32_cards_and_jeeves():
    assert sum(summarize({}, now=0)["counts"].values()) == 33
