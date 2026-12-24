"""MEDIA tab: upcoming releases from Sonarr + Radarr calendars (next 14 days)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from ..cards import card, lan
from . import arr
from ._http import get_json, need

INTERVAL = 600
META = {"calendar": {"title": "Upcoming (14 days)", "icon": "sonarr.png", "link": lan("sonarr")}}


def calendar_rows(eps, movies, start, end):
    rows = [(e.get("airDateUtc") or "", f'{(e.get("series") or {}).get("title", "?")} '
             f'S{e.get("seasonNumber", 0):02d}E{e.get("episodeNumber", 0):02d}', "episode") for e in eps]
    for m in movies:
        dates = [d for d in (m.get("digitalRelease"), m.get("physicalRelease"), m.get("inCinemas"))
                 if d and start <= d[:10] <= end]
        if dates:
            rows.append((min(dates)[:10], m.get("title", "?"), "movie"))
    rows.sort(key=lambda r: r[0])
    return [list(r) for r in rows[:40]]


async def _calendar(client, env):
    now = datetime.now(timezone.utc)
    start, end = now.strftime("%Y-%m-%d"), (now + timedelta(days=14)).strftime("%Y-%m-%d")
    params = {"start": start, "end": end}
    eps = await get_json(client, f"{arr.BASES['sonarr']}/calendar", headers={"X-Api-Key": need(env, "SONARR_KEY")},
                         params={**params, "includeSeries": "true"})
    movies = await get_json(client, f"{arr.BASES['radarr']}/calendar", headers={"X-Api-Key": need(env, "RADARR_KEY")},
                            params=params)
    rows = calendar_rows(eps, movies, start, end)
    return [card("calendar", status="up", stats=[{"label": "Next 14d", "value": len(rows), "tone": "info"}],
                 table={"columns": ["Date", "Title", "Type"], "rows": rows, "empty": "Nothing upcoming in 14 days"}, interval=INTERVAL, **META["calendar"])]


calendar = SimpleNamespace(__name__="media.calendar", INTERVAL=INTERVAL, CARDS=META, fetch=_calendar)
