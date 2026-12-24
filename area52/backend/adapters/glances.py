"""homesrv system card (Glances + host GPU export) and container-state cards."""
import asyncio
import json
from pathlib import Path

import httpx

from ..cards import card, lan, stale
from ..fmt import pct, rate, size
from ._http import get_json

INTERVAL = 10
BASE = "http://glances:61208/api/4"
GPU_FILE = Path("/host/exports/gpu.json")
GPU_STALE_S = 15 * 60
# vaultwarden is container-state too: area52 shares no network with it (tunnel isolation), and its
# healthcheck already curls /alive.
CONTAINERS = {"clamav": "clamav-daemon", "cloudflared": "cloudflared", "vaultwarden": "vaultwarden"}  # card id -> container name
CARDS = {
    "homesrv": {"title": "homesrv", "icon": "glances.png", "link": lan("glances")},
    "clamav": {"title": "ClamAV", "icon": ""},
    "vaultwarden": {"title": "Vaultwarden", "icon": "vaultwarden.png", "link": lan("vault")},
    "cloudflared": {"title": "Cloudflare Tunnel", "icon": "cloudflared.png"},
    "containers": {"title": "Containers", "icon": "docker.png"},
    "glances_detail": {"title": "homesrv detail", "icon": "glances.png", "link": lan("glances")},
    "top_procs": {"title": "Top processes", "icon": "glances.png", "wide": False},
}


def short_uptime(text):
    days, _, clock = text.rpartition(", ")
    hours = int(clock.split(":")[0])
    return f"{days.split()[0]}d {hours}h" if days else f"{hours}h"


def read_gpu():
    try:
        data = json.loads(GPU_FILE.read_text())
    except (OSError, ValueError):
        return None
    if stale(data.get("generated"), GPU_STALE_S):
        return None
    return data


def cpu_package_temp(sensors):
    return next((s["value"] for s in sensors if s.get("label") == "Package id 0"), None)


def homesrv_card(ql, uptime, gpu, sensors=(), fs=None):
    stats = [
        {"label": "CPU", "value": pct(ql["cpu"]), "tone": "warn" if ql["cpu"] >= 85 else "neutral", "spark": "cpu_pct"},
        {"label": "RAM", "value": pct(ql["mem"]), "tone": "warn" if ql["mem"] >= 90 else "neutral", "spark": "ram_pct"},
    ]
    if gpu and "util" in gpu:
        stats.append({"label": "GPU", "value": pct(gpu["util"]), "tone": "info"})
    stats.append({"label": "Uptime", "value": short_uptime(uptime)})
    metrics = {"cpu_pct": ql["cpu"], "ram_pct": ql["mem"], "load1": ql.get("load"), "swap_pct": ql.get("swap"),
               "cpu_temp": cpu_package_temp(sensors)}
    if gpu:
        metrics |= {"gpu_pct": gpu.get("util"), "gpu_temp": gpu.get("temp")}
    metrics = {k: v for k, v in metrics.items() if isinstance(v, (int, float))}
    if fs and isinstance(fs[0].get("free"), (int, float)):
        metrics["disk_free_bytes"] = fs[0]["free"]
    return card("homesrv", status="up", stats=stats, interval=INTERVAL, metrics=metrics, **CARDS["homesrv"])


def container_card(cid, containers):
    c = next((x for x in containers if x["name"] == CONTAINERS[cid]), None)
    if c is None:
        return card(cid, status="down", reason="container not found", interval=INTERVAL, **CARDS[cid])
    status = {"running": "up", "healthy": "up", "unhealthy": "degraded"}.get(c["status"], "down")
    return card(cid, status=status, reason="" if status == "up" else f"container {c['status']}",
                stats=[{"label": "State", "value": c["status"]}, {"label": "Up", "value": c["uptime"]}],
                interval=INTERVAL, **CARDS[cid])


