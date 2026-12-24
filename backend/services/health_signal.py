"""Anonymous weekly health report, on by default with one-click opt-out (docs/HEALTH_SIGNAL.md).

Once a week Kiboto sends one small JSON object to the project's receiver, under a random install id.
Two levels:

- basic (on by default): the version and how it was built (release, main or a checkout), the
  edition, storage platform, processor type, image variant, how long this install has run (a range)
  and a range for the number of drives;
- usage details (off until someone turns them on): which features are in use, the version before
  the last update, the language, ranges for memory, processor cores, pools, capacity, apps and
  people, the GPU maker, the file-sharing protocols on, the AI server kind, the catalog apps
  installed (Kiboto's own catalog ids only) and, on Kiboto OS, Secure Boot / TPM / boot copies.

Never: hostname, IP address, user or share names, file names, paths, disk models or serials.
Every value comes from a fixed list or a range. Turning the report off forgets the id, so a later
opt-in cannot be linked to the earlier one. The first report goes out only after Kiboto has run for
24 hours and the stats collector has done a round, so throwaway machines (tests, CI) never send,
and HEALTH_SIGNAL=off switches it off for an install outright.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import platform
import secrets
import time
import urllib.request
from collections.abc import Callable
from typing import Any

from backend import __version__

logger = logging.getLogger("Kiboto")

# The project's receiver (tools/health-signal-receiver, behind kiboto.net). An install can point
# elsewhere with HEALTH_SIGNAL_URL, or switch the report off with HEALTH_SIGNAL=off.
DEFAULT_ENDPOINT = "https://kiboto.net/v1/report"
SCHEMA = 2
SEND_EVERY_SECS = 7 * 86400
FIRST_REPORT_AFTER_SECS = 86400  # a day of running before the first report (CI boxes never get there)
CHECK_EVERY_SECS = 3600.0
RETRY_AFTER_FAILURE_SECS = 6 * 3600.0
TIMEOUT_SECS = 10
DRIVE_BUCKETS = ((0, "0"), (2, "1-2"), (4, "3-4"), (8, "5-8"), (16, "9-16"))
CHANNELS = ("release", "main", "dev")
FEATURES = ("containers", "backups", "ups", "lcd", "leds", "ai", "vms", "sso")
LANGUAGES = ("en", "de", "es", "fr", "zh")
GPUS = ("none", "intel", "amd", "nvidia", "other")
POOL_FS = ("zfs", "btrfs", "ext4", "xfs", "mergerfs", "unraid", "other")
SHARE_PROTOCOLS = ("smb", "nfs", "webdav", "sftp", "iscsi")
AI_BACKENDS = ("none", "ollama", "ovms", "external")
SECURE_BOOT = ("on", "off", "waiting")
MAX_CATALOG_IDS = 60

_next_check = 0.0  # monotonic; the poller asks every 10 s, the file is read at most hourly


def _bucket(n: float, edges: tuple[tuple[float, str], ...], last: str) -> str:
    for top, label in edges:
        if n <= top:
            return label
    return last


def drive_bucket(n: int) -> str:
    return _bucket(n, DRIVE_BUCKETS, "17+")


def age_bucket(secs: float) -> str:
    return _bucket(secs, ((7 * 86400, "0-1w"), (28 * 86400, "1-4w"), (183 * 86400, "1-6m")), "6m+")


def ram_bucket(gb: float) -> str:
    return _bucket(gb, ((4.5, "0-4"), (8.5, "4-8"), (16.5, "8-16"), (32.5, "16-32")), "32+")


def cores_bucket(n: int) -> str:
    return _bucket(n, ((2, "1-2"), (4, "3-4"), (8, "5-8"), (16, "9-16")), "17+")


def pools_bucket(n: int) -> str:
    return _bucket(n, ((0, "0"), (1, "1"), (3, "2-3")), "4+")


def capacity_bucket(tb: float) -> str:
    return _bucket(tb, ((1, "0-1"), (4, "1-4"), (16, "4-16"), (64, "16-64")), "64+")


def apps_bucket(n: int) -> str:
    return _bucket(n, ((0, "0"), (5, "1-5"), (15, "6-15"), (40, "16-40")), "41+")


def users_bucket(n: int) -> str:
    return _bucket(n, ((1, "1"), (5, "2-5"), (20, "6-20")), "21+")


# --- switches and where the report goes -----------------------------------------------------------


def switched_off() -> bool:
    """HEALTH_SIGNAL=off (or HEALTH_SIGNAL_URL=off): this install never sends, whatever the card says.
    Set by the project's own tests and CI machines, and by anyone who wants it off for good."""
    from backend import config

    s = config.SETTINGS
    return (
        str(getattr(s, "health_signal", "on")).strip().lower() == "off" or s.health_signal_url.strip().lower() == "off"
    )


