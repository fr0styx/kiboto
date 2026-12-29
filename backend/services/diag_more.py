"""More for the diagnostics file (Settings -> About & Updates -> Diagnostics for support).

What a helper asks for first when something is wrong, beyond the hardware and logs the file
already holds: how the app itself is doing (memory, threads, open files, the data folder and its
databases), the last update and the channel, the settings with their secrets taken out, backup
jobs and their last results, the security check, whether the addresses updates and apps need
answer, and which ports are listening. Every section is collected on its own: one that fails
says why and the rest are still written. Nothing here wakes a sleeping drive (only the data
folder is looked at) and nothing is changed.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import socket
import time
from typing import Any

from backend.ignored_errors import ignored

# Addresses an update, an app install or the weekly report needs; each is looked up and opened
# once, briefly. Their answers say whether DNS and the way out work, not what the servers say.
CHECKED_HOSTS = (
    "ghcr.io",  # Kiboto's images
    "github.com",
    "api.github.com",  # release notes and the update check
    "registry-1.docker.io",  # most apps
    "kiboto.net",  # the weekly report
)
CONNECT_TIMEOUT = 2.0
DB_SUFFIXES = (".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3")
# What collecting a part can raise: a file or socket that is not there or refused, data in an
# unexpected shape, a module this image does not have, or a service that answered oddly.
COLLECT_ERRORS = (OSError, ValueError, LookupError, TypeError, AttributeError, ImportError, RuntimeError)

README = """Kiboto diagnostics file
=======================

Made by Settings -> About & Updates -> Diagnostics for support. Passwords, keys and tokens
are removed before anything is written. Each file is one part of the picture:

executive_summary.json    the short version: what needs a look first
system_summary.json       Kiboto's version, the platform, processor, memory, uptime
app_health.json           the app itself: memory, threads, open files, the data folder and its
                          databases (sizes, WAL), the last update, settings without secrets,
                          the ports that are listening
jobs_and_checks.json      backup jobs and their last runs, the security check
connectivity.json         whether the addresses updates, apps and the weekly report need are
                          found (DNS) and answer (a connection on port 443)
kiboto_os.json            Kiboto OS only: the root service, the packages Kiboto holds and the
                          security fixes, the firewall, boot copies, Secure Boot, a network
                          change being tried, the drive sleep timers
hardware_telemetry.json   temperatures, fans, UPS, the front screen
storage_and_smart.json    drives, pools, mounts and SMART, read without waking sleeping drives
kernel_telemetry.json     kernel messages and the processor's buses
docker_diagnostics.json   apps: health, restarts, port clashes, and the last 50 lines that each app which
                          crashed or keeps restarting wrote (up to 10 apps; they can hold names)
