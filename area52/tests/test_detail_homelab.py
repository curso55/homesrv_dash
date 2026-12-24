import json
from datetime import datetime, timezone

from backend.adapters import glances, hostexports
from backend.cards import iso
from hostexport import export
from tests.helpers import by_id, mock_client, run, stat

QL = {"cpu": 12.0, "mem": 40.0, "swap": 15.1, "load": 4.8,
      "percpu": [{"cpu_number": 0, "total": 10.0}, {"cpu_number": 1, "total": 30.5}]}
CONTAINERS = [{"name": "caddy", "status": "running", "uptime": "2 hours", "cpu_percent": 0.5, "memory_usage": 50_000_000},
              {"name": "clamav-daemon", "status": "unhealthy", "uptime": "a week", "cpu_percent": 1.25, "memory_usage": 1_200_000_000}]
SENSORS = [{"label": "Package id 0", "value": 35, "unit": "C"}, {"label": "Core 0", "value": 29, "unit": "C"}]


def client():
    return mock_client({("GET", "/api/4/quicklook"): (200, QL), ("GET", "/api/4/uptime"): (200, '"1 day, 2:00:00"'),
                        ("GET", "/api/4/containers"): (200, CONTAINERS), ("GET", "/api/4/sensors"): (200, SENSORS)})


def test_containers_card(tmp_path, monkeypatch):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "none.json")
    c = by_id(run(glances.fetch(client(), {})))["containers"]
    assert c["table"]["columns"] == ["Name", "State", "Uptime", "CPU", "Mem"]
    assert c["table"]["rows"][0] == ["caddy", "running", "2 hours", "0.5%", "50.0 MB"]
    assert (c["status"], c["reason"]) == ("degraded", "1 not running/healthy")
    assert (stat(c, "Running"), stat(c, "Problem")) == (1, 1)


def test_containers_card_restarting_is_degraded(tmp_path, monkeypatch):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "none.json")
    restarting = [{"name": "caddy", "status": "running", "uptime": "2 hours", "cpu_percent": 0.5, "memory_usage": 1},
                  {"name": "clamav-daemon", "status": "restarting", "uptime": "1 min", "cpu_percent": 0.1, "memory_usage": 1}]
    client = mock_client({("GET", "/api/4/quicklook"): (200, QL), ("GET", "/api/4/uptime"): (200, '"1 day, 2:00:00"'),
                          ("GET", "/api/4/containers"): (200, restarting), ("GET", "/api/4/sensors"): (200, SENSORS)})
    c = by_id(run(glances.fetch(client, {})))["containers"]
    assert (c["status"], c["reason"]) == ("degraded", "1 not running/healthy")
    assert (stat(c, "Running"), stat(c, "Problem")) == (1, 1)


def test_glances_detail(tmp_path, monkeypatch):
    gpu = tmp_path / "gpu.json"
    gpu.write_text(json.dumps({"util": 5.0, "mem_used": 2048.0, "mem_total": 8192.0, "temp": 41.0,
                               "generated": iso(datetime.now(timezone.utc))}))
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", gpu)
    d = by_id(run(glances.fetch(client(), {})))["glances_detail"]
    assert (stat(d, "Load"), stat(d, "Swap"), stat(d, "CPU temp"), stat(d, "GPU temp"), stat(d, "VRAM")) == \
           (4.8, "15%", "35°C", "41°C", "2048/8192 MB")
    assert d["table"]["rows"] == [["0", "10.0%"], ["1", "30.5%"]]


JOURNAL = """2026-09-25T02:00:43-04:00 homesrv systemd[1695]: Finished homelab-backup.service - Homelab essentials backup.
2026-09-25T02:10:00-04:00 homesrv systemd[1695]: vaultwarden-backup.service: Failed with result 'exit-code'.
2026-09-26T00:00:50-04:00 homesrv systemd[1695]: Finished vaultwarden-backup.service - Vaultwarden backup.
2026-09-26T02:00:51-04:00 homesrv systemd[1695]: Finished homelab-backup.service - Homelab essentials backup.
noise line
"""


def test_parse_backup_journal():
    assert export.parse_backup_journal(JOURNAL) == {"days": {
        "2026-09-25": {"homelab-backup": "ok", "vaultwarden-backup": "failed"},
        "2026-09-26": {"vaultwarden-backup": "ok", "homelab-backup": "ok"}}}


def write(dirpath, name, data):
    (dirpath / f"{name}.json").write_text(json.dumps({**data, "generated": iso(datetime.now(timezone.utc))}))


