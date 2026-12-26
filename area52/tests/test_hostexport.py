import json
import os
from datetime import datetime, timedelta, timezone

from backend.adapters import hostexports
from backend.cards import iso
from hostexport import export
from tests.helpers import by_id, run, stat

FALCO = """21:38:15.891891121: Critical Executing binary not part of base image | proc_exe=/app/chromedriver container_name=web
21:40:01.000000001: Warning Shell spawned in container | container_name=myspeed
some unrelated line
21:41:02.000000002: Notice Unexpected connection | x=y
"""


def test_parse_falco():
    d = export.parse_falco(FALCO)
    assert d["counts"] == {"Critical": 1, "Warning": 1, "Notice": 1}
    assert d["events"][0]["priority"] == "Notice"  # newest first
    assert d["events"][-1]["time"] == "21:38:15"


def test_parse_dig():
    text = ";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1\n;; flags: qr rd ra ad; QUERY: 1, ANSWER: 2\n"
    assert export.parse_dig(text) == ("NOERROR", {"qr", "rd", "ra", "ad"})
    assert export.parse_dig("garbage") == (None, set())


def test_parse_gpu():
    assert export.parse_gpu("0, 27, 8192, 40\n") == {"util": 0.0, "mem_used": 27.0, "mem_total": 8192.0, "temp": 40.0}


def test_parse_unit():
    assert export.parse_unit("Result=success\nExecMainExitTimestamp=@1790445651\n") == {"result": "success", "finished": 1790445651}
    assert export.parse_unit("Result=success\nExecMainExitTimestamp=\n") == {"result": "success", "finished": 0}


def test_parse_last_run():
    text = ("1765263639.100 homesrv systemd[1702]: homelab-backup.service: Failed with result 'exit-code'.\n"
            "1765263640.200 homesrv systemd[1702]: Failed to start homelab-backup.service - Homelab backup.\n"
            "1765315125.900 homesrv systemd[1702]: Finished homelab-backup.service - Homelab backup.\n")
    assert export.parse_last_run(text, "homelab-backup") == {"result": "success", "finished": 1765315125}
    assert export.parse_last_run(text.splitlines()[0], "homelab-backup") == {"result": "exit-code", "finished": 1765263639}
    reverse = text.splitlines()[2] + "\n" + text.splitlines()[0].replace("1765263639.100", "1765400000.0")
    assert export.parse_last_run(reverse, "homelab-backup") == {"result": "exit-code", "finished": 1765400000}
    assert export.parse_last_run(text, "vaultwarden-backup") is None
    assert export.parse_last_run("-- No entries --", "homelab-backup") is None


def test_write_permissions_owner_only(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "OUT", tmp_path)
    export.write("falco", {"counts": {}, "events": []})
    mode = (tmp_path / "falco.json").stat().st_mode & 0o777
    assert mode == 0o600


def test_export_section_failure_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "OUT", tmp_path)

    def boom():
        raise FileNotFoundError("nvidia-smi")
    monkeypatch.setattr(export, "SECTIONS", {"gpu": boom, "dnssec": lambda: {"signed_ad": True, "bogus_servfail": True}})
    export.main()
    assert json.loads((tmp_path / "gpu.json").read_text())["error"] == "FileNotFoundError"
    assert json.loads((tmp_path / "dnssec.json").read_text())["signed_ad"] is True
    assert "generated" in json.loads((tmp_path / "dnssec.json").read_text())


def write(dirpath, name, data, age_s=0):
    data = {**data, "generated": iso(datetime.now(timezone.utc) - timedelta(seconds=age_s))}
    (dirpath / name).write_text(json.dumps(data))


