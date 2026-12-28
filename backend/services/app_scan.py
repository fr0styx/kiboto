"""Known weaknesses in app images, with a badge only when there is something to do (ADR 0009).

Off until an administrator turns it on (confirmed). Then Kiboto runs Trivy (app_scan_trivy) to make a
package list (SBOM) of every image an app uses, downloads Trivy's weakness database once a day at the
hour chosen, and matches every list against it. The matching reads only Kiboto's data folder.

When images are read: once per image, when the scan is turned on (one job) and right after an image
first shows up under an app (it was just pulled and started, so its drive is awake), and when an
administrator presses "Scan now" for images not read yet. Never on a timer that reads images. The daily
update waits while the drive under Kiboto's data folder sleeps and runs once it is awake.

What is shown: an app gets a badge only for Critical or High findings that have a fixed version (red
for a fixable Critical or one on CISA's list of weaknesses being exploited, amber for High). The rest is
counted in the app's details. Kiboto never updates an app because of a finding; a newer image is the
fix, and whether the app uses the weak part can't be told from here.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import docker_client
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json, read_json_cached
from backend.services import app_scan_trivy as trivy
from backend.services.way_back_names import is_kept_copy

CONFIG_FILE = os.path.join(DATA_DIR, "app_scan.json")
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")
SERIOUS = ("CRITICAL", "HIGH")
MAX_FINDINGS = 50
DEFAULT_HOUR = 4
WATCH_EVERY = 60.0  # how often the list of apps' images is compared with the lists made
APPS_TTL = 30.0
DAY = 86400
RETRY_AFTER = 3 * 3600  # a database download that failed is tried again after this long
BADGE_AGE = 60.0  # the Apps list asks every few seconds: its badges are worked out at most this often
_RUN = threading.Lock()  # one scan job at a time
_STATE: dict[str, Any] = {"job": None, "watch_at": 0.0, "waiting": False}
_APPS: dict[str, Any] = {"at": 0.0, "apps": {}}
_BADGES: dict[str, Any] = {"at": 0.0, "data": {}}


# --- settings -----------------------------------------------------------------------------------


def config() -> dict[str, Any]:
    data = read_json_cached(CONFIG_FILE, {}, max_age=10.0)
    data = data if isinstance(data, dict) else {}
    hour = data.get("hour")
    return {
        "on": bool(data.get("on")),
        "hour": hour if isinstance(hour, int) and 0 <= hour <= 23 else DEFAULT_HOUR,
        "java": bool(data.get("java")),
        "db_updated_at": float(data.get("db_updated_at") or 0),
        "db_built_at": float(data.get("db_built_at") or 0),
        "db_tried_at": float(data.get("db_tried_at") or 0),
        "last_error": str(data.get("last_error") or ""),
        "last_error_id": str(data.get("last_error_id") or ""),
        "last_error_params": dict(data.get("last_error_params") or {}),
    }


def _store(**fields: Any) -> dict[str, Any]:
    with locked_json(CONFIG_FILE):
        data = read_json(CONFIG_FILE, {})
        data = data if isinstance(data, dict) else {}
        data.update(fields)
        atomic_write_json(CONFIG_FILE, data)
    return config()


def save(on: bool | None = None, hour: int | None = None, java: bool | None = None, actor: str = "") -> dict[str, Any]:
    """Changes the settings. Turning it on starts the first job (database, then every app's image)."""
    if hour is not None and not 0 <= int(hour) <= 23:
        raise ValueError("The hour must be between 0 and 23.")
    if on and not trivy.pinned_ok():
        raise trivy.TrivyError("This Kiboto version has no tested Trivy image recorded, so the scan can't start.")
    before = config()
    fields: dict[str, Any] = {k: v for k, v in (("on", on), ("hour", hour), ("java", java)) if v is not None}
    cfg = _store(**fields)
    if java is False and before["java"]:
        trivy.drop_java_db()
    if on is not None and on != before["on"]:
        audit("app_scan.enable" if on else "app_scan.disable", actor)
    if on and not before["on"]:
        start("all", owner=actor or None)
    return cfg


def audit(event: str, actor: str) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, details={})
    except (OSError, ValueError, TypeError, sqlite3.Error) as e:
        logger.debug("[AppScan] could not write the security log: %s", e)


# --- records: one small file per image -------------------------------------------------------------


def _record_path(image_id: str) -> str:
    return os.path.join(trivy.sub("records"), f"{trivy.hex_of(image_id)}.json")


