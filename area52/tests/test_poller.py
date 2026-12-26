import asyncio
import logging
from types import SimpleNamespace

import httpx

from backend.adapters._http import LoginBackoff, LoginFailed, MissingConfig
from backend.cards import card
from backend.poller import Poller, describe
from tests.helpers import run

META = {"x": {"title": "X", "link": "https://x.area52.lan"}}


def adapter(fetch, interval=30, cards=META, name="fake"):
    return SimpleNamespace(__name__=name, INTERVAL=interval, CARDS=cards, fetch=fetch)


def up_card(cid="x", n=1):
    return card(cid, "X", "up", [{"label": "N", "value": n}])


def test_initial_cards_unknown_with_reason():
    p = Poller([adapter(None)], client=None, env={})
    c = p.snapshot()["x"]
    assert (c["status"], c["reason"], c["interval"], c["link"]) == ("unknown", "not polled yet", 30, "https://x.area52.lan")


def test_success_replaces_card():
    async def ok(client, env):
        return [up_card()]
    a = adapter(ok)
    p = Poller([a], None, {})
    run(p.run_once(a))
    assert p.snapshot()["x"]["status"] == "up"


def test_failure_keeps_last_good_numbers_marked_down():
    calls = []

    async def flaky(client, env):
        calls.append(1)
        if len(calls) == 1:
            return [up_card(n=7)]
        raise httpx.ConnectError("boom http://10.0.0.1:8989/api?apikey=zzz")
    a = adapter(flaky)
    p = Poller([a], None, {})
    run(p.run_once(a))
    run(p.run_once(a))
    run(p.run_once(a))
    c = p.snapshot()["x"]
    assert (c["status"], c["reason"], c["stats"][0]["value"]) == ("down", "ConnectError", 7)


def test_failure_before_any_success_gives_down_card():
    async def bad(client, env):
        raise RuntimeError("x")
    a = adapter(bad)
    p = Poller([a], None, {})
    run(p.run_once(a))
    c = p.snapshot()["x"]
    assert (c["status"], c["reason"], c["title"]) == ("down", "RuntimeError", "X")


def test_timeout_reason():
    async def slow(client, env):
        await asyncio.sleep(5)
    a = adapter(slow)
    a.TIMEOUT = 0.05
    p = Poller([a], None, {})
    run(p.run_once(a))
    assert p.snapshot()["x"]["reason"] == "timeout"


def test_missing_config_reason():
    async def unconfigured(client, env):
        raise MissingConfig("SONARR_KEY")
    a = adapter(unconfigured)
    p = Poller([a], None, {})
    run(p.run_once(a))
    assert p.snapshot()["x"]["reason"] == "MissingConfig"


def test_missing_config_and_login_exceptions_log_without_traceback(caplog):
    for exc in (MissingConfig("SONARR_KEY"), LoginFailed(), LoginBackoff()):
        async def bad(client, env, exc=exc):
            raise exc
        a = adapter(bad)
        p = Poller([a], None, {})
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            run(p.run_once(a))
        assert not any(r.exc_info for r in caplog.records), type(exc).__name__


def test_one_adapter_failure_does_not_touch_other():
    async def ok(client, env):
        return [up_card("y")]

    async def bad(client, env):
        raise RuntimeError("x")
    a_ok = adapter(ok, cards={"y": {"title": "Y"}}, name="ok")
    a_bad = adapter(bad, name="bad")
    p = Poller([a_ok, a_bad], None, {})
    run(p.run_once(a_ok))
    run(p.run_once(a_bad))
    assert p.snapshot()["y"]["status"] == "up"
    assert p.snapshot()["x"]["status"] == "down"


def test_describe_hides_urls():
    req = httpx.Request("GET", "http://s/api?apikey=secret")
    resp = httpx.Response(401, request=req)
    assert describe(httpx.HTTPStatusError("GET http://s/api?apikey=secret", request=req, response=resp)) == "HTTP 401"
    assert describe(httpx.ConnectError("http://s/?apikey=secret")) == "ConnectError"
    assert describe(asyncio.TimeoutError()) == "timeout"


def test_httpx_logger_quiet():
    import backend.app  # noqa: F401  (import sets the level)
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


