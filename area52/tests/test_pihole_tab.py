import json

import pytest
from fastapi.testclient import TestClient

from backend import pihole_tab
from backend.adapters import pihole
from backend.adapters._http import LoginGate
from backend.app import create_app
from backend.pihole_tab import NotADomain, PiholeTab, verdict
from tests.fake_pihole import FakePihole, query
from tests.helpers import run

NOW = 1_798_400_000
ENV = {"PIHOLE_PASSWORD": "p"}


@pytest.fixture
def box(monkeypatch):
    monkeypatch.setattr(pihole, "_gate", LoginGate())
    monkeypatch.setattr(pihole, "_sid", None)
    clock = [NOW]
    fake = FakePihole(lambda: clock[0])
    fake.tab, fake.now = PiholeTab(fake.client(), ENV, lambda: clock[0]), clock
    return fake


def view(box, since=0):
    return json.loads(run(box.tab.view(since)))


def test_first_view_has_the_day_and_later_ones_only_what_is_new(box):
    box.queries = [query(1, NOW - 90000, "too.old.example"), query(2, NOW - 5000, "a.example.com"),
                   query(3, NOW - 10, "ads.example.net", "192.0.2.20", "GRAVITY", -3)]
    v = view(box)
    assert v["domains"] == ["a.example.com", "ads.example.net"]
    assert v["rows"] == [[NOW - 5000, 2, 0, 0, "c", 0], [NOW - 10, 3, 1, 1, "b", -3]]
    assert v["devices"][1] == {"ip": "192.0.2.20", "name": "desk-pc"}
    box.now[0] += 10
    box.queries.append(query(4, NOW + 5, "b.example.com", status="FORWARDED"))
    w = view(box, v["upto"])
    assert w["from"] == NOW - 60 and [r[1] for r in w["rows"]] == [3, 4]
    assert box.calls[-2][1] == "/queries"
    assert len(view(box)["rows"]) == 3  # a page opened later still gets everything


def test_an_answer_that_came_late_is_corrected(box):
    box.queries = [query(1, NOW - 3, "a.example.com", status="IN_PROGRESS")]
    assert view(box)["rows"][0][4] == "f"
    box.queries = [query(1, NOW - 3, "a.example.com", status="GRAVITY_CNAME", rule=-3)]
    box.now[0] += 5
    assert view(box)["rows"] == [[NOW - 3, 1, 0, 0, "x", -3]]


def test_day_window_moves_on(box):
    box.queries = [query(1, NOW - 86390, "a.example.com"), query(2, NOW - 100, "b.example.com")]
    assert len(view(box)["rows"]) == 2
    box.now[0] += 20
    assert view(box)["domains"] == ["b.example.com"]


def test_more_than_one_page(box, monkeypatch):
    monkeypatch.setattr(pihole_tab, "PAGE", 3)
    box.queries = [query(i, NOW - 100 + i, f"d{i}.example.com") for i in range(8)]
    assert [r[1] for r in view(box)["rows"]] == list(range(8))


def test_several_open_pages_ask_once(box):
    view(box), view(box)
    assert sum(c[1] == "/queries" for c in box.calls) == 1


def test_about_says_nothing_private(box):
    v = view(box)
    text = json.dumps(v)
    assert "aa:bb:cc" not in text and "192.0.2.77" not in text and "lists.example" not in text
    assert v["answer_ms"] == 42 and v["newer"] is None
    assert [(x["name"], x["allow"], x["ok"], x["rule"]) for x in v["lists"]] == [
        ("HaGeZi Pro", False, True, -3), ("Always allowed", True, True, -4), ("URLhaus", False, False, -5)]


def test_a_missing_detail_is_not_an_outage(box):
    box.fail = "/info/version"
    assert view(box)["version"] is None and view(box)["blocking"] == "enabled"


def rule(type_, kind="exact", **more):
    return {"type": type_, "kind": kind, "enabled": True, "groups": [0], "comment": None, **more}


