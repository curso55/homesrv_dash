"""Latest MySpeed result, plus a history graph from the same fetch."""
from datetime import datetime

from ..cards import card, lan
from ._http import get_json

INTERVAL = 300
BASE = "http://myspeed:5216"
CARDS = {"myspeed": {"title": "MySpeed", "link": lan("speed")},
         "speed_graph": {"title": "Speed tests", "icon": "myspeed.png", "link": lan("speed")}}


def speed_graph(tests):
    pts = sorted(((int(datetime.fromisoformat(t["created"].replace("Z", "+00:00")).timestamp()), t) for t in tests),
                 key=lambda p: p[0])
    series = {"x": [p[0] for p in pts], "unit": "Mb/s",
              "lines": [{"label": "Down", "tone": "info", "values": [round(p[1]["download"], 1) for p in pts]},
                        {"label": "Up", "tone": "good", "values": [round(p[1]["upload"], 1) for p in pts]}]}
    return card("speed_graph", status="up", series=series, interval=INTERVAL, **CARDS["speed_graph"])


async def fetch(client, env):
    tests = await get_json(client, f"{BASE}/api/speedtests", params={"limit": 100})
    if not tests:
        return [card("myspeed", status="unknown", reason="no speed tests yet", interval=INTERVAL, **CARDS["myspeed"]),
                card("speed_graph", status="unknown", reason="no speed tests yet", interval=INTERVAL, **CARDS["speed_graph"])]
    t = tests[0]
    stats = [{"label": "Down", "value": f"{t['download']:.0f} Mb/s"},
             {"label": "Up", "value": f"{t['upload']:.0f} Mb/s"},
             {"label": "Ping", "value": f"{t['ping']:.0f} ms"}]
    return [card("myspeed", status="up", stats=stats, interval=INTERVAL, **CARDS["myspeed"]), speed_graph(tests)]