def containers_card(containers):
    rows = [[c["name"], c["status"], c.get("uptime") or "—", f'{c.get("cpu_percent") or 0:.1f}%', size(c.get("memory_usage") or 0)]
            for c in sorted(containers, key=lambda c: c["name"])]
    running = sum(1 for c in containers if c["status"] in ("running", "healthy"))
    problem = sum(1 for c in containers if c["status"] not in ("running", "healthy"))
    stats = [{"label": "Running", "value": running, "tone": "good"},
             {"label": "Problem", "value": problem, "tone": "bad" if problem else "neutral"}]
    status, reason = ("degraded", f"{problem} not running/healthy") if problem else ("up", "")
    return card("containers", status=status, reason=reason, stats=stats, interval=INTERVAL,
                table={"columns": ["Name", "State", "Uptime", "CPU", "Mem"], "rows": rows}, **CARDS["containers"])


def detail_card(ql, sensors, gpu, disk=None):
    pkg = cpu_package_temp(sensors)
    stats = [{"label": "Load", "value": ql.get("load")}, {"label": "Swap", "value": pct(ql.get("swap", 0))},
             {"label": "CPU temp", "value": "—" if pkg is None else f"{pkg:.0f}°C"}]
    if gpu and "error" in gpu:  # exporter wrote a failure marker instead of readings
        stats.append({"label": "GPU", "value": "query failed", "tone": "bad"})
    elif gpu:
        stats += [{"label": "GPU temp", "value": f'{gpu["temp"]:.0f}°C'},
                  {"label": "VRAM", "value": f'{gpu["mem_used"]:.0f}/{gpu["mem_total"]:.0f} MB'}]
    if disk:
        stats += [{"label": "Disk read", "value": rate(disk.get("read_bytes_rate_per_sec") or 0)},
                  {"label": "Disk write", "value": rate(disk.get("write_bytes_rate_per_sec") or 0)}]
    rows = [[str(p["cpu_number"]), f'{p["total"]:.1f}%'] for p in ql.get("percpu", [])]
    return card("glances_detail", status="up", stats=stats, interval=INTERVAL,
                table={"columns": ["Core", "Use"], "rows": rows}, **CARDS["glances_detail"])


async def optional(client, path):
    try:
        data = await asyncio.wait_for(get_json(client, f"{BASE}/{path}"), 2)
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):  # non-essential: never take the homesrv cards down over one sub-endpoint
        return None
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else None


def top_procs_card(procs):
    if procs is None:
        return card("top_procs", status="unknown", reason="processlist unavailable", interval=INTERVAL, **CARDS["top_procs"])
    top = sorted(procs, key=lambda p: p.get("cpu_percent") or 0, reverse=True)[:5]
    # name only: cmdline can carry secrets (same lesson as Falco's "-p x")
    rows = [[str(p.get("name") or "?"), f'{p.get("cpu_percent") or 0:.1f}%', f'{p.get("memory_percent") or 0:.1f}%'] for p in top]
    return card("top_procs", status="up", interval=INTERVAL,
                table={"columns": ["Name", "CPU", "Mem"], "rows": rows}, **CARDS["top_procs"])


def busiest_disk(diskio):
    if not diskio:
        return None
    return max(diskio, key=lambda d: (d.get("read_bytes_rate_per_sec") or 0) + (d.get("write_bytes_rate_per_sec") or 0))


async def fetch(client, env):
    ql = await get_json(client, f"{BASE}/quicklook")
    uptime = await get_json(client, f"{BASE}/uptime")
    containers = await get_json(client, f"{BASE}/containers")
    sensors, procs, diskio, fs = await asyncio.gather(optional(client, "sensors"), optional(client, "processlist/top/20"),
                                                      optional(client, "diskio"), optional(client, "fs"))
    sensors = sensors or []
    gpu = read_gpu()
    return [homesrv_card(ql, uptime, gpu, sensors, fs), *(container_card(cid, containers) for cid in CONTAINERS),
            containers_card(containers), detail_card(ql, sensors, gpu, busiest_disk(diskio)), top_procs_card(procs)]