def endpoint() -> str:
    from backend import config

    if switched_off():
        return ""
    return config.SETTINGS.health_signal_url.strip() or DEFAULT_ENDPOINT


def channel() -> str:
    """release, main or dev: what this build is. Set at build time (KIBOTO_CHANNEL); an image
    without it is judged by what it follows, and a checkout is dev."""
    from backend import config

    s = config.SETTINGS
    said = str(getattr(s, "channel", "") or "").strip().lower()
    if said in CHANNELS:
        return said
    if not s.build_commit:
        return "dev"
    from backend.services import update_watch

    if getattr(s, "accept_main_builds", False) or update_watch.channel() in ("edge", "preview"):
        return "main"
    return "release"


def _state_path() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "health_signal.json")


def load_state() -> dict[str, Any]:
    state: dict[str, Any] = {
        "enabled": bool(endpoint()),
        "details": False,
        "install_id": "",
        "last_sent": 0.0,
        "last_sent_version": "",
        "first_seen": 0.0,
    }
    with contextlib.suppress(OSError, ValueError):
        with open(_state_path(), encoding="utf-8") as fh:
            saved = json.load(fh)
        if isinstance(saved, dict):
            state.update({k: saved[k] for k in state if k in saved})
    return state


def _save(state: dict[str, Any]) -> None:
    from backend.fsutil import atomic_write_json

    atomic_write_json(_state_path(), state)


def set_enabled(on: bool) -> dict[str, Any]:
    """The basic report on or off. Off forgets the id and turns the details off too."""
    state = load_state()
    if on and not state["install_id"]:
        state["install_id"] = secrets.token_hex(16)
    if not on:
        state.update(
            install_id="", last_sent=0.0, last_sent_version="", details=False
        )  # forgotten: a new opt-in gets a new id
    state["enabled"] = bool(on)
    _save(state)
    return state


def set_details(on: bool) -> dict[str, Any]:
    """The usage details on or off; only with the basic report on."""
    state = load_state()
    state["details"] = bool(on) and bool(state["enabled"])
    _save(state)
    return state


# --- what is read (memory, small config files; never a drive that sleeps, never the network) ------


def _probe(name: str, fn: Callable[[], Any], default: Any) -> Any:
    import sqlite3

    from backend.ignored_errors import ignored

    try:
        return fn()
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RuntimeError, sqlite3.Error):
        # one field that can't be read (a file, the users database, a module) leaves the others
        ignored(f"backend.services.health_signal.{name}")
        return default


def _stats() -> dict[str, Any]:
    from backend.state import Z_STATE

    stats = getattr(Z_STATE, "cached_stats", None)
    return stats if isinstance(stats, dict) else {}


def stats_ready() -> bool:
    """The stats collector has done a round: disks and the rest are known."""
    return "disks" in _stats()


def _catalog_ids() -> frozenset[str]:
    from backend.services import catalog_templates as ct

    apps = list(getattr(ct, "CURATED_APP_CATALOG", [])) + list(getattr(ct, "MORE_APPS", []))
    return frozenset(str(a.get("id")) for a in apps if isinstance(a, dict) and a.get("id"))