def record(image_id: str) -> dict[str, Any] | None:
    try:
        data = read_json(_record_path(image_id), None)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _write(image_id: str, **fields: Any) -> dict[str, Any]:
    os.makedirs(trivy.sub("records"), exist_ok=True)
    with locked_json(_record_path(image_id)):
        rec = {**(record(image_id) or {"image_id": image_id}), **fields}
        atomic_write_json(_record_path(image_id), rec)
    _BADGES["at"] = 0.0
    return rec


def _rank(f: dict[str, Any]) -> tuple[int, int]:
    """Fixable serious ones first, then by severity."""
    sev = SEVERITIES.index(f["severity"]) if f["severity"] in SEVERITIES else len(SEVERITIES)
    return (0 if f["fixed"] and f["severity"] in SERIOUS else 1, sev)


def parse_report(report: dict[str, Any]) -> dict[str, Any]:
    """Counts per severity, counts with a fixed version, and the first MAX_FINDINGS findings."""
    seen: dict[tuple[str, str, str], dict[str, Any]] = {}
    for result in report.get("Results") or []:
        for v in (result or {}).get("Vulnerabilities") or []:
            sev = str(v.get("Severity") or "UNKNOWN").upper()
            f = {
                "id": str(v.get("VulnerabilityID") or ""),
                "pkg": str(v.get("PkgName") or ""),
                "installed": str(v.get("InstalledVersion") or ""),
                "fixed": str(v.get("FixedVersion") or ""),
                "severity": sev if sev in SEVERITIES else "UNKNOWN",
                "title": str(v.get("Title") or "")[:200],
                # Trivy's own word on the finding ("fixed", "affected", "will_not_fix", "not_affected"...)
                "status": str(v.get("Status") or "")[:40],
            }
            if f["id"]:
                seen.setdefault((f["id"], f["pkg"], f["installed"]), f)
    found = sorted(seen.values(), key=_rank)
    counts = {s: sum(1 for f in found if f["severity"] == s) for s in SEVERITIES}
    fixable = {s: sum(1 for f in found if f["severity"] == s and f["fixed"]) for s in SEVERITIES}
    return {"counts": counts, "fixable": fixable, "findings": found[:MAX_FINDINGS]}


def kev_ids() -> set[str]:
    """The weaknesses CISA lists as exploited, when that check is on (weakness_feed)."""
    from backend import outside_checks
    from backend.services import weakness_feed

    if not outside_checks.enabled("weakness_feed"):
        return set()
    return {str(e.get("cve")) for e in weakness_feed.stored().get("entries") or [] if e.get("cve")}


def invalidate_badges() -> None:
    """Clears the cached badge map after scan or dismissal changes."""
    _BADGES["at"] = 0.0


def _dismissed_keys(now: float | None = None) -> set[str]:
    """Active 90-day dismissed finding keys (`app|id|pkg`) without importing app_scan_fixes."""
    from backend import config as _cfg

    path = os.path.join(_cfg.DATA_DIR, "app_scan_dismissed.json")
    fx_mod = sys.modules.get("backend.services.app_scan_fixes")
    if fx_mod is not None:
        fx_path = getattr(fx_mod, "DISMISS_FILE", None)
        if isinstance(fx_path, str) and fx_path:
            path = fx_path
    when = time.time() if now is None else now
    data = read_json(path, {})
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return set()
    return {
        k
        for k, v in entries.items()
        if isinstance(k, str) and isinstance(v, dict) and float(v.get("until") or 0) > when
    }


def verdict(
    rec: dict[str, Any],
    kev: set[str],
    *,
    app_name: str = "",
    dismissed_keys: set[str] | None = None,
) -> dict[str, Any]:
    """What an image's record means for the badge: serious (fixable Critical + High), kev, look."""
    fixable = rec.get("fixable") or {}
    crit = int(fixable.get("CRITICAL") or 0)
    high = int(fixable.get("HIGH") or 0)
    findings = [f for f in (rec.get("findings") or []) if isinstance(f, dict)]
    if dismissed_keys and app_name:
        kept: list[dict[str, Any]] = []
        for f in findings:
            key = f"{app_name}|{f.get('id') or ''}|{f.get('pkg') or ''}"
            if key in dismissed_keys:
                if f.get("fixed"):
                    sev = str(f.get("severity") or "").upper()
                    if sev == "CRITICAL":
                        crit = max(0, crit - 1)
                    elif sev == "HIGH":
                        high = max(0, high - 1)
                continue
            kept.append(f)
        findings = kept
    serious = crit + high
    on_list = any(f.get("id") in kev and f.get("fixed") for f in findings)
    look = ""
    if serious:
        look = "red" if crit or on_list else "amber"
    return {"serious": serious, "kev": on_list and bool(serious), "look": look}