def test_start_and_stop_run_loops():
    seen = []

    async def ok(client, env):
        seen.append(1)
        return [up_card()]

    async def scenario():
        p = Poller([adapter(ok, interval=3600)], None, {})
        p.start()
        await asyncio.sleep(0.05)
        await p.stop()
        return p
    p = run(scenario())
    assert seen == [1]
    assert p.snapshot()["x"]["status"] == "up"


def scripted(*statuses):
    seq = list(statuses)

    async def fetch(client, env):
        s = seq.pop(0)
        return [card("x", "X", s, reason="" if s == "up" else f"is {s}")]
    return fetch


def test_first_report_after_start_is_not_an_event():
    a = adapter(scripted("degraded"))
    p = Poller([a], None, {})
    run(p.run_once(a))
    assert p.drain_events() == []
    assert "x" not in p.since


def test_transition_is_an_event_and_sets_since():
    a = adapter(scripted("up", "degraded", "degraded"))
    p = Poller([a], None, {})
    for _ in range(3):
        run(p.run_once(a))
    evs = p.drain_events()
    assert [(e["from"], e["to"], e["reason"], e["title"], e["kind"]) for e in evs] == [("up", "degraded", "is degraded", "X", "change")]
    assert p.since["x"].endswith("Z")
    assert p.drain_events() == []


def test_failure_after_success_is_an_up_to_down_event():
    calls = []

    async def fetch(client, env):
        calls.append(1)
        if len(calls) == 1:
            return [up_card()]
        raise httpx.ConnectError("boom")
    a = adapter(fetch)
    p = Poller([a], None, {})
    run(p.run_once(a))
    run(p.run_once(a))
    assert p.drain_events() == []  # first failure is unconfirmed
    run(p.run_once(a))
    run(p.run_once(a))
    assert [(e["from"], e["to"], e["reason"]) for e in p.drain_events()] == [("up", "down", "ConnectError")]


def outcomes(*seq):
    seq = list(seq)

    async def fetch(client, env):
        o = seq.pop(0)
        if isinstance(o, Exception):
            raise o
        return [up_card(n=o)]
    return fetch


def test_single_failed_poll_is_not_an_event():
    boom = httpx.ConnectError("boom")
    a = adapter(outcomes(1, boom, 2, boom, 3))
    p = Poller([a], None, {})
    for _ in range(5):
        run(p.run_once(a))
        assert p.snapshot()["x"]["status"] == "up"
    assert p.drain_events() == []


def test_blip_is_held_when_one_card_of_the_adapter_is_unknown():
    calls = []

    async def fetch(client, env):
        calls.append(1)
        if len(calls) == 2:
            raise httpx.ConnectError("boom")
        return [up_card(), card("y", "Y", "unknown", reason="not reported")]
    a = adapter(fetch, cards={**META, "y": {"title": "Y"}})
    p = Poller([a], None, {})
    for _ in range(3):
        run(p.run_once(a))
    assert p.drain_events() == []


def test_login_error_after_success_is_down_at_once():
    a = adapter(outcomes(1, LoginFailed()))
    p = Poller([a], None, {})
    run(p.run_once(a))
    run(p.run_once(a))
    assert p.snapshot()["x"]["status"] == "down"


def test_first_failure_is_rechecked_sooner_than_a_long_interval(monkeypatch):
    from backend import poller
    monkeypatch.setattr(poller, "RECHECK_S", 0)
    a = adapter(outcomes(1, httpx.ConnectError("boom"), httpx.ConnectError("boom")), interval=3600)

    async def scenario():
        p = Poller([a], None, {})
        await p.run_once(a)
        p.start()
        await asyncio.sleep(0.05)
        await p.stop()
        return p
    assert run(scenario()).snapshot()["x"]["status"] == "down"


def test_security_kind():
    from backend.poller import kind_of
    assert kind_of("falco") == "security" and kind_of("vaultwarden") == "security"
    assert kind_of("tunnel_isolation") == "security" and kind_of("sonarr") == "change"


def test_security_cards_keep_their_kind():  # guards the section-label trap
    from backend.poller import kind_of
    assert kind_of("clamav") == "security" and kind_of("sonarr") == "change"


def test_event_queue_is_capped():
    from backend import history
    seq = ["up"] + ["down", "up"] * history.EVENTS_CAP
    a = adapter(scripted(*seq))
    p = Poller([a], None, {})
    for _ in seq:
        run(p.run_once(a))
    assert len(p.drain_events()) == history.EVENTS_CAP