def _household_apps() -> list[dict[str, Any]]:
    """Apps Kiboto installed for the household (not Kiboto's own containers)."""
    return [
        c
        for c in _stats().get("docker") or []
        if isinstance(c, dict) and c.get("kiboto_app") and not c.get("kiboto_own")
    ]


def _catalog_installed() -> list[str]:
    ids = _catalog_ids()
    found = set()
    for c in _household_apps():
        for key in (c.get("stack"), c.get("name")):
            if key and str(key).lower() in ids:
                found.add(str(key).lower())
                break
    return sorted(found)[:MAX_CATALOG_IDS]


def _backups_on() -> bool:
    from backend.services import backup_engine

    if any(isinstance(j, dict) and j.get("enabled", True) for j in backup_engine.get_backup_jobs()):
        return True
    from backend.fsutil import read_json
    from backend.services.replication_engine import REPLICATION_JOBS_FILE

    jobs = read_json(REPLICATION_JOBS_FILE, [])
    return isinstance(jobs, list) and any(isinstance(j, dict) and j.get("enabled", True) for j in jobs)


def _vms_defined() -> bool:
    from backend import config
    from backend.fsutil import read_json

    vms = read_json(os.path.join(config.DATA_DIR, "vms.json"), {})
    return bool(vms.get("vms") if isinstance(vms, dict) else vms)


def _sso_on() -> bool:
    from backend.services import family_signin, oidc

    return bool(oidc.load_config().get("enabled")) or bool(family_signin.config().get("enabled"))


def _rag_config() -> dict[str, Any]:
    from backend.fsutil import read_json
    from backend.services.rag_engine import RAG_CONFIG_PATH

    cfg = read_json(RAG_CONFIG_PATH, {})
    return cfg if isinstance(cfg, dict) else {}


def ai_backend() -> str:
    cfg = _rag_config()
    if cfg.get("enabled") is False:
        return "none"
    ep = str(cfg.get("llm_endpoint") or "").lower()
    if "ovms" in ep:
        return "ovms"
    if "ollama" in ep or ":11434" in ep:
        return "ollama"
    if ep:
        return "external"
    images = " ".join(str(c.get("image") or "").lower() for c in _stats().get("docker") or [] if isinstance(c, dict))
    if "ollama" in images:
        return "ollama"
    if "openvino/model_server" in images or "ovms" in images:
        return "ovms"
    return "none"


def _features() -> list[str]:
    """Which features are in use, from memory and small config files (no drive, no network)."""
    stats = _stats()
    found = set()
    hw = stats.get("hardware") or {}
    if hw.get("has_lcd"):
        found.add("lcd")
    if hw.get("has_mcu"):
        found.add("leds")
    if _household_apps():
        found.add("containers")  # apps installed for the household, not Kiboto's own containers
    ups = stats.get("ups") or {}
    if ups.get("available") or ups.get("connected"):
        found.add("ups")
    if _probe("backups", _backups_on, False):
        found.add("backups")
    if _probe("ai", lambda: ai_backend() != "none", False):
        found.add("ai")
    if _probe("vms", _vms_defined, False):
        found.add("vms")
    if _probe("sso", _sso_on, False):
        found.add("sso")
    return sorted(found)


def _platform() -> str:
    try:
        from backend.hardware.pal_storage import StoragePlatformDetector

        name = StoragePlatformDetector.detect().value
    except Exception:
        name = ""
    return "".join(c for c in str(name).lower() if c.isalnum() or c == "_")[:24] or "unknown"


def _edition() -> str:
    from backend import runtime

    return runtime.edition()


def _from_version() -> str:
    """The version that ran on this data folder before the last update ("" when none is known)."""
    import re

    from backend import config
    from backend.services.data_snapshot import list_snapshots

    for snap in sorted(list_snapshots(config.DATA_DIR), key=lambda s: -float(s.get("created_at") or 0)):
        v = str(snap.get("from_version") or "").strip()
        if v and v != __version__ and re.fullmatch(r"[0-9A-Za-z.+-]{1,32}", v):
            return v
    return ""