def test_verdict_order_as_measured_on_a_real_pihole():
    allow_list, block_list = ({"type": t, "address": "https://x.example/adblock/pro.txt", "enabled": True, "groups": [0]} for t in ("allow", "block"))
    for rules, lists, blocked, by in (
            ([], [], False, ""), ([], [block_list], True, "list"), ([], [block_list, allow_list], False, "list"),
            ([rule("deny")], [allow_list], True, "rule"), ([rule("deny"), rule("allow", "regex")], [], False, "pattern"),
            ([rule("allow"), rule("deny")], [block_list], False, "rule"), ([rule("deny", "regex")], [], True, "pattern"),
            ([rule("deny", "regex")], [allow_list], False, "list"),
            ([rule("allow", enabled=False)], [block_list], True, "list"), ([rule("allow", groups=[1])], [block_list], True, "list")):
        v = verdict("d", {"domains": rules, "gravity": lists})
        assert (v["blocked"], v["by"]) == (blocked, by), (rules, lists)


def test_clock_set_back_and_ids_that_start_again(box):
    box.queries = [query(900, NOW - 700, "a.example.com")]
    view(box)
    box.now[0] -= 600
    box.queries.append(query(1, NOW - 605, "b.example.com"))
    assert [r[1] for r in view(box)["rows"]] == [900, 1]


def test_messages_hide_ipv6_but_not_times():
    doc, link = "2001:db8", "fe80"  # split so the public copy's leak check does not take these examples for real addresses
    text = f"client {doc}::1 at 12:30:05, [{doc}:0:1:2:3:4:5], {link}::1: limited"
    assert pihole_tab.IPV6.sub("[host]", text).count("[host]") == 3 and "12:30:05" in pihole_tab.IPV6.sub("[host]", text)
    assert "2001" not in pihole_tab.IPV6.sub("[host]", text)


def test_history_is_summed_and_kept(box):
    h = run(box.tab.history("7d"))
    assert h["step"] == 3600 and h["bars"][1] == [h["bars"][0][0] + 3600, 120, 420, 60]
    run(box.tab.history("7d"))
    assert sum(c[1] == "/history/database" for c in box.calls) == 1


def test_only_full_domain_names_reach_pihole(box):
    for name in ("localhost", "a b.example.com", "../auth", "x.example.com/../../auth", "*.example.com", "a.example.com?x=1", "a" * 64 + ".com", ""):
        with pytest.raises(NotADomain):
            run(box.tab.domain(name))
    assert box.calls == []


def test_view_only(box):
    """Nothing on the dashboard can change Pi-hole: no route takes a change, and Pi-hole only ever sees readings and the login."""
    app = create_app(dns=box.tab)
    assert {m for r in app.routes for m in getattr(r, "methods", None) or ()} <= {"GET", "HEAD"}
    c = TestClient(app)
    for path in ("/api/pihole", "/api/pihole/history?range=7d", "/api/pihole/history?range=30d", "/api/pihole/domain?name=ads.example.net"):
        assert c.get(path).status_code == 200
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert c.request(method, path, json={}).status_code == 405
    run(pihole.fetch(box.client(), ENV))
    assert {call for call in box.calls if call[0] != "GET"} == {("POST", "/auth")}


def test_http_errors_are_plain(box):
    c = TestClient(create_app(dns=box.tab))
    r = c.get("/api/pihole/domain", params={"name": "../auth"})
    assert (r.status_code, r.json()["detail"]) == (422, "That is not a full domain name")
    box.fail = "/queries"
    r = c.get("/api/pihole")
    assert (r.status_code, r.json()["detail"]) == (502, "Pi-hole did not answer (HTTP 500)")
    box.fail = None
    assert c.get("/api/pihole").json()["blocking"] == "enabled"
    assert c.get("/api/pihole/domain", params={"name": "ads.example.net"}).json()["list"] == "HaGeZi Pro"
    assert c.get("/api/pihole/history", params={"range": "1y"}).status_code == 422


def test_card_says_how_long_the_pause_lasts(box):
    box.blocking, box.until = "disabled", NOW + 250
    c = run(pihole.fetch(box.client(), ENV))[0]
    assert (c["status"], c["reason"]) == ("degraded", "blocking paused, 5 min left")
