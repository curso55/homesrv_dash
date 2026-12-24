import time

import pytest

from backend.cards import card, clean_reason, lan


def test_up_card_shape():
    c = card("sonarr", "Sonarr", "up", [{"label": "Queue", "value": 0, "tone": "info"}],
             link="https://sonarr.area52.lan", interval=60)
    assert {"id", "title", "icon", "status", "reason", "stats", "link", "updated", "interval"} <= set(c)
    assert c["icon"] == "sonarr.png"
    assert c["updated"].endswith("Z")
    assert c["interval"] == 60


def test_bad_status_rejected():
    with pytest.raises(ValueError):
        card("x", "X", "green")


def test_bad_tone_rejected():
    with pytest.raises(ValueError):
        card("x", "X", "up", [{"label": "a", "value": 1, "tone": "pink"}])


def test_non_up_requires_reason():
    with pytest.raises(ValueError):
        card("x", "X", "down")


def test_reason_scrubbed():
    r = clean_reason("ConnectError calling http://192.168.1.1/api?apikey=abc123 then 10.0.0.5:8989 token=xyz")
    for leaked in ("192.168", "abc123", "10.0.0.5", "xyz", "http"):
        assert leaked not in r
    assert r.startswith("ConnectError")


def test_reason_truncated():
    assert len(clean_reason("x" * 500)) == 120


def test_extra_fields_pass_through():
    c = card("t", "T", "up", table={"columns": ["a"], "rows": [[1]]})
    assert c["table"]["rows"] == [[1]]


def test_lan():
    assert lan("sonarr") == "https://sonarr.area52.lan"


def test_feed_tone_validated():
    with pytest.raises(ValueError):
        card("f", "F", "up", feed=[{"time": "1", "text": "t", "tone": "evil class"}])
    assert card("f", "F", "up", feed=[{"time": "1", "text": "t", "tone": "warn"}])["feed"][0]["tone"] == "warn"


def test_link_must_be_https_or_empty():
    with pytest.raises(ValueError):
        card("l", "L", "up", link="javascript:alert(1)")
    with pytest.raises(ValueError):
        card("l", "L", "up", link="http://sonarr.area52.lan")
    assert card("l", "L", "up")["link"] == ""


def test_reason_scrubs_value_after_whitespace():
    for text, leaked in [("curl -H Authorization: Bearer abcdef123456 x", "abcdef123456"),
                         ("mysql --password hunter2xyz", "hunter2xyz"),
                         ("token: sk_live_abc", "sk_live_abc"),
                         ("apikey = q1w2e3", "q1w2e3")]:
        assert leaked not in clean_reason(text), text
    assert clean_reason("token=xyz then more") == "[redacted] then more"  # attached value: next word untouched


def test_reason_scrubs_underscore_joined_keys():
    for text, leaked in [("PIHOLE_PASSWORD=foo", "foo"),
                         ("db_password = s3cret", "s3cret"),
                         ("access_token=abc123xyz", "abc123xyz"),
                         ("secret_key=zzz999yyy", "zzz999yyy")]:
        assert leaked not in clean_reason(text), text


def test_reason_scrub_is_linear_time():
    import time
    start = time.perf_counter()
    clean_reason("token" + " " * 40000)
    assert time.perf_counter() - start < 0.1


def test_reason_keeps_prose_readable():
    for text in ("token expired", "Token refresh failed", "password incorrect for user"):
        assert clean_reason(text) == text


def test_reason_scrubs_bare_bearer_and_basic_tokens():
    for raw, secret in [("auth failed, sent Bearer sk_live_abcdef123456", "sk_live_abcdef123456"),
                        ("Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig", "eyJhbGciOiJIUzI1NiJ9"),
                        ("Basic dXNlcjpwYXNzd29yZA==", "dXNlcjpwYXNzd29yZA")]:
        out = clean_reason(raw)
        assert secret not in out, (raw, out)
    assert clean_reason("basic auth failed") == "basic auth failed"      # prose: short word, not a token
    assert clean_reason("bearer of bad news") == "bearer of bad news"


def test_reason_scrubs_json_quoted_secret():
    out = clean_reason('upstream said {"password": "hunter2", "user": "x"}')
    assert "hunter2" not in out
    assert "user" in out


def test_reason_is_fast_on_dense_long_input():
    t0 = time.perf_counter()
    clean_reason("password=" * 5000)
    clean_reason("a" * 50000 + "://" + "b" * 50000)
    assert time.perf_counter() - t0 < 0.1


def test_reason_scrubs_json_key_with_leading_segment():
    for key in ("access_token", "refresh_token", "client_secret", "id_token",
                "user_token", "old_password", "my-api-key"):
        out = clean_reason(f'upstream said {{"{key}": "s3cretvalue"}}')
        assert "s3cretvalue" not in out, (key, out)
    assert clean_reason('{"user": "bob"}') == '{"user": "bob"}'


def test_reason_json_key_scan_is_fast():
    t0 = time.perf_counter()
    clean_reason('"' + "a_" * 250 + '": "x"')
    assert time.perf_counter() - t0 < 0.05


def test_reason_scrubs_json_value_truncated_by_512_cap():
    import re
    for text in ('{"password": "' + "S" * 600 + '"}',
                 "x" * 100 + '{"access_token": "' + "S" * 500 + '"}'):
        out = clean_reason(text)
        assert re.search(r"S{20,}", out) is None, (text[:40], out)


def test_reason_scrubs_json_camelcase_keys():
    for key in ("accessToken", "clientSecret", "refreshToken"):
        out = clean_reason(f'upstream said {{"{key}": "s3cretvalue"}}')
        assert "s3cretvalue" not in out, (key, out)
    assert clean_reason('{"user": "bob"}') == '{"user": "bob"}'
    assert clean_reason('{"tokens_used": 5}') == '{"tokens_used": 5}'


def test_reason_scrubs_json_single_quoted_dict():
    out = clean_reason("upstream said {'password': 'hunter2', 'user': 'x'}")
    assert "hunter2" not in out
    assert "user" in out


def test_reason_scrubs_json_escaped_quote_in_value():
    out = clean_reason('{"password": "ab\\"SECRET"}')
    assert "SECRET" not in out


def test_reason_json_value_truncation_and_camelcase_scan_is_fast():
    t0 = time.perf_counter()
    clean_reason('{"accessToken": "' + "S" * 500 + '"}')
    clean_reason('{"my-api-key": "' + "a" * 500)
    assert time.perf_counter() - t0 < 0.05


def test_stat_spark_key_must_be_known():
    card("x", "X", "up", [{"label": "CPU", "value": 1, "spark": "cpu_pct"}])
    with pytest.raises(ValueError):
        card("x", "X", "up", [{"label": "CPU", "value": 1, "spark": "bogus"}])


def test_icon_default_and_explicit_none():
    assert card("sonarr", "Sonarr", "up")["icon"] == "sonarr.png"
    assert card("falco", "Falco", "up", icon="")["icon"] == ""