def _language() -> str:
    from backend.services.notifications import alert_language

    lang = alert_language()
    return lang if lang in LANGUAGES else "en"


def _gpu() -> str:
    gpu = _stats().get("gpu") or {}
    if not gpu.get("present"):
        return "none"
    import re

    words = set(re.findall(r"[a-z]+", str(gpu.get("vendor") or "").lower()))
    for name, names in (("nvidia", {"nvidia"}), ("intel", {"intel"}), ("amd", {"amd", "ati", "radeon"})):
        if words & names:  # whole words: "Corporation" holds "ati"
            return name
    return "other"


def _pools() -> list[Any]:
    """The pools the dashboard total last read (kept for 30 s by read_storage; nothing is asked anew)."""
    from backend.hardware import storage

    pools = (getattr(storage, "_POOLS_CACHE", {}) or {}).get("pools") or []
    return [p for p in pools if getattr(p, "total_bytes", 0) > 0 and getattr(p, "pool_type", "") != "os_boot"]


def _pool_fs(pools: list[Any]) -> list[str]:
    out = set()
    for p in pools:
        fs = str(getattr(p, "fs_type", "") or "").lower()
        out.add(fs if fs in POOL_FS else "other")
    return sorted(out)


def _share_protocols() -> list[str]:
    """The file-sharing protocols in use, from each one's own small file in the data folder."""
    from backend.fsutil import read_json

    def listed(module: str, attr: str) -> bool:
        import importlib

        data = read_json(getattr(importlib.import_module(module), attr), [])
        return bool(data)

    def switched_on(module: str, attr: str) -> bool:
        import importlib

        data = read_json(getattr(importlib.import_module(module), attr), {})
        return bool(isinstance(data, dict) and data.get("enabled"))

    checks: dict[str, Callable[[], bool]] = {
        "smb": lambda: listed("backend.services.samba_engine", "SAMBA_SHARES_FILE"),
        "nfs": lambda: listed("backend.services.nfs_engine", "NFS_EXPORTS_FILE"),
        "webdav": lambda: switched_on("backend.config", "WEBDAV_CONFIG_FILE"),
        "sftp": lambda: switched_on("backend.services.sftp_engine", "SFTP_CONFIG_FILE"),
        "iscsi": lambda: __import__("backend.services.iscsi_target", fromlist=["enabled"]).enabled(),
    }
    return sorted(proto for proto, check in checks.items() if _probe(proto, check, False))


def _users() -> int:
    from backend.users_db import list_users

    return len(list_users())


def _os_bits() -> dict[str, Any]:
    from backend.services import boot_environments, secure_boot

    sb = secure_boot.status()
    layout = boot_environments.detect_root_layout()
    copies = bool(layout.get("supports_boot_envs")) and (
        layout.get("root_fs") == "zfs" or bool(boot_environments.list_boot_environments(layout=layout))
    )
    tpm = os.path.exists("/dev/tpmrm0") or os.path.exists("/sys/class/tpm/tpm0")
    return {"secure_boot": sb if sb in SECURE_BOOT else "off", "tpm": tpm, "boot_copies": copies}


def basic_report(install_id: str, state: dict[str, Any] | None = None, now: float | None = None) -> dict[str, Any]:
    """The basic report, exactly as sent."""
    from backend import config

    state = state or {}
    now = time.time() if now is None else now
    first = float(state.get("first_seen") or 0) or now
    disks = _stats().get("disks") or []
    return {
        "schema": SCHEMA,
        "id": install_id,
        "version": __version__,
        "channel": channel(),
        "platform": _platform(),
        "arch": platform.machine() or "unknown",
        "variant": getattr(config, "IMAGE_VARIANT", "full"),
        "edition": _edition(),
        "age": age_bucket(max(0.0, now - first)),
        "drives": drive_bucket(len(disks)),
    }


