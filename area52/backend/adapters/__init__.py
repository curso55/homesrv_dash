"""Every adapter the poller runs. Later tasks append their modules/namespaces here."""
from . import arr, backups, books, glances, graphs, hostexports, ids, jeeves, jellyfin, jellyseerr, media, myspeed, pihole, qbittorrent, reach, unifi, uptime_kuma

ADAPTERS = [glances, backups, myspeed, reach.gamingpc, reach.calibre_web, hostexports,
            arr.sonarr, arr.radarr, arr.prowlarr, jellyseerr, qbittorrent, jellyfin, media.calendar,
            books.lazylibrarian, books.mylar3, books.suwayomi, uptime_kuma, pihole, unifi, ids, graphs, jeeves]
