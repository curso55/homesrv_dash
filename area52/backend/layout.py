"""Which cards appear on which tab, in which section, in which order (spec section 6)."""

TABS = {
    "dashboard": [
        ("SERVERS", ["homesrv", "udm", "gamingpc", "uptime_kuma", "backups"]),
        ("NETWORK", ["pihole", "dnssec", "myspeed", "ips", "ids", "wireguard"]),
        ("MEDIA STACK", ["qbittorrent", "sonarr", "radarr", "prowlarr", "jellyseerr"]),
        ("LIBRARY", ["jellyfin", "calibre_web", "lazylibrarian", "mylar3", "suwayomi"]),
        ("SECURITY", ["falco", "vaultwarden", "cloudflared", "clamav", "tunnel_isolation"]),
        ("OPERATIONS", ["jobs", "kuma_monitors", "images", "now_playing", "media_disk"]),
    ],
    "network": [
        ("CLIENTS", ["unifi_clients"]),
        ("WAN", ["wan_graph"]),
        ("DNS", ["pihole_blocked", "pihole_clients"]),
        ("THREATS", ["ips", "ids_feed"]),
        ("SPEED", ["speed_graph"]),
    ],
    "homelab": [
        ("CONTAINERS", ["containers"]),
        ("SYSTEM", ["glances_detail", "cpu_graph", "disk_graph", "top_procs"]),
        ("BACKUPS", ["backup_history"]),
        ("SECURITY", ["falco_feed"]),
    ],
    "media": [
        ("UPCOMING", ["calendar"]),
        ("DOWNLOADS", ["download_queue"]),
        ("REQUESTS", ["requests"]),
        ("RECENTLY ADDED", ["recently_added"]),
    ],
}
