#!/usr/bin/env python3
"""AREA52 host exporter: writes small JSON files the container reads (spec 3.4). Stdlib only; runs as your normal user."""
import json
import os
import re
import subprocess
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "host-exports"
FALCO_LINE = re.compile(r"^(?P<time>\d\d:\d\d:\d\d)\.\d+: (?P<priority>Emergency|Alert|Critical|Error|Warning|Notice|Informational|Debug) (?P<text>.*)$")
BACKUP_UNITS = ["homelab-backup", "vaultwarden-backup"]
FALCO_ACK = Path.home() / ".local/state/area52/falco-ack"
BACKUP_LINE = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})T\S+ \S+ \S+: "
                         r"(?:Finished (?P<ok>[\w-]+)\.service|(?P<bad>[\w-]+)\.service: Failed with result)")


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=True).stdout


def parse_falco(text):
    counts, events = Counter(), []
    for line in text.splitlines():
        m = FALCO_LINE.match(line)
        if m:
            counts[m["priority"]] += 1
            # rule name only (+ container): the " | key=value" fields carry full cmdlines, which can hold secrets
            rule, _, fields = m["text"].partition(" | ")
            ctr = re.search(r"\bcontainer_name=(\S+)", fields)
            text = f"{rule} ({ctr[1]})" if ctr and ctr[1] != "host" else rule
            events.append({"time": m["time"], "priority": m["priority"], "text": text[:160]})
    return {"counts": dict(counts), "events": events[-20:][::-1]}


def parse_dig(text):
    status = re.search(r"status: (\w+)", text)
    flags = re.search(r";; flags: ([a-z ]+);", text)
    return (status.group(1) if status else None, set(flags.group(1).split()) if flags else set())


def parse_gpu(csv):
    util, used, total, temp = (float(x) for x in csv.strip().splitlines()[0].split(","))
    return {"util": util, "mem_used": used, "mem_total": total, "temp": temp}


def parse_unit(text):
    kv = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    stamp = kv.get("ExecMainExitTimestamp", "").lstrip("@")
    return {"result": kv.get("Result", ""), "finished": int(stamp) if stamp.isdigit() else 0}


def falco_since(now=None):
    """`touch ~/.local/state/area52/falco-ack` acknowledges every event so far: count and feed restart from then."""
    now = time.time() if now is None else now
    try:
        ack = FALCO_ACK.stat().st_mtime
    except FileNotFoundError:
        ack = 0
    return f"@{int(ack)}" if ack > now - 86400 else "24 hours ago"


def falco():
    return parse_falco(run("journalctl", "-u", "falco-modern-bpf", "--since", falco_since(), "-o", "cat", "--no-pager"))


def dnssec():
    # dig exits 0 even on SERVFAIL, so check=True only trips on a real dig failure.
    # signed_ad: query Unbound directly on 127.0.0.1:5335, not Pi-hole's port 53. Live-checked
    # 2026-09-26: Pi-hole/dnsmasq forwards RRSIGs but always strips the AD bit for clients (RFC 6840
    # 5.7 -- a non-validating forwarder must not claim AD), even though it correctly SERVFAILs bogus
    # signatures. Querying port 53 here would make "signed_ad" permanently false.
    # bogus_servfail: query Pi-hole on port 53 (no -p), because that's what clients actually use.
    # Live-checked: it SERVFAILs bogus-signed names too, and checking the client-facing port here
    # (rather than Unbound directly) also catches a broken Pi-hole -> Unbound forwarding path.
    ok_status, ok_flags = parse_dig(run("dig", "@127.0.0.1", "-p", "5335", "isc.org", "+dnssec", "+time=5", "+tries=1"))
    bad_status, _ = parse_dig(run("dig", "@127.0.0.1", "dnssec-failed.org", "+time=5", "+tries=1"))
    return {"signed_ad": ok_status == "NOERROR" and "ad" in ok_flags, "bogus_servfail": bad_status == "SERVFAIL"}


