"""One view of long-running work: file transfers, media imports, AI re-embedding, cloud syncs,
backup tasks and jobs registered directly (ARCH-4, ARCH-5); jobs_more adds Docker clean-up,
downloads, drive tests and storage checks (NJOB-2).

Every job has the same typed shape (Job). Each engine keeps running its own work; a source
adapter maps its state into Job, and cancel requests go back to that engine. Jobs seen
finishing are kept in a short history that survives restarts.
"""

import os
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services.job_words import detail_fields

ACTIVE = ("queued", "running", "paused")
FINAL = ("done", "error", "cancelled", "partial")  # partial: done, but some files or apps were skipped (jobscv-b)
HISTORY_FILE = os.path.join(DATA_DIR, "jobs_history.json")
HISTORY_KEEP = 100  # finished jobs kept from the sources, and as many registered ones (A11-REL-10)
CLEARED_FILE = os.path.join(DATA_DIR, "jobs_cleared.json")  # ids someone cleared, so sources don't bring them back
CLEARED_KEEP = 200
UNDER_WAY_FILE = os.path.join(DATA_DIR, "jobs_under_way.json")  # app installs under way, for a cut (follow)
RUN = secrets.token_hex(6)  # this run of Kiboto: an install noted by an earlier one was cut off
INSTALL_CUT_SAID = (
    "The installation was cut off: Kiboto stopped before it was done. If {name} is not in Apps, install it again. "
    "If it is there and does not work, remove it and install it again."
)


@dataclass
class Job:
    id: str
    kind: str  # transfer, media_import, ai_reindex, cloud_sync, backup, or a registered kind
    title: str
    status: str = "running"  # queued, running, paused, done, error, cancelled
    owner: str | None = None  # username; None = a system job (admins only)
    percent: float | None = None
    detail: str = ""
    started_at: float | None = None
    finished_at: float | None = None
    error: str | None = None
    can_cancel: bool = False
    # the title's message key and values, so the Jobs centre shows it in the reader's language
    # (NUX-3); `title` is the English, for logs and older pages
    title_id: str = ""
    title_params: dict[str, Any] = field(default_factory=dict)
    # the same for the detail line, when a source has one in the messages ("3 errors corrected so far")
    detail_id: str = ""
    detail_params: dict[str, Any] = field(default_factory=dict)
    # and for the error, when the source words it in the messages ("x could not be updated: ...")
    error_id: str = ""
    error_params: dict[str, Any] = field(default_factory=dict)
    # why a waiting job waits (jobscv-a): "drive_asleep", or a pass's PAUSED_WHY key ("busy", ...)
    wait: str = ""
    # "Start now (wakes it)": a job held for sleeping drives that may be started at once (jobs_waits)
    can_start_now: bool = False
    # jobscv-b: a partly done job's skipped items ({path, error, code; to and name for files}, at most
    # SKIPPED_SHOWN), how many in all, and how "Retry skipped" redoes them ("files", "backup", "apps")
    skipped: list[dict[str, Any]] = field(default_factory=list)
    skipped_n: int = 0
    retry: str = ""
    retry_with: dict[str, Any] = field(default_factory=dict)
    # why a backup failed, as a code the page gives advice for (backup_reasons.REASONS)
    reason: str = ""
    # Pause and Resume keep its place (POST /api/jobs/{id}/pause, /resume); never by stopping it
    can_pause: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


SKIPPED_SHOWN = 100


@dataclass
class _Registered:
    job: Job
    cancel: Callable[[], Any] | None = None
    pause: Callable[[bool], bool] | None = None  # pause(True) holds it where it is, pause(False) goes on


