from backend.adapters import arr, jellyfin, jellyseerr, media, qbittorrent
from backend.adapters._http import LoginGate
from tests.helpers import by_id, mock_client, run, stat

ENV = {"SONARR_KEY": "k", "RADARR_KEY": "k", "JELLYSEERR_KEY": "k", "JELLYFIN_KEY": "k", "QBIT_USER": "u", "QBIT_PASS": "p"}


def test_calendar_rows():
    eps = [{"airDateUtc": "2026-09-29T01:00:00Z", "seasonNumber": 2, "episodeNumber": 5, "series": {"title": "Show"}}]
    movies = [{"title": "Film", "inCinemas": "2025-01-01T00:00:00Z", "digitalRelease": "2026-09-28T00:00:00Z"}]
    rows = media.calendar_rows(eps, movies, "2026-09-27", "2026-10-11")
    assert rows == [["2026-09-28", "Film", "movie"], ["2026-09-29T01:00:00Z", "Show S02E05", "episode"]]


def test_calendar_card(monkeypatch):
    monkeypatch.setitem(arr.BASES, "sonarr", "http://test/sonarr")
    monkeypatch.setitem(arr.BASES, "radarr", "http://test/radarr")
    client = mock_client({("GET", "/sonarr/calendar"): (200, []), ("GET", "/radarr/calendar"): (200, [])})
    c = run(media.calendar.fetch(client, ENV))[0]
    assert (c["id"], c["status"], c["table"]["rows"]) == ("calendar", "up", [])


def test_download_queue(monkeypatch):
    routes = {("GET", "/api/v2/transfer/info"): (200, {"dl_info_speed": 0, "up_info_speed": 0, "connection_status": "connected"}),
              ("GET", "/api/v2/torrents/info"): (200, [{"name": "Example.S01E01", "progress": 0.634, "eta": 240, "dlspeed": 2_000_000},
                                                       {"name": "Stalled", "progress": 0.1, "eta": 8640000, "dlspeed": 0}])}
    monkeypatch.setattr(qbittorrent, "_client", mock_client(routes))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate())
    q = by_id(run(qbittorrent.fetch(None, ENV)))["download_queue"]
    assert q["table"]["rows"] == [["Example.S01E01", "63%", "4m", "2.0 MB/s"], ["Stalled", "10%", "∞", "0 B/s"]]


REQS = {"results": [
    {"id": 1, "status": 1, "createdAt": "2026-09-26T12:00:00.000Z", "media": {"mediaType": "movie", "tmdbId": 11},
     "requestedBy": {"displayName": "alice"}},
    {"id": 2, "status": 2, "createdAt": "2026-09-25T12:00:00.000Z", "media": {"mediaType": "tv", "tmdbId": 22},
     "requestedBy": {"displayName": "sam"}}]}


def test_requests_card(monkeypatch):
    monkeypatch.setattr(jellyseerr, "BASE", "http://test")
    monkeypatch.setattr(jellyseerr, "_titles", {})
    client = mock_client({("GET", "/api/v1/request/count"): (200, {"pending": 1, "approved": 1, "available": 0}),
                          ("GET", "/api/v1/request"): (200, REQS),
                          ("GET", "/api/v1/movie/11"): (200, {"title": "A Film"}),
                          ("GET", "/api/v1/tv/22"): (200, {"name": "A Show"})})
    r = by_id(run(jellyseerr.fetch(client, ENV)))["requests"]
    assert r["table"]["rows"] == [["A Film", "alice", "pending", "2026-09-26T12:00:00.000Z"],
                                  ["A Show", "sam", "approved", "2026-09-25T12:00:00.000Z"]]


def test_request_titles_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(jellyseerr, "BASE", "http://test")
    monkeypatch.setattr(jellyseerr, "_titles", {})
    routes = {("GET", "/api/v1/request/count"): (200, {"pending": 0, "approved": 0, "available": 0}),
              ("GET", "/api/v1/request"): (200, REQS),
              ("GET", "/api/v1/movie/11"): (200, {"title": "A Film"}),
              ("GET", "/api/v1/tv/22"): (200, {"name": "A Show"})}
    client = mock_client(routes, calls)
    run(jellyseerr.fetch(client, ENV))
    run(jellyseerr.fetch(client, ENV))
    assert calls.count(("GET", "/api/v1/movie/11")) == 1
    assert calls.count(("GET", "/api/v1/tv/22")) == 1


def test_status_covers_failed_and_completed(monkeypatch):
    monkeypatch.setattr(jellyseerr, "BASE", "http://test")
    monkeypatch.setattr(jellyseerr, "_titles", {})
    reqs = {"results": [
        {"id": 3, "status": 4, "createdAt": "2026-09-24T12:00:00.000Z", "media": {"mediaType": "movie", "tmdbId": 33},
         "requestedBy": {"displayName": "alice"}},
        {"id": 4, "status": 5, "createdAt": "2026-09-23T12:00:00.000Z", "media": {"mediaType": "movie", "tmdbId": 44},
         "requestedBy": {"displayName": "alice"}}]}
    client = mock_client({("GET", "/api/v1/request/count"): (200, {"pending": 0, "approved": 0, "available": 0}),
                          ("GET", "/api/v1/request"): (200, reqs),
                          ("GET", "/api/v1/movie/33"): (200, {"title": "X"}),
                          ("GET", "/api/v1/movie/44"): (200, {"title": "Y"})})
    r = by_id(run(jellyseerr.fetch(client, ENV)))["requests"]
    statuses = [row[2] for row in r["table"]["rows"]]
    assert statuses == ["failed", "completed"]
    assert "?" not in statuses