container_manifests.json  each app's settings (secrets removed)
vm_hypervisor.json        virtual machines and KVM
network_topology.json     network cards, addresses, routes
notifications_summary.json where alerts go (addresses and tokens masked)
system_events.json        recent events
ignored_errors.json       errors that were caught and passed over, most frequent first
recent_logs.log, logs/    the server log and its earlier copies
client_environment.json   this browser: its screen, graphics and settings
frontend_console_errors.log  errors this browser's console saw
"""


def _section(name: str, fn: Any) -> Any:
    t0 = time.monotonic()
    try:
        out = fn()
    except COLLECT_ERRORS as e:  # one part failing never stops the file; counted with the others caught
        ignored("backend.services.diag_more._section")
        return {"error": f"{type(e).__name__}: {e}"}
    if isinstance(out, dict):
        out.setdefault("collected_in_s", round(time.monotonic() - t0, 3))
    return out


def _proc_status() -> dict[str, Any]:
    want = {"VmRSS", "VmHWM", "VmSize", "Threads"}
    out: dict[str, Any] = {}
    with open("/proc/self/status", encoding="utf-8") as f:
        for line in f:
            key, _, value = line.partition(":")
            if key in want:
                out[key] = value.strip()
    return out


def _process() -> dict[str, Any]:
    info: dict[str, Any] = {"pid": os.getpid(), "uid": os.geteuid()}
    try:
        info.update(_proc_status())
        info["open_files"] = len(os.listdir("/proc/self/fd"))
        with open("/proc/self/stat", encoding="utf-8") as f:
            start_ticks = int(f.read().rsplit(")", 1)[1].split()[19])
        with open("/proc/uptime", encoding="utf-8") as f:
            boot_s = float(f.read().split()[0])
        info["running_for_s"] = round(boot_s - start_ticks / os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, IndexError):
        info["proc"] = "not readable here"
    try:
        info["load_average"] = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        info["load_average"] = "not available here"
    return info


def _data_folder(data_dir: str) -> dict[str, Any]:
    usage = shutil.disk_usage(data_dir)
    out: dict[str, Any] = {
        "free_gb": round(usage.free / 1e9, 2),
        "total_gb": round(usage.total / 1e9, 2),
        "used_pct": round(100 * (usage.total - usage.free) / usage.total, 1) if usage.total else None,
        "databases": [],
        "other_files": 0,
    }
    for entry in sorted(os.scandir(data_dir), key=lambda e: e.name):
        if not entry.is_file(follow_symlinks=False):
            continue
        if entry.name.endswith(DB_SUFFIXES):
            item: dict[str, Any] = {"name": entry.name, "bytes": entry.stat(follow_symlinks=False).st_size}
            if entry.name.endswith((".db", ".sqlite", ".sqlite3")):
                # the first bytes only: a plain SQLite file says so, an encrypted one looks random;
                # the database is never opened here (two SQLite libraries on one file deleted its WAL once)
                with open(entry.path, "rb") as f:
                    item["plain_sqlite"] = f.read(16) == b"SQLite format 3\x00"
            out["databases"].append(item)
        else:
            out["other_files"] += 1
    return out


def _last_update(data_dir: str) -> dict[str, Any]:
    from backend.config import UPDATE_CHANNEL
    from backend.services.self_updater import RESULT_FILE

    out: dict[str, Any] = {"channel": UPDATE_CHANNEL}
    path = os.path.join(data_dir, RESULT_FILE)
    if os.path.exists(path):
        import json

        with open(path, encoding="utf-8") as f:
            out["last_result"] = json.load(f)
    return out


def _settings() -> dict[str, Any]:
    from backend.config import SETTINGS

    dump = dataclasses.asdict(SETTINGS) if dataclasses.is_dataclass(SETTINGS) else dict(vars(SETTINGS))
    return {k: (v if isinstance(v, (str, int, float, bool, type(None), list)) else str(v)) for k, v in dump.items()}


def _listening_ports() -> list[int]:
    ports: set[int] = set()
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name, encoding="utf-8") as f:
                next(f)
                for line in f:
                    parts = line.split()
                    if len(parts) > 3 and parts[3] == "0A":  # LISTEN
                        ports.add(int(parts[1].rsplit(":", 1)[1], 16))
        except (OSError, ValueError, StopIteration):
            continue
    return sorted(ports)


def app_health() -> dict[str, Any]:
    from backend.config import DATA_DIR
    from backend.logging_config import sanitize_dict

    return sanitize_dict(
        {
            "process": _section("process", _process),
            "data_folder": _section("data folder", lambda: _data_folder(DATA_DIR)),
            "update": _section("update", lambda: _last_update(DATA_DIR)),
            "settings": _section("settings", _settings),
            "listening_ports": _section("listening ports", _listening_ports),
        }
    )


def _backup_jobs() -> dict[str, Any]:
    import json

    from backend.services.backup_engine import BACKUP_HISTORY_FILE, get_backup_jobs

    keep = (
        "id",
        "name",
        "type",
        "kind",
        "target_type",
        "schedule",
        "enabled",
        "status",
        "last_run",
        "last_status",
        "last_error",
        "next_run",
        "retention",
    )
    jobs = [{k: j.get(k) for k in keep if k in j} for j in get_backup_jobs()]
    history: list[Any] = []
    if os.path.exists(BACKUP_HISTORY_FILE):
        with open(BACKUP_HISTORY_FILE, encoding="utf-8") as f:
            data = json.load(f)
        history = (data if isinstance(data, list) else data.get("history", []))[-20:]
    return {"jobs": jobs, "recent_runs": history}


def _security() -> dict[str, Any]:
    from backend.services.security_advisor import evaluate_security_posture

    posture = evaluate_security_posture(None)
    checks = [{k: c.get(k) for k in ("id", "passed", "severity", "state")} for c in posture.get("checks", [])]
    return {"checks": checks}


def jobs_and_checks() -> dict[str, Any]:
    from backend.logging_config import sanitize_dict

    return sanitize_dict({"backups": _section("backups", _backup_jobs), "security": _section("security", _security)})


def _reach(host: str) -> dict[str, Any]:
    out: dict[str, Any] = {"host": host}
    t0 = time.monotonic()
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as e:
        out["dns"] = f"failed: {e}"
        return out
    out["dns"] = "ok"
    out["dns_ms"] = round((time.monotonic() - t0) * 1000)
    out["families"] = sorted({"ipv6" if i[0] == socket.AF_INET6 else "ipv4" for i in infos})
    t1 = time.monotonic()
    try:
        with socket.create_connection((host, 443), timeout=CONNECT_TIMEOUT):
            out["connect"] = "ok"
    except OSError as e:
        out["connect"] = f"failed: {type(e).__name__}"
    out["connect_ms"] = round((time.monotonic() - t1) * 1000)
    return out


def connectivity() -> dict[str, Any]:
    proxy = {k: ("set" if os.environ.get(k) else "not set") for k in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")}
    return {"proxies": proxy, "hosts": [{"host": h, **_section(h, lambda h=h: _reach(h))} for h in CHECKED_HOSTS]}


def _door_state() -> dict[str, Any]:
    from backend import door, runtime

    return {
        "web_process_without_root": runtime.without_root(),
        "socket_there": door.available(),
        "answers": door.answers(),
        "same_version": door.current(),
    }


def _firewall_state() -> dict[str, Any]:
    from backend.services import firewall

    possible, why = firewall.capability()
    return {**firewall.state(), "possible": possible, "why_not": why}


def _secure_boot() -> dict[str, Any]:
    from backend.services import secure_boot

    return {"status": secure_boot.status()}


def _network_trial() -> dict[str, Any]:
    from backend.hardware.net import managed

    return {"trial": managed.trial_status()}


def _drive_sleep() -> dict[str, Any]:
    from backend.services import drive_sleep

    return drive_sleep.public_state()


def _boot_copies() -> dict[str, Any]:
    from backend.services.boot_environments import boot_environment_status

    return boot_environment_status()


def _packages() -> dict[str, Any]:
    from backend.services import host_set

    return host_set.status()


def kiboto_os() -> dict[str, Any]:
    """What breaks on a real Kiboto OS machine (D6): the root service, the packages Kiboto holds and
    the security fixes, the firewall, the boot copies, Secure Boot, a network change being tried and
    the drive sleep timers. The install log is left out: it can hold the Secure Boot code."""
    from backend import runtime

    return {
        "edition": runtime.edition(),
        "root_service": _section("root_service", _door_state),
        "packages": _section("packages", _packages),
        "firewall": _section("firewall", _firewall_state),
        "boot_copies": _section("boot_copies", _boot_copies),
        "secure_boot": _section("secure_boot", _secure_boot),
        "network_trial": _section("network_trial", _network_trial),
        "drive_sleep": _section("drive_sleep", _drive_sleep),
    }


def write_into(zf: Any) -> None:
    """Adds the README and the parts to the diagnostics zip being written; on Kiboto OS also what
    is the machine's own (kiboto_os.json)."""
    import json

    from backend import runtime

    zf.writestr("README.txt", README)
    zf.writestr("app_health.json", json.dumps(app_health(), indent=2, default=str))
    zf.writestr("jobs_and_checks.json", json.dumps(jobs_and_checks(), indent=2, default=str))
    zf.writestr("connectivity.json", json.dumps(connectivity(), indent=2, default=str))
    if runtime.managed_host():
        zf.writestr("kiboto_os.json", json.dumps(kiboto_os(), indent=2, default=str))