def details_report() -> dict[str, Any]:
    """The usage details, exactly as sent with the basic report when they are on."""
    stats = _stats()
    pools = _probe("pools", _pools, [])
    capacity_tb = sum(getattr(p, "total_bytes", 0) for p in pools) / 1e12
    out: dict[str, Any] = {
        "features": _features(),
        "from_version": _probe("from_version", _from_version, ""),
        "language": _probe("language", _language, "en"),
        "ram": ram_bucket(float((stats.get("mem") or {}).get("total_gb") or 0)),
        "cpu_cores": cores_bucket(os.cpu_count() or 1),
        "gpu": _probe("gpu", _gpu, "none"),
        "npu": bool((stats.get("npu") or {}).get("present")) or os.path.exists("/dev/accel/accel0"),
        "pools": pools_bucket(len(pools)),
        "pool_fs": _pool_fs(pools),
        "encrypted": any(getattr(p, "encrypted", False) for p in pools),
        "capacity": capacity_bucket(capacity_tb),
        "shares": _probe("shares", _share_protocols, []),
        "apps": apps_bucket(len(_household_apps())),
        "catalog": _probe("catalog", _catalog_installed, []),
        "ai": _probe("ai_backend", ai_backend, "none"),
        "users": users_bucket(_probe("users", _users, 1) or 1),
    }
    if _edition() == "os":
        out.update(_probe("os_bits", _os_bits, {}))
    return out


def report(install_id: str, state: dict[str, Any] | None = None, now: float | None = None) -> dict[str, Any]:
    """Exactly what is sent: the basic report, and the usage details when they are on."""
    state = load_state() if state is None else state
    body = basic_report(install_id, state, now)
    if state.get("details"):
        body.update(details_report())
    return body


def send(state: dict[str, Any]) -> bool:
    body = json.dumps(report(state["install_id"], state)).encode("utf-8")
    req = urllib.request.Request(
        endpoint(),
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": f"Kiboto/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECS) as resp:
        return 200 <= resp.status < 300


def maybe_send(now: float | None = None, mono: float | None = None) -> bool:
    """Called from the SMART poller every 10 s; sends at most once a week, only when enabled, and
    the first time only after a day of running and a round of the stats collector."""
    global _next_check
    mono = time.monotonic() if mono is None else mono
    if mono < _next_check:
        return False
    _next_check = mono + CHECK_EVERY_SECS
    if not endpoint():
        return False
    state = load_state()
    now = time.time() if now is None else now
    if not state["first_seen"]:
        state["first_seen"] = now
        _save(state)
    due_weekly = now - float(state["last_sent"] or 0) >= SEND_EVERY_SECS
    version_changed = bool(state["last_sent"] and str(state.get("last_sent_version") or "") != __version__)
    if not state["enabled"] or (not due_weekly and not version_changed):
        return False
    if now - float(state["first_seen"]) < FIRST_REPORT_AFTER_SECS or not stats_ready():
        return False
    if not state["install_id"]:
        state["install_id"] = secrets.token_hex(16)
        _save(state)
    try:
        ok = send(state)
    except Exception as e:  # offline, receiver down: try again later, quietly
        logger.info("[Health signal] Weekly report not sent: %s", type(e).__name__)
        ok = False
    if ok:
        state["last_sent"] = now
        state["last_sent_version"] = __version__
        _save(state)
    else:
        _next_check = mono + RETRY_AFTER_FAILURE_SECS
    return ok


def status() -> dict[str, Any]:
    state = load_state()
    rid = state["install_id"] or "(a random id, made before the first weekly report)"
    basic = basic_report(rid, state)
    return {
        "enabled": bool(state["enabled"]),
        "details": bool(state["details"]),
        "available": bool(endpoint()),
        "switched_off": switched_off(),
        "last_sent": float(state["last_sent"] or 0),
        "first_report_after": float(state["first_seen"] or 0) + FIRST_REPORT_AFTER_SECS if state["first_seen"] else 0.0,
        "preview": basic,
        "preview_details": _probe("details preview", details_report, {}),
    }
