#!/usr/bin/env bash
# One-time vendoring of fonts + icons so the page needs no CDN at runtime.
set -euo pipefail
cd "$(dirname "$0")/../frontend"

FS=https://cdn.jsdelivr.net/npm/@fontsource
curl -fsSL -o fonts/inter-400.woff2  "$FS/inter@5/files/inter-latin-400-normal.woff2"
curl -fsSL -o fonts/inter-600.woff2  "$FS/inter@5/files/inter-latin-600-normal.woff2"
curl -fsSL -o fonts/jbmono-500.woff2 "$FS/jetbrains-mono@5/files/jetbrains-mono-latin-500-normal.woff2"

ICONS=https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png
missing=()
# name[:upstream-name]; falco, clamav, jobs and iventoy have no upstream icon (cards set icon "", the iVentoy tile is a letter)
for spec in glances unifi windows:microsoft-windows uptime-kuma google-drive docker pi-hole unbound myspeed wireguard \
            qbittorrent sonarr radarr prowlarr jellyseerr jellyfin calibre-web lazylibrarian mylar suwayomi \
            vaultwarden cloudflared claude:claude-ai gemini:google-gemini; do
  name=${spec%%:*}; src=${spec#*:}
  curl -fsSL -o "icons/$name.png" "$ICONS/$src.png" 2>/dev/null || { rm -f "icons/$name.png"; missing+=("$name"); }
done
echo "missing icons (letter fallback): ${missing[*]:-none}"

UPLOT=https://cdn.jsdelivr.net/npm/uplot@1.6.31/dist
mkdir -p vendor
curl -fsSL -o vendor/uPlot.iife.min.js "$UPLOT/uPlot.iife.min.js"
curl -fsSL -o vendor/uPlot.min.css "$UPLOT/uPlot.min.css"
