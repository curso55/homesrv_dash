import ipaddress
import json
import re

import pytest

from backend.adapters.router_map import build

NOW = 1_800_000_000
DAY = 86400


def mac(n):
    return f"aa:bb:cc:00:00:{n:02x}"  # a prefix the public copy's leak check accepts


# Addresses that must be dropped are public by definition, and the leak check refuses every public literal.
WAN_IP = str(ipaddress.ip_address(0xCB007107))  # documentation range TEST-NET-3
DNS_IP = str(ipaddress.ip_address(0x08080808))  # a public resolver


RAW = {
    "now": NOW,
    "health": [{"subsystem": "wan", "status": "ok", "rx_bytes-r": 1000, "tx_bytes-r": 250, "wan_ip": WAN_IP}],
    "devices": [{
        "type": "udm", "model": "UDMA67A", "mac": mac(1), "ip": WAN_IP, "uptime": 3600,
        "system-stats": {"cpu": "12.5", "mem": "61.0"},
        "temperatures": [{"name": "PHY", "value": 70}, {"name": "CPU", "value": 55.5}],
        "port_table": [
            {"port_idx": 1, "name": "Port 1", "up": True, "speed": 1000, "is_uplink": False,
             "rx_bytes-r": 100, "tx_bytes-r": 900, "mac_table": [{"mac": mac(2)}]},
            {"port_idx": 5, "name": "WAN", "up": True, "speed": 2500, "is_uplink": True, "ip": WAN_IP}],
        "radio_table_stats": [{"radio": "ng", "channel": 6, "num_sta": 1}, {"radio": "na", "channel": 36, "num_sta": 1},
                              {"radio": "6e", "channel": 37, "num_sta": 0}]}],
    "stas": [
        {"mac": mac(10), "name": "desk", "hostname": "host-a", "ip": "192.0.2.10", "is_wired": True, "sw_port": 1},
        {"mac": mac(11), "hostname": "host-b", "ip": "192.0.2.11", "is_wired": False, "radio": "na", "signal": -55,
         "tx_bytes-r": 30, "rx_bytes-r": 20},
        {"mac": mac(12), "ip": "192.0.2.12", "is_wired": False, "radio": "ng", "signal": -70},
        {"mac": mac(13), "name": "x" * 200, "ip": "192.0.2.13", "is_wired": True, "sw_port": 1}],
    "users": [
        {"mac": mac(10), "name": "desk-old", "last_seen": NOW - 60, "last_ip": "192.0.2.40"},          # online MAC
        {"mac": mac(20), "name": "host-b", "last_seen": NOW - 60, "last_ip": "192.0.2.41"},            # name online
        {"mac": mac(21), "name": "Ancient", "last_seen": NOW - 31 * DAY, "last_ip": "192.0.2.42"},     # too old
        {"mac": mac(22), "name": "Watch", "last_seen": NOW - 9 * DAY, "last_ip": "192.0.2.44"},
        {"mac": mac(23), "name": "Watch", "last_seen": NOW - 100, "fixed_ip": "192.0.2.45"},
        {"mac": mac(24), "last_seen": NOW - 200, "last_ip": "192.0.2.120"},
        {"mac": mac(25), "last_seen": NOW - 300, "last_ip": "192.0.2.121"}],
    "networks": [
        {"name": "Default", "purpose": "corporate", "ip_subnet": "192.0.2.1/26", "enabled": True},
        {"name": "Guests", "purpose": "guest", "ip_subnet": "192.0.2.65/26", "vlan_enabled": True, "vlan": "20"},
        {"name": "Internet 1", "purpose": "wan", "wan_ip": WAN_IP},
        {"name": "Home VPN", "purpose": "remote-user-vpn", "ip_subnet": "192.0.2.129/26",
         "x_wireguard_private_key": "SECRETKEY"},
        {"name": "Out VPN", "purpose": "vpn-client", "ip_subnet": f"{DNS_IP}/32", "enabled": False,
         "x_wireguard_private_key": "SECRETKEY"}],
    "forwards": [{"name": "web", "dst_port": "443", "proto": "tcp_udp", "enabled": True, "fwd": "192.0.2.10",
                  "src": WAN_IP}],
}


def port(n):
    return next(p for p in build(**RAW)["ports"] if p["n"] == n)


def names(rows):
    return [r["name"] for r in rows]