def test_falco_card(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    write(tmp_path, "falco.json", {"counts": {"Critical": 1, "Warning": 2, "Notice": 31}, "events": []})
    write(tmp_path, "dnssec.json", {"signed_ad": True, "bogus_servfail": True})
    cards = by_id(run(hostexports.fetch(None, {})))
    f = cards["falco"]
    assert (f["status"], f["reason"]) == ("degraded", "1 critical in 24h")
    assert (stat(f, "Critical"), stat(f, "Warning"), stat(f, "Notice")) == (1, 2, 31)
    assert cards["dnssec"]["status"] == "up"


def test_dnssec_broken(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    write(tmp_path, "falco.json", {"counts": {}, "events": []})
    write(tmp_path, "dnssec.json", {"signed_ad": True, "bogus_servfail": False})
    d = by_id(run(hostexports.fetch(None, {})))["dnssec"]
    assert (d["status"], d["reason"]) == ("down", "not rejecting bogus signatures")


def test_error_file_degrades_card(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    write(tmp_path, "falco.json", {"error": "CalledProcessError"})
    write(tmp_path, "dnssec.json", {"signed_ad": True, "bogus_servfail": True})
    f = by_id(run(hostexports.fetch(None, {})))["falco"]
    assert (f["status"], f["reason"]) == ("degraded", "export error: CalledProcessError")


def test_missing_file_degrades_card(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    cards = by_id(run(hostexports.fetch(None, {})))
    assert cards["falco"]["reason"] == "export missing"
    assert cards["dnssec"]["status"] == "degraded"


def test_card_updated_is_generated_time(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    write(tmp_path, "falco.json", {"counts": {}, "events": []}, age_s=600)
    write(tmp_path, "dnssec.json", {"signed_ad": True, "bogus_servfail": True})
    f = by_id(run(hostexports.fetch(None, {})))["falco"]
    age = datetime.now(timezone.utc) - datetime.fromisoformat(f["updated"].replace("Z", "+00:00"))
    assert 590 <= age.total_seconds() <= 660   # frontend staleness uses the export's age, not poll time


def test_parse_falco_drops_output_fields_keeps_container():
    line = ("10:00:00.000000001: Critical Drop and execute new binary in container | evt_type=execve user=root "
            "process=tool command=tool --password hunter2 --server-id=9 container_name=web container_image_repository=x/y\n")
    e = export.parse_falco(line)["events"][0]
    assert e["text"] == "Drop and execute new binary in container (web)"
    assert "hunter2" not in e["text"]


def test_parse_timers_and_service():
    t = export.parse_timers(json.dumps([
        {"unit": "homelab-backup.timer", "next": 1791093600000000, "last": 1791007208380681},
        {"unit": "torrent-malware-scan.timer", "next": None, "last": 1791084245297322}]))
    assert t["homelab-backup"] == {"last": 1791007208, "next": 1791093600}
    assert t["torrent-malware-scan"] == {"last": 1791084245, "next": 0}
    s = export.parse_service("Result=success\nExecMainStartTimestamp=@1791007208\nExecMainExitTimestamp=@1791007347\n")
    assert s == {"result": "success", "started": 1791007208, "finished": 1791007347}
    assert export.parse_service("Result=\nExecMainStartTimestamp=\n") == {"result": "", "started": 0, "finished": 0}


def test_parse_ps():
    assert export.parse_ps("caddy\tcaddy:latest\nbad line\nvw\tvaultwarden/server:1.37.2\n") == \
        [("caddy", "caddy:latest"), ("vw", "vaultwarden/server:1.37.2")]


def test_jobs_uses_fixed_argv(monkeypatch):
    calls = []

    def fake_run(*cmd):
        calls.append(cmd)
        if cmd[:3] == ("systemctl", "--user", "list-timers"):
            return json.dumps([{"unit": f"{u}.timer", "next": 2_000_000, "last": 1_000_000} for u in export.JOB_UNITS])
        return "Result=success\nExecMainStartTimestamp=@1\nExecMainExitTimestamp=@2\n"
    monkeypatch.setattr(export, "run", fake_run)
    d = export.jobs()
    assert set(d["units"]) == set(export.JOB_UNITS)
    assert all(isinstance(a, str) for c in calls for a in c)


def test_tunnel_isolation_reads_state_and_mtime(tmp_path, monkeypatch):
    f = tmp_path / "s"
    monkeypatch.setattr(export, "TUNNEL_STATE", f)
    assert export.tunnel_isolation() == {"state": None, "checked": 0}
    f.write_text("leak\n")
    d = export.tunnel_isolation()
    assert d["state"] == "leak" and d["checked"] > 0


def test_images_inspects_each_unique_image_once(monkeypatch):
    calls = []

    def fake_run(*cmd):
        calls.append(cmd)
        if cmd[1] == "ps":
            return "a\timg:1\nb\timg:1\nc\tother:2\n"
        return "2026-09-17T21:58:14.570053739Z\n"
    monkeypatch.setattr(export, "run", fake_run)
    d = export.images()
    assert [c["name"] for c in d["containers"]] == ["a", "b", "c"]
    assert d["containers"][0]["created"] == "2026-09-17T21:58:14.570053739Z"
    inspects = [c for c in calls if c[1] == "image"]
    assert len(inspects) == 2 and all(c[-2] == "--" for c in inspects)


NOW = 1_800_000_000


def job(result="success", last=NOW - 3600, nxt=NOW + 3600, started=NOW - 3600, finished=NOW - 3500):
    return {"result": result, "last": last, "next": nxt, "started": started, "finished": finished}


def test_jobs_card_ok_failed_late():
    ok = hostexports.jobs_card({"units": {"a": job()}}, None, now=NOW)
    assert ok["status"] == "up" and ok["table"]["rows"][0] == ["a", "1h 0m ago", "✓ ok", "in 1h 0m", "1m"]
    bad = hostexports.jobs_card({"units": {"a": job(), "b": job(result="exit-code")}}, None, now=NOW)
    assert (bad["status"], bad["reason"]) == ("down", "b failed")
    late = hostexports.jobs_card({"units": {"a": job(last=NOW - 5 * 86400, nxt=NOW - 4 * 86400)}}, None, now=NOW)
    assert (late["status"], late["reason"]) == ("degraded", "a overdue")
    fast = hostexports.jobs_card({"units": {"f": job(last=NOW - 420, nxt=NOW - 240, started=NOW - 420, finished=NOW - 420)}}, None, now=NOW)
    assert fast["status"] == "up"  # 3-min timer seen through a 5-min-old export
    never = hostexports.jobs_card({"units": {"t": job(nxt=0)}}, None, now=NOW)
    assert (never["status"], never["reason"]) == ("degraded", "t timer inactive") and never["table"]["rows"][0][3] == "—"


def test_tunnel_card_states():
    up = hostexports.tunnel_card({"state": "ok", "checked": NOW - 300}, None, now=NOW)
    assert (up["status"], stat(up, "State")) == ("up", "isolated")
    leak = hostexports.tunnel_card({"state": "leak", "checked": NOW - 300}, None, now=NOW)
    assert (leak["status"], leak["reason"]) == ("down", "tunnel network can reach the LAN")
    old = hostexports.tunnel_card({"state": "ok", "checked": NOW - 46 * 60}, None, now=NOW)
    assert (old["status"], old["reason"]) == ("unknown", "no check in 45 min")
    none = hostexports.tunnel_card({"state": None, "checked": 0}, None, now=NOW)
    assert none["status"] == "unknown"


def test_tunnel_card_unexpected_state_is_unknown():
    c = hostexports.tunnel_card({"state": "skip", "checked": NOW - 60}, None, now=NOW)
    assert (c["status"], c["reason"]) == ("unknown", "unexpected state")


def test_images_card_buckets_and_oldest():
    def ago(days):
        return datetime.fromtimestamp(NOW - days * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    data = {"containers": [{"name": "a", "image": "x", "created": ago(5)}, {"name": "b", "image": "y", "created": ago(60)},
                           {"name": "c", "image": "z", "created": ago(200)}, {"name": "d", "image": "w", "created": "garbage"}]}
    c = hostexports.images_card(data, None, now=NOW)
    assert (stat(c, "<30d"), stat(c, "30–90d"), stat(c, ">90d")) == (1, 1, 1)
    assert c["table"]["rows"][0] == ["c", "200d"]
    assert (c["status"], c["reason"]) == ("up", "")
    assert stat(c, ">180d") == 1
    assert c["wide"] is False


def test_operations_section_in_layout():
    from backend import layout
    secs = dict(layout.TABS["dashboard"])
    assert "tunnel_isolation" in secs["Security"]
    assert secs["Operations"][:1] == ["jobs"] and "images" in secs["Operations"]


def test_images_survives_vanished_image(monkeypatch):
    import subprocess as sp

    def fake_run(*cmd):
        if cmd[1] == "ps":
            return "a\tgone:1\nb\tok:2\n"
        if cmd[-1] == "gone:1":
            raise sp.CalledProcessError(1, cmd)
        return "2026-09-17T21:58:14Z\n"
    monkeypatch.setattr(export, "run", fake_run)
    d = export.images()
    assert [(c["name"], c["created"]) for c in d["containers"]] == [("a", ""), ("b", "2026-09-17T21:58:14Z")]


def test_tunnel_isolation_caps_state(tmp_path, monkeypatch):
    f = tmp_path / "s"
    f.write_text("x" * 500)
    monkeypatch.setattr(export, "TUNNEL_STATE", f)
    assert len(export.tunnel_isolation()["state"]) == 32


def test_malformed_export_degrades_only_its_card(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    write(tmp_path, "jobs.json", {"unexpected": 1})
    write(tmp_path, "falco.json", {"counts": {"Critical": 1}, "events": []})
    cards = by_id(run(hostexports.fetch(None, {})))
    assert (cards["jobs"]["status"], cards["jobs"]["reason"]) == ("degraded", "export malformed")
    assert (cards["falco"]["status"], cards["falco"]["reason"]) == ("degraded", "1 critical in 24h")


def test_export_without_generated_degrades_only_its_card(tmp_path, monkeypatch):
    monkeypatch.setattr(hostexports, "EXPORTS", tmp_path)
    (tmp_path / "falco.json").write_text(json.dumps({"counts": {}}))
    write(tmp_path, "dnssec.json", {"signed_ad": True, "bogus_servfail": True})
    cards = by_id(run(hostexports.fetch(None, {})))
    assert cards["falco"]["status"] == "degraded" and cards["dnssec"]["status"] == "up"


def test_running_job_is_not_inactive():
    # A oneshot still running has finished < started and no next elapse; systemd only reschedules after it ends.
    run = job(nxt=0, started=NOW - 9 * 3600, finished=NOW - 7 * 86400)
    c = hostexports.jobs_card({"units": {"scan": run}}, None, now=NOW)
    assert (c["status"], c["reason"]) == ("up", "")
    assert c["table"]["rows"][0][2:] == ["⟳ running 9h 0m", "after run", "—"]


def test_falco_ack_window(tmp_path, monkeypatch):
    ack = tmp_path / "falco-ack"
    monkeypatch.setattr(export, "FALCO_ACK", ack)
    assert export.falco_since(now=100_000) == "24 hours ago"
    ack.touch()
    os.utime(ack, (90_000, 90_000))
    assert export.falco_since(now=100_000) == "@90000"
    assert export.falco_since(now=90_000 + 86_401) == "24 hours ago"  # an old ack no longer narrows the window
