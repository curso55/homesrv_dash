"""Jellyfin library counts + active streams + recently added feed."""
from ..cards import card, lan
from ._http import get_json, need

INTERVAL = 120
BASE = "http://host.docker.internal:8096"
CARDS = {"jellyfin": {"title": "Jellyfin", "link": lan("media")},
         "recently_added": {"title": "Recently added", "icon": "jellyfin.png", "link": lan("media")},
         "now_playing": {"title": "Now playing", "icon": "jellyfin.png", "link": lan("media"), "wide": False}}


def item_text(i):
    if i.get("Type") == "Episode":
        return f'{i.get("SeriesName", "?")} S{i.get("ParentIndexNumber") or 0:02d}E{i.get("IndexNumber") or 0:02d} · {i.get("Name", "?")}'
    return i.get("Name", "?")


def now_playing_card(sessions):
    rows = []
    for s in sessions:
        item = s.get("NowPlayingItem")
        if not item:
            continue
        pos, total = (s.get("PlayState") or {}).get("PositionTicks") or 0, item.get("RunTimeTicks") or 0
        rows.append([s.get("UserName") or "—", item_text(item), f"{pos / total * 100:.0f}%" if total else "—",
                     "yes" if s.get("TranscodingInfo") else "no"])
    return card("now_playing", status="up", interval=INTERVAL, **CARDS["now_playing"],
                table={"columns": ["User", "Title", "Progress", "Transcode"], "rows": rows, "empty": "Nothing playing"})


async def fetch(client, env):
    h = {"Authorization": f'MediaBrowser Token="{need(env, "JELLYFIN_KEY")}"'}
    counts = await get_json(client, f"{BASE}/Items/Counts", headers=h)
    sessions = await get_json(client, f"{BASE}/Sessions", headers=h)
    streams = sum(1 for s in sessions if "NowPlayingItem" in s)
    stats = [{"label": "Movies", "value": counts["MovieCount"]},
             {"label": "Series", "value": counts["SeriesCount"]},
             {"label": "Streams", "value": streams, "tone": "info" if streams else "neutral"}]
    latest = await get_json(client, f"{BASE}/Items", headers=h, params={
        "SortBy": "DateCreated", "SortOrder": "Descending", "Limit": 15, "Recursive": "true",
        "IncludeItemTypes": "Movie,Episode", "Fields": "DateCreated"})
    feed = [{"time": dc[:19] + "Z" if (dc := i.get("DateCreated") or "") else "", "text": item_text(i)}
            for i in latest.get("Items", [])]
    recent = card("recently_added", status="up", feed=feed, interval=INTERVAL, **CARDS["recently_added"])
    return [card("jellyfin", status="up", stats=stats, interval=INTERVAL, **CARDS["jellyfin"]), recent, now_playing_card(sessions)]