@dataclass
class JobManager:
    _lock: threading.RLock = field(default_factory=threading.RLock)
    _jobs: dict[str, _Registered] = field(default_factory=dict)
    _history: list[dict[str, Any]] = field(default_factory=list)
    _history_loaded: bool = False
    _cleared: set[str] = field(default_factory=set)  # finished jobs someone cleared: not remembered again
    _cleared_at: dict[str, float] = field(default_factory=dict)  # when each was cleared: the oldest go first
    _cut_off_told: bool = False  # what an earlier run left under way is looked at once (_tell_cut_off)

    # --- jobs registered directly -------------------------------------------------
    def register(
        self,
        kind: str,
        title: str,
        owner: str | None = None,
        cancel: Callable[[], Any] | None = None,
        title_id: str = "",
        title_params: dict[str, Any] | None = None,
        pause: Callable[[bool], bool] | None = None,
    ) -> Job:
        job = Job(
            id=f"job:{uuid.uuid4().hex[:10]}",
            kind=kind,
            title=title,
            title_id=title_id,
            title_params=title_params or {},
            owner=owner,
            started_at=time.time(),
            can_cancel=cancel is not None,
            can_pause=pause is not None,
        )
        with self._lock:
            self._jobs[job.id] = _Registered(job, cancel, pause)
        return job

    def update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            reg = self._jobs.get(job_id)
            if reg:
                for k, v in fields.items():
                    if hasattr(reg.job, k):
                        setattr(reg.job, k, v)

    def finish(
        self,
        job_id: str,
        status: str = "done",
        error: str | None = None,
        error_id: str = "",
        error_params: dict[str, Any] | None = None,
        **more: Any,
    ) -> None:
        """Ends a registered job; `more` sets other fields of its last state (a partly done job's
        skipped, skipped_n, retry)."""
        with self._lock:
            reg = self._jobs.pop(job_id, None)
            if not reg:
                return
            reg.job.status, reg.job.error, reg.job.finished_at, reg.job.can_cancel = status, error, time.time(), False
            reg.job.error_id, reg.job.error_params, reg.job.can_pause = error_id, dict(error_params or {}), False
            for k, v in more.items():
                if hasattr(reg.job, k):
                    setattr(reg.job, k, v)
            if status == "done":
                reg.job.percent = 100.0
            self._remember(reg.job.to_dict())

    def forget(self, job_id: str) -> None:
        """Drops a registered job without a line in Finished: it stopped to ask the person first and
        changed nothing (an app update waiting for an admin's password)."""
        with self._lock:
            self._jobs.pop(job_id, None)

    # --- listing and cancelling ---------------------------------------------------------
    def list(self, owner: str | None = None, everyone: bool = False) -> dict[str, list[dict[str, Any]]]:
        """Active jobs and recent history; `everyone` (admins) also sees other people's and system jobs."""
        self._tell_cut_off()
        with self._lock:
            jobs = [r.job.to_dict() for r in self._jobs.values()]
        for name, (lister, _cancel) in SOURCES.items():
            try:
                jobs.extend(j.to_dict() for j in lister())
            except Exception:
                logger.debug(f"[Jobs] source {name} failed", exc_info=True)
        for j in jobs:
            if j["status"] in FINAL:
                self._remember(j)

        def visible(j: dict[str, Any]) -> bool:
            return everyone or (owner is not None and j.get("owner") == owner)

        active = [j for j in jobs if j["status"] in ACTIVE and visible(j)]
        with self._lock:
            self._load_history()
            history = [j for j in reversed(self._history) if visible(j)]
        return {"active": sorted(active, key=lambda j: j.get("started_at") or 0, reverse=True), "history": history}

    def under_way(self) -> "list[Job]":
        """Every job that is not finished, of everyone. Unlike list(), a source that cannot be read
        raises: for a caller that must not take "could not look" for "nothing runs"."""
        with self._lock:
            jobs = [r.job for r in self._jobs.values()]
        for lister, _cancel in list(SOURCES.values()):
            jobs.extend(lister())
        return [j for j in jobs if j.status in ACTIVE]

    def cancel(self, job_id: str, owner: str | None = None, everyone: bool = False) -> bool:
        with self._lock:
            reg = self._jobs.get(job_id)
        if reg:
            if not (everyone or reg.job.owner == owner) or not reg.cancel:
                return False
            reg.cancel()
            return True
        prefix = job_id.split(":", 1)[0]
        lister, canceller = SOURCES.get(prefix, (None, None))
        if not canceller or not lister:
            return False
        job = next((j for j in lister() if j.id == job_id), None)
        if not job or not job.can_cancel or not (everyone or job.owner == owner):
            return False
        return bool(canceller(job_id.split(":", 1)[1]))

    def pause(
        self, job_id: str, on: bool, owner: str | None = None, may: Callable[[tuple[str, ...]], bool] | None = None
    ) -> bool:
        """Holds a job where it is (`on`) or lets it go on (jobscv-b). A registered job's own pause, or
        its source's (PAUSERS), which may ask for scopes of its own (`may` answers for the person).
        Only the person's own job, or any when `owner` is None (an administrator). Never stops one."""
        with self._lock:
            reg = self._jobs.get(job_id)
        if reg:
            if reg.pause is None or not (owner is None or reg.job.owner == owner):
                return False
            return bool(reg.pause(on))
        prefix, _, rest = job_id.partition(":")
        pauser, scopes = PAUSERS.get(prefix, (None, ()))
        lister = SOURCES.get(prefix, (None, None))[0]
        if pauser is None or lister is None:
            return False
        job = next((j for j in lister() if j.id == job_id), None)
        if job is None or not job.can_pause or not (owner is None or job.owner == owner):
            return False
        if scopes and not (may and may(scopes)):
            return False
        return bool(pauser(rest, on))

    def finished(self, job_id: str) -> dict[str, Any] | None:
        """One finished job of the history (a partly done one, for Retry skipped)."""
        with self._lock:
            self._load_history()
            return next((dict(j) for j in self._history if j.get("id") == job_id), None)

    def clear_history(self, owner: str | None = None, everyone: bool = False, unseen: tuple[str, ...] = ()) -> int:
        """Removes the finished jobs this person sees from the history (an administrator's: all of
        them, but the kinds in `unseen`, which they do not see); running jobs aren't touched.
        Returns how many went."""
        with self._lock:
            self._load_history()
            keep, gone = [], []
            for j in self._history:
                mine = everyone or (owner is not None and j.get("owner") == owner)
                (gone if mine and j.get("kind") not in unseen else keep).append(j)
            if not gone:
                return 0
            self._history = keep
            for j in gone:
                self._clear(j["id"])
            try:
                atomic_write_json(HISTORY_FILE, self._history)
                atomic_write_json(CLEARED_FILE, self._cleared_kept())
            except OSError:
                logger.debug("[Jobs] could not save the job history", exc_info=True)
        return len(gone)

    def dismiss(self, job_id: str, owner: str | None = None, everyone: bool = False) -> bool:
        """Removes one finished job from the history (Jobs' Needs you card after a look); only the
        person's own unless `everyone`. Running jobs are never touched."""
        with self._lock:
            self._load_history()
            hit = next(
                (
                    j
                    for j in self._history
                    if j.get("id") == job_id and (everyone or (owner and j.get("owner") == owner))
                ),
                None,
            )
            if hit is None:
                return False
            self._history = [j for j in self._history if j is not hit]
            self._clear(job_id)
            try:
                atomic_write_json(HISTORY_FILE, self._history)
                atomic_write_json(CLEARED_FILE, self._cleared_kept())
            except OSError:
                logger.debug("[Jobs] could not save the job history", exc_info=True)
        return True

    def _tell_cut_off(self) -> None:
        """The installs an earlier run of Kiboto left under way (the power, a restart), once, as failed
        jobs. They were in memory only, so an install cut off was mentioned nowhere."""
        with self._lock:
            if self._cut_off_told:
                return
            self._cut_off_told = True
        for job_id, note in _under_way().items():
            if note.get("run") == RUN or not isinstance(note.get("job"), dict):
                continue
            job = {**note["job"], "status": "error", "finished_at": time.time()}
            name = str((job.get("title_params") or {}).get("name") or job.get("title") or "")
            said = {"error_id": "jobs.e.app_install_cut", "error_params": {"name": name}}
            self._remember({**job, **said, "error": INSTALL_CUT_SAID.format(name=name)})
            _note_under_way(job_id, None)

    # --- history -------------------------------------------------------------------------
    def _clear(self, job_id: str) -> None:
        self._cleared.add(job_id)
        self._cleared_at[job_id] = time.time()

    def _cleared_kept(self) -> "list[str]":
        """The newest CLEARED_KEEP cleared ids, oldest first: trimmed by when, not by name (A11-REL-10)."""
        return sorted(self._cleared, key=lambda i: (self._cleared_at.get(i, 0.0), i))[-CLEARED_KEEP:]

    def _remember(self, job: dict[str, Any]) -> None:
        with self._lock:
            self._load_history()
            if job["id"] in self._cleared or any(h["id"] == job["id"] for h in self._history):
                return
            same = [h for h in self._history if _slot(h) == _slot(job)]
            if len(same) >= HISTORY_KEEP and _ended(job) <= min(_ended(h) for h in same):
                return  # older than every job kept: it would go again at once, and come back at the next look
            self._history.append(job)
            self._history = _trimmed(self._history)
            try:
                atomic_write_json(HISTORY_FILE, self._history)
            except OSError:
                logger.debug("[Jobs] could not save the job history", exc_info=True)

    def _load_history(self) -> None:
        if not self._history_loaded:
            data = read_json(HISTORY_FILE, [])
            self._history = data if isinstance(data, list) else []
            self._history_loaded = True
            cleared = read_json(CLEARED_FILE, [])
            cleared = [str(i) for i in cleared] if isinstance(cleared, list) else []
            self._cleared = set(cleared)
            self._cleared_at = {i: float(n) for n, i in enumerate(cleared)}  # kept oldest first


