import json
import time
from datetime import datetime, timedelta, timezone

from backend.adapters import backups, glances, myspeed, reach
from tests.helpers import by_id, mock_client, run, stat


def iso_ago(seconds):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")

QL = {"cpu": 12.0, "mem": 91.0, "swap": 15.1, "load": 4.8}
CONTAINERS = [{"name": "clamav-daemon", "status": "healthy", "uptime": "a week"},
              {"name": "cloudflared", "status": "running", "uptime": "3 days"},
              {"name": "vaultwarden", "status": "healthy", "uptime": "3 days"},
              {"name": "caddy", "status": "running", "uptime": "2 hours"}]


def glances_client(containers=CONTAINERS):
    return mock_client({("GET", "/api/4/quicklook"): (200, QL),
                        ("GET", "/api/4/uptime"): (200, '"10 days, 5:01:06"'),  # Glances returns a JSON string
                        ("GET", "/api/4/containers"): (200, containers),
                        ("GET", "/api/4/sensors"): (200, [])})


def test_short_uptime():
    assert glances.short_uptime("10 days, 5:01:06") == "10d 5h"
    assert glances.short_uptime("1 day, 0:10:00") == "1d 0h"
    assert glances.short_uptime("5:01:06") == "5h"


def test_glances_homesrv_with_gpu(tmp_path, monkeypatch):
    gpu = tmp_path / "gpu.json"
    gpu.write_text(json.dumps({"util": 37.0, "mem_used": 27, "mem_total": 8192, "temp": 40}))
    monkeypatch.setattr(glances, "GPU_FILE", gpu)
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    cards = by_id(run(glances.fetch(glances_client(), {})))
    h = cards["homesrv"]
    assert h["status"] == "up"
    assert stat(h, "CPU") == "12%"
    assert stat(h, "RAM") == "91%"
    assert [s for s in h["stats"] if s["label"] == "RAM"][0]["tone"] == "warn"
    assert stat(h, "GPU") == "37%"
    assert stat(h, "Uptime") == "10d 5h"
    assert h["metrics"] == {"cpu_pct": 12.0, "ram_pct": 91.0, "load1": 4.8, "swap_pct": 15.1, "gpu_pct": 37.0, "gpu_temp": 40}
    assert [s.get("spark") for s in h["stats"][:2]] == ["cpu_pct", "ram_pct"]


def test_glances_stale_gpu_export_ignored(tmp_path, monkeypatch):
    gpu = tmp_path / "gpu.json"
    gpu.write_text(json.dumps({"util": 37.0, "mem_used": 27, "mem_total": 8192, "temp": 40,
                               "generated": iso_ago(20 * 60)}))
    monkeypatch.setattr(glances, "GPU_FILE", gpu)
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    h = by_id(run(glances.fetch(glances_client(), {})))["homesrv"]
    assert "GPU" not in [s["label"] for s in h["stats"]]


def test_glances_fresh_gpu_export_used(tmp_path, monkeypatch):
    gpu = tmp_path / "gpu.json"
    gpu.write_text(json.dumps({"util": 37.0, "mem_used": 27, "mem_total": 8192, "temp": 40,
                               "generated": iso_ago(60)}))
    monkeypatch.setattr(glances, "GPU_FILE", gpu)
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    h = by_id(run(glances.fetch(glances_client(), {})))["homesrv"]
    assert stat(h, "GPU") == "37%"


def test_glances_without_gpu_file(tmp_path, monkeypatch):
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "missing.json")
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    h = by_id(run(glances.fetch(glances_client(), {})))["homesrv"]
    assert "GPU" not in [s["label"] for s in h["stats"]]


