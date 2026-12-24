import pytest

from backend.adapters._http import LoginBackoff, LoginGate, MissingConfig, get_json, need
from tests.helpers import mock_client, run


def test_need_present_and_missing():
    assert need({"A": "x"}, "A") == "x"
    with pytest.raises(MissingConfig):
        need({"A": ""}, "A")
    with pytest.raises(MissingConfig):
        need({}, "A")


def test_get_json_ok_and_error():
    c = mock_client({("GET", "/ok"): (200, {"a": 1}), ("GET", "/bad"): (500, {"e": 1})})
    assert run(get_json(c, "/ok")) == {"a": 1}
    with pytest.raises(Exception) as e:
        run(get_json(c, "/bad"))
    assert type(e.value).__name__ == "HTTPStatusError"


def test_login_gate_cooldown():
    t = [1000.0]
    g = LoginGate(cooldown=900, clock=lambda: t[0])
    g.check()                      # fresh gate: allowed
    g.failed()
    with pytest.raises(LoginBackoff):
        g.check()
    t[0] += 899
    with pytest.raises(LoginBackoff):
        g.check()
    t[0] += 2
    g.check()                      # cooldown over
    g.failed(); g.ok()
    g.check()                      # ok() clears the cooldown
