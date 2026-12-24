"""qBittorrent speeds + connectivity. connection_status doubles as the VPN signal: gluetun's kill switch -> disconnected."""
import httpx

from ..cards import card, lan
from ..fmt import duration, rate
from ._http import LoginFailed, LoginGate, get_json, need

INTERVAL = 10
BASE = "http://host.docker.internal:8090"
CARDS = {"qbittorrent": {"title": "qBittorrent", "link": lan("qbit")},
         "download_queue": {"title": "Download queue", "icon": "qbittorrent.png", "link": lan("qbit")}}
# Own client: the SID cookie must not ride along to other host.docker.internal services.
_client = httpx.AsyncClient(base_url=BASE, timeout=5, headers={"Referer": BASE, "Origin": BASE})
_gate = LoginGate(cooldown=900)  # qBittorrent bans an IP after repeated failed logins


def _sid_set(response):
    return any(name == "SID" or name.startswith("QBT_SID") for name in response.cookies)


async def _login(env):
    _gate.check()
    r = await _client.post("/api/v2/auth/login", data={"username": need(env, "QBIT_USER"), "password": need(env, "QBIT_PASS")})
    # Real qBittorrent: success is 2xx + a Set-Cookie SID/QBT_SID_<port> (body varies: "Ok.", or 204 empty).
    if not (r.is_success and _sid_set(r)):
        _gate.failed()
        raise LoginFailed()
    _gate.ok()


async def fetch(client, env):
    r = await _client.get("/api/v2/transfer/info")
    if r.status_code == 403:
        await _login(env)
        r = await _client.get("/api/v2/transfer/info")
        if r.status_code == 403:  # login worked but API still refuses: don't relogin every poll (session churn)
            _gate.failed()
    r.raise_for_status()
    info = r.json()
    active = await get_json(_client, "/api/v2/torrents/info", params={"filter": "active"})
    net = info["connection_status"]
    stats = [{"label": "↓", "value": rate(info["dl_info_speed"]), "tone": "info"},
             {"label": "↑", "value": rate(info["up_info_speed"])},
             {"label": "Active", "value": len(active)},
             {"label": "Net", "value": net, "tone": {"connected": "good", "firewalled": "warn"}.get(net, "bad")}]
    status, reason = ("degraded", "no connectivity (VPN down?)") if net == "disconnected" else ("up", "")
    downloading = await get_json(_client, "/api/v2/torrents/info",
                                 params={"filter": "downloading", "sort": "added_on", "reverse": "true"})
    rows = [[t["name"], f'{t["progress"] * 100:.0f}%', "∞" if t["eta"] >= 8640000 else duration(t["eta"]), rate(t["dlspeed"])]
            for t in downloading[:25]]
    queue = card("download_queue", status="up", stats=[{"label": "Downloading", "value": len(downloading), "tone": "info"}],
                 table={"columns": ["Name", "Progress", "ETA", "Speed"], "rows": rows, "empty": "Queue empty"}, interval=INTERVAL,
                 **CARDS["download_queue"])
    return [card("qbittorrent", status=status, reason=reason, stats=stats, interval=INTERVAL, **CARDS["qbittorrent"]), queue]