def test_title_lookup_failure_is_non_fatal(monkeypatch):
    monkeypatch.setattr(jellyseerr, "BASE", "http://test")
    monkeypatch.setattr(jellyseerr, "_titles", {})
    calls = []
    routes = {("GET", "/api/v1/request/count"): (200, {"pending": 0, "approved": 1, "available": 0}),
              ("GET", "/api/v1/request"): (200, REQS),
              ("GET", "/api/v1/movie/11"): (404, {"message": "not found"}),
              ("GET", "/api/v1/tv/22"): (200, {"name": "A Show"})}
    client = mock_client(routes, calls)
    cards = by_id(run(jellyseerr.fetch(client, ENV)))
    assert cards["jellyseerr"]["status"] == "up"
    r = cards["requests"]
    assert r["status"] == "up"
    assert r["table"]["rows"][0][0] == "?"
    assert r["table"]["rows"][1][0] == "A Show"
    assert ("movie", 11) not in jellyseerr._titles  # not cached, so it retries next poll
    # a later successful lookup for the same key is cached
    client2 = mock_client({("GET", "/api/v1/movie/11"): (200, {"title": "Now Found"})}, calls)
    title = run(jellyseerr._title(client2, {}, {"mediaType": "movie", "tmdbId": 11}))
    assert title == "Now Found"
    assert jellyseerr._titles[("movie", 11)] == "Now Found"


def test_recently_added(monkeypatch):
    monkeypatch.setattr(jellyfin, "BASE", "http://test")
    items = {"Items": [
        {"Name": "Pilot", "Type": "Episode", "SeriesName": "Show", "ParentIndexNumber": 1, "IndexNumber": 1,
         "DateCreated": "2026-09-26T12:34:56.1234567Z"},
        {"Name": "Film", "Type": "Movie", "DateCreated": "2026-09-25T08:00:00.0000000Z"}]}
    client = mock_client({("GET", "/Items/Counts"): (200, {"MovieCount": 1, "SeriesCount": 1, "EpisodeCount": 1}),
                          ("GET", "/Sessions"): (200, []), ("GET", "/Items"): (200, items)})
    f = by_id(run(jellyfin.fetch(client, ENV)))["recently_added"]
    assert f["feed"] == [{"time": "2026-09-26T12:34:56Z", "text": "Show S01E01 · Pilot"},
                         {"time": "2026-09-25T08:00:00Z", "text": "Film"}]


def test_recently_added_missing_date(monkeypatch):
    monkeypatch.setattr(jellyfin, "BASE", "http://test")
    items = {"Items": [{"Name": "Film", "Type": "Movie"}]}
    client = mock_client({("GET", "/Items/Counts"): (200, {"MovieCount": 1, "SeriesCount": 0, "EpisodeCount": 0}),
                          ("GET", "/Sessions"): (200, []), ("GET", "/Items"): (200, items)})
    f = by_id(run(jellyfin.fetch(client, ENV)))["recently_added"]
    assert f["feed"] == [{"time": "", "text": "Film"}]


def test_now_playing_card():
    sessions = [{"UserName": "alice", "NowPlayingItem": {"Type": "Episode", "SeriesName": "Band of Brothers",
                 "ParentIndexNumber": 1, "IndexNumber": 3, "Name": "Carentan", "RunTimeTicks": 1000},
                 "PlayState": {"PositionTicks": 250}, "TranscodingInfo": {"x": 1}},
                {"UserName": "idle"}]
    c = jellyfin.now_playing_card(sessions)
    assert c["table"]["rows"] == [["alice", "Band of Brothers S01E03 · Carentan", "25%", "yes"]]
    assert c["table"]["empty"] == "Nothing playing" and c["wide"] is False
    assert jellyfin.now_playing_card([])["table"]["rows"] == []


def test_download_queue_empty_text(monkeypatch):
    routes = {("GET", "/api/v2/transfer/info"): (200, {"dl_info_speed": 0, "up_info_speed": 0, "connection_status": "connected"}),
              ("GET", "/api/v2/torrents/info"): (200, [])}
    monkeypatch.setattr(qbittorrent, "_client", mock_client(routes))
    monkeypatch.setattr(qbittorrent, "_gate", LoginGate())
    q = by_id(run(qbittorrent.fetch(None, ENV)))["download_queue"]
    assert q["table"]["empty"] == "Queue empty"


def test_calendar_empty_text(monkeypatch):
    monkeypatch.setitem(arr.BASES, "sonarr", "http://test/sonarr")
    monkeypatch.setitem(arr.BASES, "radarr", "http://test/radarr")
    client = mock_client({("GET", "/sonarr/calendar"): (200, []), ("GET", "/radarr/calendar"): (200, [])})
    c = run(media.calendar.fetch(client, ENV))[0]
    assert c["table"]["empty"] == "Nothing upcoming in 14 days"


def test_requests_empty_text(monkeypatch):
    monkeypatch.setattr(jellyseerr, "BASE", "http://test")
    monkeypatch.setattr(jellyseerr, "_titles", {})
    client = mock_client({("GET", "/api/v1/request/count"): (200, {"pending": 0, "approved": 0, "available": 0}),
                          ("GET", "/api/v1/request"): (200, {"results": []})})
    r = by_id(run(jellyseerr.fetch(client, ENV)))["requests"]
    assert r["table"]["empty"] == "No requests"