# --- which images the apps use -------------------------------------------------------------------


def apps_by_image(force: bool = False) -> dict[str, dict[str, Any]]:
    """{image_id: {"names": [...], "image": ref}} for every container (cached), but the scanner's own and
    the old copies updates kept as the way back: those don't run and are never an app of their own."""
    now = time.time()
    if not force and now - _APPS["at"] < APPS_TTL:
        return _APPS["apps"]
    try:
        status, rows = docker_client.request("GET", "/containers/json?all=1", timeout=10.0)
    except docker_client.DockerError:
        return _APPS["apps"]
    out: dict[str, dict[str, Any]] = {}
    for c in rows if status == 200 and isinstance(rows, list) else []:
        image_id = str(c.get("ImageID") or "")
        if (c.get("Labels") or {}).get("app") == trivy.NAME or not image_id.startswith("sha256:"):
            continue
        name = ((c.get("Names") or [""])[0]).lstrip("/")
        if is_kept_copy(name):
            continue
        entry = out.setdefault(image_id, {"names": [], "image": str(c.get("Image") or "")})
        entry["names"].append(name)
    _APPS.update(at=now, apps=out)
    return out


def missing(apps: dict[str, dict[str, Any]], retry: bool = False) -> list[str]:
    """Images without a package list; with retry also those whose last try failed."""
    out = []
    for image_id in apps:
        rec = record(image_id)
        if rec is None or (retry and not rec.get("sbom_at")):
            out.append(image_id)
    return out


# --- the work ------------------------------------------------------------------------------------


def scan_image(image_id: str, ref: str) -> dict[str, Any]:
    """Package list, then match, for one image. A failure is written down, not raised."""
    try:
        trivy.make_sbom(image_id)
        _write(image_id, image=ref, sbom_at=time.time(), error="")
        return match_image(image_id)
    except (trivy.TrivyError, OSError, docker_client.DockerError) as e:
        logger.info("[AppScan] %s could not be read: %s", ref or image_id[:19], e)
        return _write(image_id, image=ref, error=str(e)[:300], tried_at=time.time())


def match_image(image_id: str) -> dict[str, Any]:
    rec = record(image_id) or {}
    if not rec.get("sbom_at"):
        return rec
    try:
        found = parse_report(trivy.match(image_id))
    except (trivy.TrivyError, OSError, docker_client.DockerError) as e:
        return _write(image_id, error=str(e)[:300])
    found["findings"] = first_seen(found["findings"])
    return _write(image_id, **found, matched_at=time.time(), db_built_at=trivy.db_built_at(), error="")


def _seen_path() -> str:
    return trivy.sub("seen.json")


def first_seen(findings: list[dict[str, Any]], now: float | None = None) -> list[dict[str, Any]]:
    """The findings with the time Kiboto first saw each (weakness, package) in any app's image, kept
    in the scan's folder: "no fix yet upstream" says since when (later-security)."""
    when = time.time() if now is None else now
    os.makedirs(trivy.DIR, exist_ok=True)
    with locked_json(_seen_path()):
        seen = read_json(_seen_path(), {})
        seen = seen if isinstance(seen, dict) else {}
        out = []
        for f in findings:
            key = f"{f.get('id')}|{f.get('pkg')}"
            if not isinstance(seen.get(key), (int, float)):
                seen[key] = when
            out.append({**f, "first_seen": seen[key]})
        atomic_write_json(_seen_path(), seen)
    return out


def _forget_seen(records: list[dict[str, Any]]) -> None:
    """Drops first-seen times of findings no app's image has any more."""
    keep = {f"{f.get('id')}|{f.get('pkg')}" for rec in records for f in rec.get("findings") or []}
    with locked_json(_seen_path()):
        seen = read_json(_seen_path(), None)
        if not isinstance(seen, dict):
            return
        left = {k: v for k, v in seen.items() if k in keep}
        if len(left) != len(seen):
            atomic_write_json(_seen_path(), left)