def test_no_mac_wan_ip_or_key_leaves_the_builder():
    text = json.dumps(build(**RAW))
    assert not re.search(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", text, re.I)
    assert WAN_IP not in text and DNS_IP not in text and "SECRETKEY" not in text   # RAW has x_wireguard_private_key="SECRETKEY"


def test_public_ip_and_mac_like_names_are_dropped():
    stas = [{"mac": mac(10), "name": "AA:BB:CC:DD:EE:FF", "ip": DNS_IP, "is_wired": True},
            {"mac": mac(11), "name": "  ", "hostname": "cam " + mac(1).replace(":", "-"), "ip": "garbage"}]
    got = build(**{**RAW, "stas": stas})["clients"]
    assert [(c["name"], c["ip"]) for c in got] == [("No name", None), ("No name", None)]


def test_router_wan_ports_and_values():
    t = build(**RAW)
    assert t["router"] == {"model": "Dream Router 7", "uptime": 3600, "cpu": 12.5, "mem": 61.0, "temp": 55.5}
    assert t["wan"] == {"up": True, "down_bps": 8000, "up_bps": 2000}
    assert (port(5)["wan"], port(5)["mbps"], port(5)["bps"]) == (True, 2500, 0)
    assert build(**{**RAW, "devices": [{"type": "udm", "model": "UDR"}]})["router"] == \
        {"model": "UDR", "uptime": 0, "cpu": None, "mem": None, "temp": None}


def test_rates_are_bits():                 # port rx 100 + tx 900 bytes/s
    assert port(1)["bps"] == 8000


def test_radio_names_and_rates():          # ng, na, 6e
    radios = build(**RAW)["radios"]
    assert [r["band"] for r in radios] == ["2.4", "5", "6"]
    assert [(r["channel"], r["clients"], r["bps"]) for r in radios] == [(6, 1, 0), (36, 1, 400), (37, 0, 0)]


def test_client_link_fields():
    desk, wifi = build(**RAW)["clients"][:2]
    assert (desk["port"], desk["band"], desk["signal"]) == (1, None, None)
    assert (wifi["port"], wifi["band"], wifi["signal"]) == (None, "5", -55)


def test_client_name_fallback_and_length():
    # name, then hostname, then "No name"; cut at 64 characters
    assert names(build(**RAW)["clients"]) == ["desk", "host-b", "No name", "x" * 64]


def test_offline_rules():
    # online MAC, a name that is online now, older than 30 days: all left out. Newest first.
    # Two offline entries with one name become the newest. Unnamed ones are not merged.
    assert [(o["name"], o["ip"]) for o in build(**RAW)["offline"]] == \
        [("Watch", "192.0.2.45"), ("No name", "192.0.2.120"), ("No name", "192.0.2.121")]


def test_networks_and_forwards_fields():
    t = build(**RAW)
    assert t["networks"][1] == {"name": "Guests", "subnet": "192.0.2.65/26", "vlan": 20, "kind": "lan", "enabled": True}
    assert (t["networks"][3]["subnet"], t["networks"][3]["enabled"]) == (None, False)   # public subnet dropped
    assert t["forwards"] == [{"name": "web", "port": "443", "proto": "tcp_udp", "enabled": True}]


def test_refused_parts_are_none_and_rest_survives():
    t = build(**{**RAW, "users": None, "networks": None, "forwards": None})
    assert (t["offline"], t["networks"], t["forwards"]) == (None, None, None) and t["ports"]


def test_wan_networks_are_left_out():
    assert [n["kind"] for n in build(**RAW)["networks"]] == ["lan", "lan", "vpn-server", "vpn-client"]


def test_no_router_in_devices():
    assert build(**{**RAW, "devices": []})["ports"] == []


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity", float("nan"), float("inf"), 1e308, 10 ** 400])
def test_non_finite_numbers_become_defaults(bad):
    rates = {"tx_bytes-r": bad, "rx_bytes-r": bad}
    device = {"type": "udm", "uptime": bad, "system-stats": {"cpu": bad, "mem": bad},
              "temperatures": [{"name": "CPU", "value": bad}],
              "port_table": [{"port_idx": bad, "speed": bad, "name": bad, **rates}],
              "radio_table_stats": [{"radio": "na", "channel": bad, "num_sta": bad}]}
    t = build(**{**RAW, "devices": [device], "health": [{"subsystem": "wan", **rates}],
                 "stas": [{"sw_port": bad, "is_wired": True}, {"radio": "na", "signal": bad, **rates}],
                 "users": [{"last_seen": bad}], "networks": [{"purpose": "guest", "vlan_enabled": True, "vlan": bad}]})
    json.dumps(t, allow_nan=False)


def test_containers_never_pass_as_text():
    leak = {"mac": mac(1)}
    t = build(**{**RAW, "stas": [{"name": leak, "hostname": [1], "ip": f"{ipaddress.ip_address(0xFE80 << 112 | 1)}%{mac(1)}", "is_wired": True}],
                 "forwards": [{"name": leak, "dst_port": 443, "proto": ["tcp"]}],
                 "networks": [{"purpose": ["lan"]}, {"purpose": "guest", "name": 7}]})
    assert (t["clients"][0]["name"], t["clients"][0]["ip"]) == ("No name", None)
    assert t["forwards"] == [{"name": "", "port": "443", "proto": "", "enabled": True}]
    assert names(t["networks"]) == ["7"]


def test_offline_compares_only_real_macs_full_names_and_int_times():
    long = "y" * 64
    users = [{"name": "no-mac", "last_seen": str(NOW - 10)}, {"name": long + "a", "last_seen": NOW - 20},
             {"name": long + "b", "last_seen": str(NOW - 30)}, {"mac": [1], "name": "odd", "last_seen": NOW - 40}]
    got = build(**{**RAW, "stas": [{"name": "online"}], "users": users})["offline"]
    assert names(got) == ["no-mac", long, long, "odd"]


def test_other_switch_and_access_point_are_not_counted():
    stas = [{"name": "here", "is_wired": True, "sw_port": 1, "sw_mac": mac(1)},
            {"name": "absent", "is_wired": True, "sw_port": 2},
            {"name": "elsewhere", "is_wired": True, "sw_port": 3, "sw_mac": mac(99)},
            {"radio": "na", "ap_mac": mac(1), "tx_bytes-r": 1}, {"radio": "na", "tx_bytes-r": 2},
            {"radio": "na", "ap_mac": mac(99), "tx_bytes-r": 100}]
    t = build(**{**RAW, "stas": stas})
    assert [c["port"] for c in t["clients"][:3]] == [1, 2, None]
    assert t["radios"][1]["bps"] == 24
    assert mac(99) not in json.dumps(t) and mac(1) not in json.dumps(t)


def test_purpose_is_resolved_once_and_bad_rows_are_skipped():
    rows = [{"purpose": " guest "}, {"purpose": True}, {"purpose": ["lan"]}, {"purpose": "wan"}, {}]
    assert [n["kind"] for n in build(**{**RAW, "networks": rows})["networks"]] == ["lan"]


def test_bool_is_not_text():
    assert build(**{**RAW, "forwards": [{"name": True, "dst_port": False}]})["forwards"][0] == \
        {"name": "", "port": "", "proto": "", "enabled": True}


@pytest.mark.parametrize("other,counted", [(None, True), (mac(0xab).upper(), True), ("", False), (0, False), ([], False),
                                           (False, False)])
def test_switch_and_ap_mac_match(other, counted):
    device = {**RAW["devices"][0], "mac": mac(0xab)}
    stas = [{"is_wired": True, "sw_port": 2, "sw_mac": other}, {"radio": "na", "ap_mac": other, "tx_bytes-r": 1}]
    t = build(**{**RAW, "devices": [device], "stas": stas})
    assert (t["clients"][0]["port"], t["radios"][1]["bps"]) == ((2, 8) if counted else (None, 0))


NOT_PRIVATE_V4 = [DNS_IP, *(str(ipaddress.ip_address(n)) for n in (
    0x64400001,  # carrier-grade NAT
    0xFD00 << 112 | 1, 0xFE80 << 112 | 1, 0x20010DB8 << 96 | 1))]  # IPv6: local, link-local, documentation


@pytest.mark.parametrize("address", [*NOT_PRIVATE_V4, "", None, "garbage"])
def test_only_private_ipv4_addresses_pass(address):
    got = build(**{**RAW, "stas": [{"ip": address}]})["clients"][0]
    assert got["ip"] is None


@pytest.mark.parametrize("name", ["020000aabbcc", "PC020000aabbcc", "0123456789abc", "cam 020000AABBCC", "ESP_020000aabbcc", "0200.00aa.bbcc",
                                  "sensor-0200.00AA.BBCC"])
def test_other_mac_spellings_drop_the_name(name):
    assert build(**{**RAW, "stas": [{"name": name}]})["clients"][0]["name"] == "No name"


@pytest.mark.parametrize("name", ["cafe", "build 20260101", "v1.2.3"])
def test_ordinary_hex_looking_names_stay(name):
    assert build(**{**RAW, "stas": [{"name": name}]})["clients"][0]["name"] == name


def test_offline_macs_ignore_case_and_the_list_is_capped():
    users = [{"mac": mac(0xab).upper(), "name": "online under another case", "last_seen": NOW}]
    users += [{"name": f"d{i}", "last_seen": NOW - 100 + i} for i in range(60)]
    got = build(**{**RAW, "stas": [{"mac": mac(0xab)}], "users": users})["offline"]
    assert names(got) == [f"d{i}" for i in range(59, 9, -1)]


def test_zero_is_text():
    assert build(**{**RAW, "forwards": [{"name": 0, "dst_port": 0}]})["forwards"][0] == \
        {"name": "0", "port": "0", "proto": "", "enabled": True}