def gpu():
    return parse_gpu(run("nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                         "--format=csv,noheader,nounits"))


def parse_last_run(text, unit):
    """Last finish/fail of unit from `journalctl -o short-unix`; None if the journal has neither."""
    last = None
    for line in text.splitlines():
        stamp, _, rest = line.partition(" ")
        failed = re.search(rf"{re.escape(unit)}\.service: Failed with result '([\w-]+)'", rest)
        if failed or f"Finished {unit}.service" in rest:
            last = {"result": failed[1] if failed else "success", "finished": int(float(stamp))}
    return last


def backup_unit(u):
    state = parse_unit(run("systemctl", "--user", "show", f"{u}.service", "-p", "Result",
                           "-p", "ExecMainExitTimestamp", "--timestamp=unix"))
    if not state["finished"]:  # systemd forgets the last run after a reboot; the journal keeps it
        try:
            state = parse_last_run(run("journalctl", "--user", "-u", f"{u}.service", "--since", "30 days ago",
                                       "-o", "short-unix", "--no-pager"), u) or state
        except (subprocess.SubprocessError, OSError):
            pass  # keep finished=0: the card then reads stale, which is visible
    return state


def backups():
    return {"units": {u: backup_unit(u) for u in BACKUP_UNITS}}


def parse_backup_journal(text):
    days = {}
    for line in text.splitlines():
        m = BACKUP_LINE.match(line)
        if m:
            unit = m["ok"] or m["bad"]
            days.setdefault(m["date"], {})[unit] = "ok" if m["ok"] else "failed"  # later event that day wins
    return {"days": days}


def backup_history():
    units = [arg for u in BACKUP_UNITS for arg in ("-u", f"{u}.service")]
    return parse_backup_journal(run("journalctl", "--user", *units, "--since", "30 days ago", "-o", "short-iso", "--no-pager"))


# Not area52-export: it would always see itself mid-run; a stalled exporter already shows as stale cards.
JOB_UNITS = ["homelab-backup", "vaultwarden-backup", "backup-stats", "tunnel-isolation-check",
             "stalled-download-reaper", "subtitle-audio-verify", "media-integrity-scan", "torrent-malware-scan"]
TUNNEL_STATE = Path.home() / ".local/state/area52/tunnel-isolation.state"


def _stamp(value):
    value = (value or "").lstrip("@")
    return int(value) if value.isdigit() else 0


def parse_timers(text):
    return {t["unit"].removesuffix(".timer"): {"last": (t.get("last") or 0) // 1_000_000, "next": (t.get("next") or 0) // 1_000_000}
            for t in json.loads(text)}


def parse_service(text):
    kv = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    return {"result": kv.get("Result", ""), "started": _stamp(kv.get("ExecMainStartTimestamp")),
            "finished": _stamp(kv.get("ExecMainExitTimestamp"))}


def jobs():
    timers = parse_timers(run("systemctl", "--user", "list-timers", "--all", "--output=json"))
    units = {}
    for u in JOB_UNITS:
        svc = parse_service(run("systemctl", "--user", "show", f"{u}.service", "-p", "Result",
                                "-p", "ExecMainStartTimestamp", "-p", "ExecMainExitTimestamp", "--timestamp=unix"))
        units[u] = {**svc, **timers.get(u, {"last": 0, "next": 0})}
    return {"units": units}


def tunnel_isolation():
    try:
        checked = int(TUNNEL_STATE.stat().st_mtime)
        state = TUNNEL_STATE.read_text().strip()[:32]
    except FileNotFoundError:
        return {"state": None, "checked": 0}
    return {"state": state, "checked": checked}


def parse_ps(text):
    return [tuple(line.split("\t", 1)) for line in text.splitlines() if "\t" in line]


def _created(img):
    try:
        return run("docker", "image", "inspect", "--format", "{{.Created}}", "--", img).strip()
    except subprocess.CalledProcessError:  # image removed/retagged between ps and inspect
        return ""


def images():
    # docker group = root-equivalent; commands stay fixed and read-only (ps, image inspect). Names/refs only.
    pairs = parse_ps(run("docker", "ps", "--format", "{{.Names}}\t{{.Image}}"))
    created = {img: _created(img) for img in sorted({i for _, i in pairs})}
    return {"containers": [{"name": n, "image": i, "created": created[i]} for n, i in pairs]}


JEEVES = "/opt/jeeves"
JEEVES_UNITS = ["checker", "watch", "updates", "state-backup"]


def parse_versions(text):
    """`v2.4<TAB>date of the tagged commit<TAB>message` lines, newest version first."""
    out = []
    for line in text.splitlines():
        name, tagged, what = line.split("\t", 2)
        if tagged:  # an annotated tag: its message was written for this page, a plain tag would show a commit's
            out.append({"number": name.removeprefix("v"), "date": int(tagged), "what": what})
    return out[:2]


def jeeves():
    # Version numbers are git tags (v2.4) in Jeeves's repo; what each added is the tag's message. Read-only.
    fmt = "%(refname:short)%09%(*committerdate:unix)%09%(contents:subject)"
    tags = run("git", "-C", JEEVES, "for-each-ref", "--sort=-v:refname", f"--format={fmt}", "refs/tags/v[0-9]*")
    versions = parse_versions(tags)
    since = f"v{versions[0]['number']}..HEAD" if versions else "HEAD"
    routines = {}
    for u in JEEVES_UNITS:
        svc = parse_service(run("systemctl", "show", f"jeeves-{u}.service", "-p", "Result", "-p", "ExecMainStartTimestamp",
                                "-p", "ExecMainExitTimestamp", "--timestamp=unix"))
        on = run("systemctl", "show", f"jeeves-{u}.timer", "-p", "ActiveState", "--value").strip() == "active"
        routines[u] = {"last": svc["started"], "ok": svc["result"] == "success", "on": on}
    return {"versions": versions, "changes": int(run("git", "-C", JEEVES, "rev-list", "--count", "--first-parent", since)),
            "changed": int(run("git", "-C", JEEVES, "log", "-1", "--format=%ct")), "routines": routines}


SECTIONS = {"falco": falco, "dnssec": dnssec, "gpu": gpu, "backups": backups, "backup_history": backup_history,
            "jobs": jobs, "tunnel_isolation": tunnel_isolation, "images": images, "jeeves": jeeves}


def write(name, data):
    OUT.mkdir(parents=True, exist_ok=True)
    data["generated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fd, tmp = tempfile.mkstemp(dir=OUT, prefix=f".{name}.")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, OUT / f"{name}.json")


def main():
    for name, fn in SECTIONS.items():
        try:
            data = fn()
        except Exception as exc:  # one broken source never blocks the others
            data = {"error": type(exc).__name__}
        write(name, data)


if __name__ == "__main__":
    main()