def prune(apps: dict[str, dict[str, Any]]) -> None:
    """Forgets images no app uses any more (their record and package list)."""
    folder = trivy.sub("records")
    try:
        names = os.listdir(folder)
    except OSError:
        return
    used = {trivy.hex_of(i) for i in apps}
    for name in names:
        hexid = name.removesuffix(".json")
        if name.endswith(".json") and hexid not in used:
            for path in (os.path.join(folder, name), os.path.join(trivy.sub("sbom"), f"{hexid}.cdx.json")):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(path)
    _forget_seen([r for r in (record(i) for i in apps) if r])
    _BADGES["at"] = 0.0


def _error_words(e: Exception | None, prefix: str = "last_") -> dict[str, Any]:
    """How the reader's language says an error, where Kiboto has words for it."""
    return {f"{prefix}error_id": getattr(e, "error_id", ""), f"{prefix}error_params": getattr(e, "error_params", {})}


def _update_db() -> None:
    cfg = _store(db_tried_at=time.time())
    try:
        trivy.ensure_image()
        trivy.update_db(cfg["java"])
    except (trivy.TrivyError, docker_client.DockerError) as e:
        _store(last_error=str(e)[:300], **_error_words(e))
        raise
    _store(db_updated_at=time.time(), db_built_at=trivy.db_built_at(), last_error="", **_error_words(None))


def work(images: str, progress: Callable[[float, str], None]) -> None:
    """One job: the database, then package lists ("all", "missing", "none"), then every match."""
    progress(2.0, "database")
    _update_db()
    apps = apps_by_image(force=True)
    todo = list(apps) if images == "all" else missing(apps, retry=True) if images == "missing" else []
    for n, image_id in enumerate(todo, 1):
        progress(10.0 + 60.0 * n / len(todo), apps[image_id]["image"])
        scan_image(image_id, apps[image_id]["image"])
    left = [i for i in apps if i not in todo]
    for n, image_id in enumerate(left, 1):
        progress(70.0 + 29.0 * n / len(left), apps[image_id]["image"])
        match_image(image_id)
    prune(apps)


def start(images: str, owner: str | None = None) -> str | None:
    """Runs work() as a job of the Jobs centre; its id, or None while one is running already."""
    from backend.services.jobs import job_manager

    if not _RUN.acquire(blocking=False):
        return None
    job = job_manager.register("app_scan", "Check apps for known weaknesses", owner=owner, title_id="jobs.t.app_scan")
    _STATE["job"] = job.id

    def go() -> None:
        try:
            work(images, lambda pct, what: job_manager.update(job.id, percent=round(pct, 1), detail=what))
            job_manager.finish(job.id, "done")
        except (trivy.TrivyError, OSError, docker_client.DockerError) as e:
            logger.warning("[AppScan] scan job stopped: %s", e)
            job_manager.finish(job.id, "error", error=str(e)[:300], **_error_words(e, ""))
        finally:
            _STATE["job"] = None
            _RUN.release()

    threading.Thread(target=go, name="app-scan", daemon=True).start()
    return job.id


def scan_new(image_ids: list[str], apps: dict[str, dict[str, Any]]) -> None:
    """Images that just showed up under an app: read them now, while their drive is awake."""
    if not _RUN.acquire(blocking=False):
        return
    try:
        for image_id in image_ids:
            scan_image(image_id, apps[image_id]["image"])
    finally:
        _RUN.release()


# --- the schedule -----------------------------------------------------------------------------------


def due(now: float, cfg: dict[str, Any]) -> bool:
    """Whether the database update is owed: none since the last time the chosen hour came (a failed
    try waits RETRY_AFTER before the next)."""
    lt = time.localtime(now)
    since = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, cfg["hour"], 0, 0, 0, 0, -1))
    if now < since:
        since -= DAY
    return cfg["db_updated_at"] < since and now - cfg["db_tried_at"] >= RETRY_AFTER


def asleep() -> bool:
    from backend.services.sleep_wait import path_asleep

    return path_asleep(trivy.DIR)


def _sweep() -> None:
    """Once after Kiboto starts, also with the scan off: clears what a run cut off by the restart or a
    power cut left behind. Tried again each minute until the drive is awake and Docker answers."""
    if _STATE.get("swept") or not os.path.isdir(trivy.DIR) or asleep() or not _RUN.acquire(blocking=False):
        return
    try:
        trivy.clear_leftovers()
        _STATE["swept"] = True
    except (trivy.TrivyError, OSError, docker_client.DockerError) as e:
        logger.debug("[AppScan] leftovers not cleared yet: %s", e)
    finally:
        _RUN.release()


