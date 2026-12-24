# homesrv webstack

Config-as-code for the Docker Compose stack running on `homesrv` —
Caddy reverse proxy fronting internal `*.area52.lan`
services, plus Uptime Kuma, MySpeed, and Glances.

Runtime data (`data/`, `config/`) and secrets (`*.env`) are git-ignored — see
`.gitignore`. This is a cleaned public snapshot, not the live setup: the compose
file and Caddyfile are older than what runs today and leave AREA52 out.

## Layout

- **`area52/`** — source of the AREA52 dashboard, the current landing page. It
  has no login of its own, so run it only behind a proxy that restricts access
- **`Caddyfile`** — reverse proxy routing for `*.area52.lan` subdomains
- **`docker-compose.yml`** — the stack itself (Caddy, Uptime Kuma, MySpeed,
  Glances)
- **`scripts/`** — `factorio_status.py` / `update_check.py`, leftover from the
  old Homepage dashboard's custom widgets. No longer wired to cron (the jobs
  errored after Homepage's config dir was removed) — kept for reference only
- **`dashboard-cli/`** — a standalone terminal system-info tool (ANSI-colored
  CLI output), unrelated to the web dashboard or any of the above; run
  manually, not a service

## Deploying a change

```bash
cd ~/homesrv_webstack
docker compose up -d --force-recreate <service>
```

`restart` alone doesn't pick up bind-mount or env changes reliably.
