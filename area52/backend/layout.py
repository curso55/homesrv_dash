"""Which cards appear on which tab, in which section, in which order (spec section 6)."""

TABS = {
    "dashboard": [
        ("Servers", ["homesrv", "udm", "gamingpc", "uptime_kuma", "backups"]),
        ("Network", ["pihole", "dnssec", "myspeed", "ips", "ids", "wireguard"]),
        ("Media stack", ["qbittorrent", "sonarr", "radarr", "prowlarr", "jellyseerr"]),
        ("Library", ["jellyfin", "calibre_web", "lazylibrarian", "mylar3", "suwayomi"]),
        ("Security", ["falco", "vaultwarden", "cloudflared", "clamav", "tunnel_isolation"]),
        ("Operations", ["jobs", "kuma_monitors", "images", "now_playing", "media_disk", "containers"]),
    ],
    "network": [
        ("Clients", ["unifi_clients"]),
        ("WAN", ["wan_graph"]),
        ("DNS", ["pihole_blocked", "pihole_clients"]),
        ("Threats", ["ips", "ids_feed"]),
        ("Speed", ["speed_graph"]),
    ],
    "homelab": [
        ("Containers", ["containers"]),
        ("System", ["glances_detail", "cpu_graph", "disk_graph", "top_procs"]),
        ("Backups", ["backup_history"]),
        ("Security", ["falco_feed"]),
    ],
    "media": [
        ("Upcoming", ["calendar"]),
        ("Downloads", ["download_queue"]),
        ("Requests", ["requests"]),
        ("Recently added", ["recently_added"]),
    ],
    "pihole": [("Pi-hole", ["pihole", "dnssec"])],
    "jeeves": [("Jeeves", ["jeeves"])],
}