def test_container_card_states(monkeypatch):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    assert by_id(run(glances.fetch(glances_client(), {})))["clamav"]["status"] == "up"
    unhealthy = [{"name": "clamav-daemon", "status": "unhealthy", "uptime": "1 hour"}]
    c = by_id(run(glances.fetch(glances_client(unhealthy), {})))["clamav"]
    assert (c["status"], c["reason"]) == ("degraded", "container unhealthy")
    c = by_id(run(glances.fetch(glances_client([]), {})))["clamav"]
    assert (c["status"], c["reason"]) == ("down", "container not found")
    cards = by_id(run(glances.fetch(glances_client(), {})))
    assert cards["cloudflared"]["status"] == "up"
    c = by_id(run(glances.fetch(glances_client([]), {})))["cloudflared"]
    assert (c["status"], c["reason"]) == ("down", "container not found")


STATS = {"gdrive_percent": 1.47, "local_disk_percent": 87.1, "gdrive_backups_gb": 42.94, "updated": "2026-09-26T21:00:32-04:00"}


def backups_client():
    return mock_client({("GET", "/stats.json"): (200, STATS)})


def test_backups_ok(tmp_path, monkeypatch):
    exp = tmp_path / "backups.json"
    now = time.time()
    exp.write_text(json.dumps({"units": {"homelab-backup": {"result": "success", "finished": int(now - 3 * 3600)},
                                         "vaultwarden-backup": {"result": "success", "finished": int(now - 3600)}}}))
    monkeypatch.setattr(backups, "EXPORT_FILE", exp)
    monkeypatch.setattr(backups, "BASE", "http://test")
    c = run(backups.fetch(backups_client(), {}))[0]
    assert c["status"] == "up"
    assert stat(c, "Last run") == "3h 0m ago"
    assert stat(c, "Drive") == "1%"
    assert stat(c, "Disk") == "87%"
    assert [s for s in c["stats"] if s["label"] == "Disk"][0]["tone"] == "warn"
    assert c["metrics"] == {"disk_pct": 87.1}


def test_backups_failed_unit_degrades(tmp_path, monkeypatch):
    exp = tmp_path / "backups.json"
    exp.write_text(json.dumps({"units": {"homelab-backup": {"result": "exit-code", "finished": int(time.time())}}}))
    monkeypatch.setattr(backups, "EXPORT_FILE", exp)
    monkeypatch.setattr(backups, "BASE", "http://test")
    c = run(backups.fetch(backups_client(), {}))[0]
    assert (c["status"], c["reason"]) == ("degraded", "homelab-backup: exit-code")


def test_backups_too_old_degrades(tmp_path, monkeypatch):
    exp = tmp_path / "backups.json"
    exp.write_text(json.dumps({"units": {"homelab-backup": {"result": "success", "finished": int(time.time() - 30 * 3600)}}}))
    monkeypatch.setattr(backups, "EXPORT_FILE", exp)
    monkeypatch.setattr(backups, "BASE", "http://test")
    c = run(backups.fetch(backups_client(), {}))[0]
    assert (c["status"], c["reason"]) == ("degraded", "last backup over 26h ago")


def test_backups_stale_export_degrades(tmp_path, monkeypatch):
    exp = tmp_path / "backups.json"
    now = time.time()
    exp.write_text(json.dumps({"units": {"homelab-backup": {"result": "success", "finished": int(now - 3600)}},
                               "generated": iso_ago(20 * 60)}))
    monkeypatch.setattr(backups, "EXPORT_FILE", exp)
    monkeypatch.setattr(backups, "BASE", "http://test")
    c = run(backups.fetch(backups_client(), {}))[0]
    assert (c["status"], c["reason"]) == ("degraded", "backup status export stale")


def test_backups_fresh_export_ok(tmp_path, monkeypatch):
    exp = tmp_path / "backups.json"
    now = time.time()
    exp.write_text(json.dumps({"units": {"homelab-backup": {"result": "success", "finished": int(now - 3600)}},
                               "generated": iso_ago(60)}))
    monkeypatch.setattr(backups, "EXPORT_FILE", exp)
    monkeypatch.setattr(backups, "BASE", "http://test")
    c = run(backups.fetch(backups_client(), {}))[0]
    assert c["status"] == "up"