def tick(now: float, spawn: Callable[..., Any] | None = None) -> None:
    """The scheduler's minute: new images under apps, and the daily update once it is owed. Nothing
    runs while the drive under the data folder sleeps; what is owed runs when it is awake."""
    _sweep()
    cfg = config()
    if not cfg["on"] or _RUN.locked():
        return
    watch = now - _STATE["watch_at"] >= WATCH_EVERY
    owed = due(now, cfg)
    if not watch and not owed:
        return
    if asleep():
        _STATE["waiting"] = owed
        return
    _STATE["waiting"] = False
    if owed:
        start("none")
        return
    _STATE["watch_at"] = now
    apps = apps_by_image(force=True)
    new = missing(apps)
    if new:
        (spawn or _thread)(scan_new, new, apps)


def _thread(fn: Callable[..., Any], *args: Any) -> None:
    threading.Thread(target=fn, args=args, name="app-scan-new", daemon=True).start()


# --- what is shown ----------------------------------------------------------------------------------


def _row(
    image_id: str,
    info: dict[str, Any],
    kev: set[str],
    *,
    app_name: str = "",
    dismissed_keys: set[str] | None = None,
) -> dict[str, Any]:
    rec = record(image_id) or {}
    counts = dict(rec.get("counts") or {})
    fixable = dict(rec.get("fixable") or {})
    if dismissed_keys and app_name:
        for f in rec.get("findings") or []:
            if not isinstance(f, dict):
                continue
            key = f"{app_name}|{f.get('id') or ''}|{f.get('pkg') or ''}"
            if key in dismissed_keys:
                sev = str(f.get("severity") or "UNKNOWN").upper()
                if sev in counts:
                    counts[sev] = max(0, int(counts[sev] or 0) - 1)
                if f.get("fixed") and sev in fixable:
                    fixable[sev] = max(0, int(fixable[sev] or 0) - 1)
    return {
        "image": info["image"],
        "image_id": image_id,
        "sbom_at": rec.get("sbom_at"),
        "matched_at": rec.get("matched_at"),
        "counts": counts,
        "fixable": fixable,
        "error": rec.get("error") or "",
        **verdict(rec, kev, app_name=app_name, dismissed_keys=dismissed_keys),
    }


def apps() -> list[dict[str, Any]]:
    """One row per app container: its image, counts and the badge's verdict."""
    kev = kev_ids()
    gone = _dismissed_keys()
    rows = []
    for image_id, info in apps_by_image().items():
        for name in info["names"]:
            row = _row(image_id, info, kev, app_name=name, dismissed_keys=gone)
            rows.append({"name": name, **row})
    return sorted(rows, key=lambda r: (-r["serious"], r["name"]))


def status() -> dict[str, Any]:
    cfg = config()
    return {
        **cfg,
        "pinned": trivy.pinned_ok(),
        "job": _STATE["job"],
        "waiting": _STATE["waiting"],
        "apps": apps() if cfg["on"] else [],
    }


def details(image_id: str) -> dict[str, Any]:
    """An image's record with its findings, each marked when CISA lists it as exploited."""
    rec = record(image_id)
    if rec is None:
        raise KeyError(image_id)
    kev = kev_ids()
    findings = [{**f, "kev": f.get("id") in kev} for f in rec.get("findings") or []]
    return {**rec, "findings": findings, **verdict(rec, kev)}


def badges() -> dict[str, dict[str, Any]]:
    """{container name: verdict} for the apps that get a badge; {} while the scan is off."""
    if not config()["on"]:
        return {}
    now = time.time()
    if now - _BADGES["at"] >= BADGE_AGE:
        found = {r["name"]: {k: r[k] for k in ("serious", "kev", "look")} for r in apps() if r["serious"]}
        _BADGES.update(at=now, data=found)
    return _BADGES["data"]


def annotate(containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Apps list with a `weakness` entry on the apps that have a badge (copies; the list is shared)."""
    try:
        found = badges()
    except (OSError, ValueError, docker_client.DockerError) as e:
        logger.debug("[AppScan] no badges: %s", e)
        return containers
    if not found:
        return containers
    return [{**c, "weakness": found[str(c.get("name"))]} if c.get("name") in found else c for c in containers]


def serious_apps() -> list[str]:
    """The apps with a fixable Critical or High finding, for the Security advisor."""
    return sorted(badges())
