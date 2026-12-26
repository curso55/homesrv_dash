#!/usr/bin/env bash
# One-time vendoring of fonts + icons so the page needs no CDN at runtime.
set -euo pipefail
cd "$(dirname "$0")/../frontend"

FS=https://cdn.jsdelivr.net/npm/@fontsource
mkdir -p fonts icons
curl -fsSL -o fonts/fira-sans-400.woff2 "$FS/fira-sans@5/files/fira-sans-latin-400-normal.woff2"
curl -fsSL -o fonts/fira-sans-600.woff2 "$FS/fira-sans@5/files/fira-sans-latin-600-normal.woff2"
curl -fsSL -o fonts/fira-code-400.woff2 "$FS/fira-code@5/files/fira-code-latin-400-normal.woff2"

ICONS=https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png
missing=()
# name[:upstream-name]; falco, clamav, jobs and iventoy have no upstream icon (the page draws a letter instead)
for spec in glances unifi windows:microsoft-windows uptime-kuma google-drive docker:docker-moby pi-hole unbound myspeed wireguard \
            qbittorrent sonarr radarr prowlarr jellyseerr jellyfin calibre-web lazylibrarian mylar suwayomi \
            vaultwarden:vaultwarden-light cloudflared claude:claude-ai gemini:google-gemini caddy gluetun flaresolverr; do
  name=${spec%%:*}; src=${spec#*:}
  curl -fsSL -o "icons/$name.png" "$ICONS/$src.png" 2>/dev/null || { rm -f "icons/$name.png"; missing+=("$name"); continue; }
  convert "icons/$name.png" -resize 56x56 -strip "PNG8:icons/$name.png"  # shown at 28px or less
done
echo "missing icons (letter fallback): ${missing[*]:-none}"

UPLOT=https://cdn.jsdelivr.net/npm/uplot@1.6.31/dist
mkdir -p vendor
curl -fsSL -o vendor/uPlot.iife.min.js "$UPLOT/uPlot.iife.min.js"
curl -fsSL -o vendor/uPlot.min.css "$UPLOT/uPlot.min.css"