def _under_way() -> dict[str, dict[str, Any]]:
    data = read_json(UNDER_WAY_FILE, {})
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _note_under_way(job_id: str, job: Job | None) -> None:
    """Notes an install as under way, on the drive before it begins; None: it is over."""
    try:
        with locked_json(UNDER_WAY_FILE):
            notes = _under_way()
            if notes.pop(job_id, None) is None and job is None:
                return
            if job is not None:
                notes[job_id] = {"job": job.to_dict(), "run": RUN}
            atomic_write_json(UNDER_WAY_FILE, notes)
    except OSError:
        logger.warning("[Jobs] an install under way could not be noted", exc_info=True)


def _slot(job: dict[str, Any]) -> str:
    """Registered jobs (an app update's result) keep their own room in the history, so a hundred
    finished copies never push them out before their Retry is used (A11-REL-10)."""
    return "registered" if str(job.get("id") or "").startswith("job:") else "source"


def _ended(job: dict[str, Any]) -> float:
    return float(job.get("finished_at") or 0)


def _trimmed(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The history with at most HISTORY_KEEP of each slot: the ones that ended first go."""
    drop: set[int] = set()
    for slot in ("registered", "source"):
        same = [h for h in history if _slot(h) == slot]
        drop.update(id(h) for h in sorted(same, key=_ended)[: max(0, len(same) - HISTORY_KEEP)])
    return [h for h in history if id(h) not in drop]


# --- source adapters ------------------------------------------------------------------------
_TRANSFER_STATUS = {
    "pending": "queued",
    "queued": "queued",
    "running": "running",
    "paused": "paused",
    "completed": "done",
    "done": "done",
    "failed": "error",
    "interrupted": "error",
    "error": "error",
    "cancelled": "cancelled",
}


_TRANSFER_TITLES = ("move", "copy", "archive_create", "archive_extract")


def _transfers() -> list[Job]:
    from backend.services.fs_transfer import transfer_manager

    out = []
    for t in transfer_manager.list_tasks():
        status = _TRANSFER_STATUS.get(str(t.get("status")), "running")
        n = len(t.get("sources") or [])
        action = str(t.get("action") or "")
        failed = int((t.get("result") or {}).get("failed") or 0)
        partly: dict[str, Any] = {}
        if status == "done" and failed and action in ("copy", "move"):
            status = "partial"  # some items could not go: listed, with where each was going (jobscv-b)
            partly = {
                "skipped": transfer_manager.skipped_of(str(t["id"]))[:SKIPPED_SHOWN],
                "skipped_n": failed,
                "retry": "files",
                "retry_with": {"action": action, "policy": str(t.get("collision_policy") or "merge")},
            }
            total = int(t.get("total_files") or 0)
            if total >= failed:  # "3 of 41 files couldn't be copied to Den" (the server says it in English too)
                place = os.path.basename(str(t.get("destination") or "").rstrip("/")) or str(t.get("destination") or "")
                verb = "moved" if action == "move" else "copied"
                partly["title"] = f"{failed} of {total} files couldn’t be {verb} to {place}"
                partly["title_id"] = f"jobs.w.partly_{action}"
                partly["title_params"] = {"n": failed, "all": total, "place": place}
        # a zip being made read "Transfer 2 items to /folder" (SET-13)
        title = {
            "move": f"Move {n} item(s) to {t.get('destination')}",
            "copy": f"Copy {n} item(s) to {t.get('destination')}",
            "archive_create": f"Make an archive from {n} item(s)",
            "archive_extract": f"Unpack an archive into {t.get('destination')}",
        }.get(action, f"Transfer {n} item(s) to {t.get('destination')}")
        words = {
            "title": title,
            "title_id": f"jobs.t.{action}" if action in _TRANSFER_TITLES else "jobs.t.transfer",
            "title_params": {"n": n, "dest": t.get("destination") or ""},
        }
        words.update({k: partly.pop(k) for k in ("title", "title_id", "title_params") if k in partly})
        out.append(
            Job(
                id=f"transfer:{t['id']}",
                kind="transfer",
                **words,
                status=status,
                owner=t.get("owner"),
                percent=t.get("percent"),
                detail=t.get("current_file") or "",
                started_at=t.get("started_at") or t.get("created_at"),
                finished_at=t.get("completed_at"),
                error=t.get("error"),
                can_cancel=status in ACTIVE,
                **partly,
            )
        )
    return out


def _cancel_transfer(task_id: str) -> bool:
    from backend.services.fs_transfer import transfer_manager

    return transfer_manager.cancel_task(task_id)


def _media_import() -> list[Job]:
    from backend.state import Z_STATE

    if not Z_STATE.copy_active:
        return []
    p = Z_STATE.copy.snapshot()
    total = p.get("total") or 0
    pct = round(100.0 * (p.get("copied") or 0) / total, 1) if total else None
    return [
        Job(
            id="copy:media",
            kind="media_import",
            title="Import from the SD card / USB drive",
            title_id="jobs.t.media_import",
            status="paused" if Z_STATE.copy_paused else "running",
            percent=pct,
            detail=str(p.get("file") or ""),
            started_at=p.get("start"),
            can_cancel=True,
        )
    ]


def _cancel_media_import(_id: str) -> bool:
    from backend.state import Z_STATE

    Z_STATE.copy_abort_flag = True
    Z_STATE.copy_overwrite_choice = "cancel"
    Z_STATE.copy_confirm_event.set()
    return True


def _reindex() -> list[Job]:
    from backend.services.rag_reindex_status import REINDEX_STATUS

    status = str(REINDEX_STATUS.get("status") or "idle")
    if status not in ("running", "paused"):
        return []
    return [
        Job(
            id="reindex:ai",
            kind="ai_reindex",
            title="Re-embedding the AI index",
            title_id="jobs.t.reindex",
            status=status,
            percent=REINDEX_STATUS.get("percentage"),
            detail=f"{REINDEX_STATUS.get('completed', 0)} of {REINDEX_STATUS.get('total', 0)} chunks",
            detail_id="jobs.d.chunks",
            detail_params={"done": REINDEX_STATUS.get("completed", 0), "all": REINDEX_STATUS.get("total", 0)},
        )
    ]


def _cloud_syncs() -> list[Job]:
    from backend.services.rclone_engine import get_rclone_engine

    out = []
    for j in get_rclone_engine().get_sync_jobs():
        raw = str(j.get("status") or "running")
        status = {
            "running": "running",
            "completed": "done",
            "success": "done",
            "failed": "error",
            "error": "error",
        }.get(raw, raw)
        out.append(
            Job(
                id=f"sync:{j['id']}",
                kind="cloud_sync",
                title=f"{str(j.get('action') or 'sync').title()} {j.get('src')} → {j.get('dst')}",
                title_id=f"jobs.t.cloud_{j.get('action') or 'sync'}"
                if (j.get("action") or "sync") in ("sync", "copy", "move")
                else "",
                title_params={"src": j.get("src") or "", "dst": j.get("dst") or ""},
                status=status if status in ACTIVE + FINAL else "running",
                percent=j.get("percent"),
                started_at=j.get("started_at"),
                finished_at=j.get("completed_at"),
                error=j.get("error"),
            )
        )
    return out


_BACKUP_ENDED = {"success": "done", "error": "error", "interrupted": "error"}
BACKUP_RECENT_S = 2 * 86400  # a backup run that ended within this long is offered to the history


def _backups(now: float | None = None) -> list[Job]:
    """A backup job running now, and its last run when it ended lately (jobscv-a: a failed one showed
    nowhere in Jobs). Each ended run has an id of its own, so the next run is remembered too."""
    from backend.services.backup_engine import get_backup_jobs

    now = time.time() if now is None else now
    out = []
    for j in get_backup_jobs():
        name = j.get("name") or ""
        status = "running" if j.get("last_status") == "running" else _BACKUP_ENDED.get(str(j.get("last_status")))
        ended = float(j.get("last_run_at") or 0)
        if status is None or (status != "running" and now - ended > BACKUP_RECENT_S):
            continue
        partly: dict[str, Any] = {}
        if status == "error" and j.get("last_skipped"):
            status = "partial"  # the rest was copied; these files were not (jobscv-b)
            partly = {
                "skipped": list(j["last_skipped"])[:SKIPPED_SHOWN],
                "skipped_n": int(j.get("last_skipped_n") or len(j["last_skipped"])),
                "retry": "backup",
            }
        if status == "running" and j.get("paused"):
            status = "paused"
        out.append(
            Job(
                id=f"backup:{j['id']}" if status in ACTIVE else f"backup:{j['id']}:{int(ended)}",
                kind="backup",
                title=f"Backup: {name}",
                title_id="jobs.t.backup",
                title_params={"name": name},
                status=status,
                started_at=j.get("last_started_at"),
                finished_at=None if status in ACTIVE else ended,
                error=j.get("last_error") if status in ("error", "partial") else None,
                reason=str(j.get("last_reason") or "") if status in ("error", "partial") else "",
                can_pause=status in ("running", "paused") and bool(j.get("run_sync")),
                **partly,
            )
        )
    return out


def _pause_backup(job_id: str, on: bool) -> bool:
    from backend.services.backup_engine import pause_run

    return pause_run(job_id, on)


# prefix -> (list jobs, cancel by id or None)
def _ai_index() -> list[Job]:
    """The AI index learning new and changed files (NJOB-1), when the engine is up and busy."""
    from backend.services import rag_engine

    eng = rag_engine._RAG_ENGINE  # never start the engine just to look
    state = str(getattr(eng, "_sync_state", "idle") or "idle") if eng is not None else "idle"
    if state not in ("running", "paused", "stopping"):
        return []
    prog = dict(getattr(eng, "_sync_progress", {}) or {})
    status = "paused" if state == "paused" else "running"
    detail = (
        f"{prog.get('indexed_files', 0)} indexed, {prog.get('skipped_unchanged', 0)} unchanged, "
        f"{prog.get('deferred_standby', 0)} waiting for sleeping disks"
    )
    return [
        Job(
            id="aiindex:sync",
            kind="ai_index",
            title="Indexing files for AI search",
            title_id="jobs.t.ai_index",
            status=status,
            detail=detail,
            detail_id="jobs.d.ai_index",
            detail_params={
                "indexed": prog.get("indexed_files", 0),
                "unchanged": prog.get("skipped_unchanged", 0),
                "waiting": prog.get("deferred_standby", 0),
            },
            started_at=prog.get("started_at"),
            can_cancel=state in ("running", "paused"),
        )
    ]


def _cancel_ai_index(_id: str) -> bool:
    from backend.services import rag_engine

    if rag_engine._RAG_ENGINE is None:
        return False
    rag_engine._RAG_ENGINE.stop_sync()
    return True


SOURCES: dict[str, tuple[Callable[[], list[Job]], Callable[[str], bool] | None]] = {
    "transfer": (_transfers, _cancel_transfer),
    "copy": (_media_import, _cancel_media_import),
    "reindex": (_reindex, None),
    "sync": (_cloud_syncs, None),
    "backup": (_backups, None),  # Pause: PAUSERS
    "aiindex": (_ai_index, _cancel_ai_index),
}  # thumb_prefetch adds "thumbs" itself (it imports this module, not the other way round)

# prefix -> (pause(id, on) of that source's job, the scopes it asks besides the job's own rule)
PAUSERS: dict[str, tuple[Callable[[str, bool], bool], tuple[str, ...]]] = {
    "backup": (_pause_backup, ("backup:write", "backup:manage", "system:config")),
}

job_manager = JobManager()


# --- reporting helpers for work that runs on its own (NJOB-2) ------------------------------------
PAUSED_WHY = {
    "busy": "Waiting until the NAS is idle",
    "standby": "Waiting for a sleeping disk",
    "outside-schedule": "Waiting for the AI learning hours",
    "error": "The last try failed; trying again shortly",
}
# a pass that was turned off ends its row as stopped, not done (its work is not finished)
STOPPED_WHY = {"disabled": "Turned off"}
PROGRESS_EVERY_S = 60.0


class PassReport:
    """A background pass in the Jobs centre: listed from its first piece of work, shown as paused
    while it waits, and moved to the history when it runs out of work."""

    def __init__(self, kind: str, title: str, title_id: str, pausable: bool = False) -> None:
        self.kind, self.title, self.title_id = kind, title, title_id
        self.job_id: str | None = None
        self._progress: tuple[str, float | None] = ("", None)
        self._progress_at = 0.0
        # Jobs' Pause (jobscv-b): a pass whose loop looks at `held` between two steps may be paused
        self.pausable = pausable
        self.held = threading.Event()

    def hold(self, on: bool) -> bool:
        """Pause (`on`) or Resume from Jobs: the loop finishes its step and waits while held."""
        if on:
            self.held.set()
        else:
            self.held.clear()
        if self.job_id is not None:
            job_manager.update(self.job_id, status="paused" if on else "running", wait="")
        return True

    def note(
        self, state: str, progress: Callable[[], tuple[str, float | None]], worked: tuple[str, ...] = ("done",)
    ) -> None:
        """One step's outcome: work done (`worked`), a wait (PAUSED_WHY), turned off (STOPPED_WHY)
        or nothing left to do. `progress` (detail, percent) is asked at most once a minute while
        the pass works, and once more when its row ends, so the row keeps the final count."""
        if state in worked:
            if self.job_id is None:
                pause = self.hold if self.pausable else None
                self.job_id = job_manager.register(self.kind, self.title, title_id=self.title_id, pause=pause).id
                self._progress_at = 0.0
            now = time.time()
            if now - self._progress_at >= PROGRESS_EVERY_S:
                self._progress, self._progress_at = progress(), now
            detail, percent = self._progress
            status = "paused" if self.held.is_set() else "running"
            job_manager.update(
                self.job_id, status=status, detail=str(detail), **detail_fields(detail), percent=percent, wait=""
            )
        elif state in PAUSED_WHY:
            if self.job_id is not None:  # the Jobs app words the wait from its key
                job_manager.update(
                    self.job_id, status="paused", detail=PAUSED_WHY[state], **detail_fields(""), wait=state
                )
        elif self.job_id is not None:
            detail = progress()[0]
            if state in STOPPED_WHY:
                detail = f"{STOPPED_WHY[state]}: {detail}" if detail else STOPPED_WHY[state]
            job_manager.update(self.job_id, detail=str(detail), **detail_fields(detail))
            job_manager.finish(self.job_id, status="cancelled" if state in STOPPED_WHY else "done")
            self.job_id = None


def follow(
    events: Iterable[dict[str, Any]],
    kind: str,
    title: str,
    title_id: str = "",
    title_params: dict[str, Any] | None = None,
    owner: str | None = None,
) -> Iterator[dict[str, Any]]:
    """Passes a progress stream's events on and mirrors them in the Jobs centre: percent and message
    as they come, done or failed at the end, cancelled when the stream stops early (its window was
    closed, which stops the work). Cut off by the power or a restart, it is told after the next start
    (_tell_cut_off)."""
    job = job_manager.register(kind, title, owner=owner, title_id=title_id, title_params=title_params)
    _note_under_way(job.id, job)
    status, error = "cancelled", None
    try:
        for ev in events:
            if ev.get("step") == "error":
                status, error = "error", str(ev.get("message") or ev.get("error") or "Failed")
            elif ev.get("done"):
                status = "done"
            else:
                job_manager.update(job.id, percent=ev.get("percent"), detail=str(ev.get("message") or ""))
            yield ev
    finally:
        job_manager.finish(job.id, status=status, error=error)
        _note_under_way(job.id, None)