def test_backups_missing_export_degrades(tmp_path, monkeypatch):
    monkeypatch.setattr(backups, "EXPORT_FILE", tmp_path / "nope.json")
    monkeypatch.setattr(backups, "BASE", "http://test")
    c = run(backups.fetch(backups_client(), {}))[0]
    assert (c["status"], c["reason"]) == ("degraded", "backup status export missing")


def test_myspeed(monkeypatch):
    monkeypatch.setattr(myspeed, "BASE", "http://test")
    client = mock_client({("GET", "/api/speedtests"): (200, [{"ping": 19, "download": 600.76, "upload": 106.41,
                                                               "created": "2026-09-27T01:00:00.000Z"}])})
    c = run(myspeed.fetch(client, {}))[0]
    assert (stat(c, "Down"), stat(c, "Up"), stat(c, "Ping")) == ("601 Mb/s", "106 Mb/s", "19 ms")


def test_myspeed_empty(monkeypatch):
    monkeypatch.setattr(myspeed, "BASE", "http://test")
    c = run(myspeed.fetch(mock_client({("GET", "/api/speedtests"): (200, [])}), {}))[0]
    assert (c["status"], c["reason"]) == ("unknown", "no speed tests yet")


def test_reach_http_up_and_down():
    client = mock_client({("GET", "/alive"): (200, "ok")})
    up = run(reach.http_card(client, "calibre_web", "http://test/alive"))
    assert up["status"] == "up"
    down = run(reach.http_card(mock_client({("GET", "/alive"): (503, "x")}), "calibre_web", "http://test/alive"))
    assert (down["status"], down["reason"]) == ("down", "HTTP 503")


def test_reach_tcp_closed_port():
    c = run(reach.tcp_card("gamingpc", "127.0.0.1", 9, timeout=0.5))  # discard port: closed on any sane host
    assert c["status"] == "down"
    assert c["reason"] in ("ConnectionRefusedError", "timeout", "OSError")


def test_reach_tcp_off_status():
    c = run(reach.tcp_card("gamingpc", "127.0.0.1", 9, timeout=0.5, off="unknown"))
    assert c["status"] == "unknown" and c["reason"]


def test_glances_sensors_failure_is_non_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "missing.json")
    client = mock_client({("GET", "/api/4/quicklook"): (200, QL),
                          ("GET", "/api/4/uptime"): (200, '"10 days, 5:01:06"'),
                          ("GET", "/api/4/containers"): (200, CONTAINERS),
                          ("GET", "/api/4/sensors"): (500, {"error": "boom"})})
    cards = by_id(run(glances.fetch(client, {})))
    assert {"homesrv", "clamav", "cloudflared", "vaultwarden", "containers", "glances_detail"} <= set(cards)
    assert all(c["status"] == "up" for cid, c in cards.items() if cid != "top_procs")
    assert cards["top_procs"]["status"] == "unknown"
    assert stat(cards["glances_detail"], "CPU temp") == "—"


def test_adapters_registered():
    from backend.adapters import ADAPTERS
    names = {getattr(a, "__name__", "") for a in ADAPTERS}
    assert {"backend.adapters.glances", "backend.adapters.backups", "backend.adapters.myspeed",
            "reach.gamingpc", "reach.calibre_web"} <= names
    assert "reach.vaultwarden" not in names


def test_glances_gpu_error_export_does_not_blank_cards(tmp_path, monkeypatch):
    gpu = tmp_path / "gpu.json"
    gpu.write_text(json.dumps({"error": "CalledProcessError", "generated": iso_ago(60)}))
    monkeypatch.setattr(glances, "GPU_FILE", gpu)
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    cards = by_id(run(glances.fetch(glances_client(), {})))
    assert cards["homesrv"]["status"] == "up"
    assert stat(cards["glances_detail"], "GPU") == "query failed"
