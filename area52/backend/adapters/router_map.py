"""Raw router JSON to the browser-safe `topology` dict. Pure functions.
Fields are copied one by one, never a whole raw dict: that JSON holds MACs, the WAN address and VPN keys."""
import ipaddress
import math
import re

MODELS = {"UDMA67A": "Dream Router 7"}
BANDS = {"ng": "2.4", "na": "5", "6e": "6"}
KINDS = {"corporate": "lan", "guest": "lan", "vlan-only": "lan", "remote-user-vpn": "vpn-server", "vpn-client": "vpn-client"}
OFFLINE_MAX_S = 30 * 86400
OFFLINE_MAX = 50
NO_NAME = "No name"
# aa:bb:cc:dd:ee:ff or with dashes, aabb.ccdd.eeff, or 12 bare hex digits, also inside a longer run
_MAC = re.compile(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}|(?:[0-9a-f]{4}\.){2}[0-9a-f]{4}|[0-9a-f]{12}", re.I)


def _clean(value):
    """Untrusted router text, uncut: only strings and finite numbers, dropped if it carries a MAC."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)) or (isinstance(value, float) and not math.isfinite(value)):
        return ""
    s = str(value).strip()
    return "" if _MAC.search(s) else s


def _text(value):
    return _clean(value)[:64]


def _full_name(d):
    return _clean(d.get("name")) or _clean(d.get("hostname")) or NO_NAME


def _name(d):
    return _full_name(d)[:64]


def _ip(value):
    """A private IPv4 address or subnet as written, else None."""
    try:
        ip = ipaddress.ip_interface(str(value)).ip
    except ValueError:
        return None
    return str(value) if ip.version == 4 and ip.is_private else None


def _float(value):
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _int(value):
    f = _float(value)
    return None if f is None else int(f)


def _bits(*byte_rates):
    total = sum((_float(r) or 0 for r in byte_rates), 0.0) * 8
    return total if math.isfinite(total) else 0.0


def _bps(d):
    return _bits(d.get("rx_bytes-r"), d.get("tx_bytes-r"))


def _here(mac, router_mac):
    """True if a station's switch or AP is the router, or is not reported."""
    return mac is None or (isinstance(mac, str) and isinstance(router_mac, str) and mac.lower() == router_mac.lower())


def _router(udm):
    model = _text(udm.get("model"))
    stats = udm.get("system-stats") or {}
    temp = next((t.get("value") for t in udm.get("temperatures") or [] if t.get("name") == "CPU"), None)
    return {"model": MODELS.get(model, model), "uptime": _int(udm.get("uptime")) or 0,
            "cpu": _float(stats.get("cpu")), "mem": _float(stats.get("mem")), "temp": _float(temp)}


def _client(s, router_mac):
    wired = bool(s.get("is_wired"))
    port = _int(s.get("sw_port")) if wired and _here(s.get("sw_mac"), router_mac) else None
    return {"name": _name(s), "ip": _ip(s.get("ip")), "port": port,
            "band": None if wired else BANDS.get(s.get("radio")), "signal": None if wired else _int(s.get("signal"))}


def _offline(users, stas, now):
    macs = {str(s["mac"]).lower() for s in stas if s.get("mac")}
    online = {_full_name(s) for s in stas} - {NO_NAME}
    out, seen = [], set()
    for last, u in sorted(((_int(u.get("last_seen")) or 0, u) for u in users), key=lambda x: x[0], reverse=True):
        name = _full_name(u)
        if str(u.get("mac") or "").lower() in macs or name in online or name in seen or now - last > OFFLINE_MAX_S:
            continue
        if name != NO_NAME:
            seen.add(name)
        out.append({"name": name[:64], "ip": _ip(u.get("last_ip") or u.get("fixed_ip")), "last_seen": last})
    return out[:OFFLINE_MAX]


def build(health, devices, stas, users, networks, forwards, now):
    udm = next((d for d in devices if d.get("type") == "udm"), {})
    wan = next((h for h in health if h.get("subsystem") == "wan"), {})
    return {
        "router": _router(udm),
        "wan": {"up": wan.get("status") == "ok", "down_bps": _bits(wan.get("rx_bytes-r")),
                "up_bps": _bits(wan.get("tx_bytes-r"))},
        "ports": [{"n": _int(p.get("port_idx")) or 0, "name": _text(p.get("name")), "up": bool(p.get("up")),
                   "mbps": _int(p.get("speed")) or 0, "wan": bool(p.get("is_uplink")), "bps": _bps(p)}
                  for p in udm.get("port_table") or []],
        "radios": [{"band": BANDS[r["radio"]], "channel": _int(r.get("channel")), "clients": _int(r.get("num_sta")) or 0,
                    "bps": _bits(*(s.get(k) for s in stas
                                  if not s.get("is_wired") and s.get("radio") == r["radio"] and _here(s.get("ap_mac"), udm.get("mac"))
                                  for k in ("rx_bytes-r", "tx_bytes-r")))}
                   for r in udm.get("radio_table_stats") or [] if r.get("radio") in BANDS],
        "clients": [_client(s, udm.get("mac")) for s in stas],
        "offline": None if users is None else _offline(users, stas, now),
        "networks": None if networks is None else [
            {"name": _text(n.get("name")), "subnet": _ip(n.get("ip_subnet")),
             "vlan": _int(n.get("vlan")) if n.get("vlan_enabled") else None,
             "kind": kind, "enabled": n.get("enabled") is not False}
            for n in networks if (kind := KINDS.get(_text(n.get("purpose"))))],
        "forwards": None if forwards is None else [
            {"name": _text(f.get("name")), "port": _text(f.get("dst_port")), "proto": _text(f.get("proto")),
             "enabled": f.get("enabled") is not False}
            for f in forwards],
    }