def test_backup_history_card(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    write(tmp_path, "backup_history", export.parse_backup_journal(JOURNAL))
    write(tmp_path, "falco", {"counts": {}, "events": []})
    write(tmp_path, "dnssec", {"signed_ad": True, "bogus_servfail": True})
    b = by_id(run(hostexports.fetch(None, {})))["backup_history"]
    assert b["table"]["rows"][0] == ["2026-09-26", "ok", "ok"]
    assert b["table"]["rows"][1] == ["2026-09-25", "ok", "FAILED"]
    assert (stat(b, "OK days"), stat(b, "Failed days")) == (1, 1)


def test_falco_feed_scrubbed(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    write(tmp_path, "falco", {"counts": {"Warning": 1}, "events": [
        {"time": "21:40:01", "priority": "Warning", "text": "cmdline=mysql -u root --password=hunter2 from 10.0.0.5"}]})
    write(tmp_path, "dnssec", {"signed_ad": True, "bogus_servfail": True})
    f = by_id(run(hostexports.fetch(None, {})))["falco_feed"]
    text = f["feed"][0]["text"]
    assert "hunter2" not in text and "10.0.0.5" not in text
    assert f["feed"][0]["tone"] == "warn" and f["feed"][0]["time"] == "21:40:01"


PROCS = [{"name": "dockerd", "cpu_percent": 4.5, "memory_percent": 0.3, "cmdline": ["dockerd", "--password", "hunter2"]},
         {"name": "python3", "cpu_percent": 9.0, "memory_percent": 1.2, "cmdline": ["python3", "x"]}]
DISKIO = [{"disk_name": "sda", "read_bytes_rate_per_sec": 2_000_000, "write_bytes_rate_per_sec": 500_000},
          {"disk_name": "sda1", "read_bytes_rate_per_sec": 1_000_000, "write_bytes_rate_per_sec": 0}]
FS = [{"mnt_point": "/etc/glances", "fs_type": "ext4", "size": 3.94e12, "free": 2.8e12, "used": 1.1e12, "percent": 28.6}]


def full_glances_client():
    return mock_client({("GET", "/api/4/quicklook"): (200, QL), ("GET", "/api/4/uptime"): (200, '"1 day, 0:10:00"'),
                        ("GET", "/api/4/containers"): (200, CONTAINERS), ("GET", "/api/4/sensors"): (200, SENSORS),
                        ("GET", "/api/4/processlist/top/20"): (200, PROCS), ("GET", "/api/4/diskio"): (200, DISKIO),
                        ("GET", "/api/4/fs"): (200, FS)})


def test_top_procs_never_carries_cmdline(tmp_path, monkeypatch):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "none.json")
    cards = by_id(run(glances.fetch(full_glances_client(), {})))
    t = cards["top_procs"]
    assert t["table"]["rows"][0] == ["python3", "9.0%", "1.2%"]
    assert "hunter2" not in json.dumps(t) and "cmdline" not in json.dumps(t)
    assert cards["homesrv"]["metrics"]["disk_free_bytes"] == 2.8e12
    assert stat(cards["glances_detail"], "Disk read") == "2.0 MB/s"


def test_optional_glances_endpoints_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "none.json")
    bare = mock_client({("GET", "/api/4/quicklook"): (200, QL), ("GET", "/api/4/uptime"): (200, '"1 day, 0:10:00"'),
                        ("GET", "/api/4/containers"): (200, CONTAINERS), ("GET", "/api/4/sensors"): (200, SENSORS)})
    cards = by_id(run(glances.fetch(bare, {})))  # no processlist/diskio/fs routes -> 404
    assert cards["top_procs"]["status"] == "unknown"
    assert "disk_free_bytes" not in cards["homesrv"]["metrics"]


def test_optional_endpoint_error_dict_degrades(monkeypatch, tmp_path):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "none.json")
    client = mock_client({("GET", "/api/4/quicklook"): (200, QL), ("GET", "/api/4/uptime"): (200, '"1 day, 0:10:00"'),
                          ("GET", "/api/4/containers"): (200, CONTAINERS), ("GET", "/api/4/sensors"): (200, SENSORS),
                          ("GET", "/api/4/processlist/top/20"): (200, {"error": "busy"}),
                          ("GET", "/api/4/diskio"): (200, {"error": "busy"}), ("GET", "/api/4/fs"): (200, {"error": "busy"})})
    cards = by_id(run(glances.fetch(client, {})))
    assert cards["homesrv"]["status"] == "up" and cards["top_procs"]["status"] == "unknown"


def test_optional_endpoint_non_json_degrades(monkeypatch, tmp_path):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "none.json")
    client = mock_client({("GET", "/api/4/quicklook"): (200, QL), ("GET", "/api/4/uptime"): (200, '"1 day, 0:10:00"'),
                          ("GET", "/api/4/containers"): (200, CONTAINERS), ("GET", "/api/4/sensors"): (200, SENSORS),
                          ("GET", "/api/4/diskio"): (200, "not json")})
    cards = by_id(run(glances.fetch(client, {})))
    assert cards["homesrv"]["status"] == "up"


def test_non_dict_processlist_elements_are_dropped(monkeypatch, tmp_path):
    monkeypatch.setattr(glances, "BASE", "http://test/api/4")
    monkeypatch.setattr(glances, "GPU_FILE", tmp_path / "none.json")
    client = mock_client({("GET", "/api/4/quicklook"): (200, QL), ("GET", "/api/4/uptime"): (200, '"1 day, 0:10:00"'),
                          ("GET", "/api/4/containers"): (200, CONTAINERS), ("GET", "/api/4/sensors"): (200, SENSORS),
                          ("GET", "/api/4/processlist/top/20"): (200, [1, "x", {"name": "py", "cpu_percent": 1.0, "memory_percent": 0.1}])})
    cards = by_id(run(glances.fetch(client, {})))
    assert cards["top_procs"]["table"]["rows"] == [["py", "1.0%", "0.1%"]]
    assert cards["homesrv"]["status"] == "up"
