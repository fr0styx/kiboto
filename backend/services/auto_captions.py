"""Captions made by Kib for a film without subtitles (P1).

Only when a person asks, for one film at a time: nothing here runs by itself. The film's sound
goes, ten minutes at a time, to the Whisper-compatible speech server Kib already uses for
transcripts (transcribe.py, rag config "transcribe_endpoint"), each piece taking its turn on the
GPU behind chat and search. Captions are made on the NAS only: that server must run on this
machine (loopback, its own addresses, or an app on its container networks; ssrf_guard.
on_this_machine), checked again before every piece, since a name can change. A server elsewhere
gets no sound: the request is refused, or a running job stops, with a note that says why. The times the server gives become an SRT file, saved as
name.<language>.srt next to the film, or in the person's own data folder when the folder can't be
written (the route hands in how to save). The player shows it in its subtitles menu when done.

Jobs run one after another on one worker thread, show in the Jobs centre with their progress and
can be cancelled there or from the player. They are kept in memory: a restart forgets them, and
the person can ask again.
"""

from __future__ import annotations

import math
import queue
import threading
import time
import urllib.error
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import ssrf_guard, transcribe
from backend.services.jobs import job_manager

MAX_SECS = 6 * 3600  # longer than any film; the index's own limit (30 min) is for its transcripts
PER_PERSON = 3  # queued or running at once
LINE_CHARS = 42
CUE_CHARS = 2 * LINE_CHARS
KEEP_FINISHED_SECS = 3600.0
ACTIVE = ("queued", "running")

# what Whisper servers say for the language they heard ("english" from OpenAI's API, "en" elsewhere)
LANG_CODES = {
    "english": "en",
    "german": "de",
    "french": "fr",
    "spanish": "es",
    "chinese": "zh",
    "italian": "it",
    "portuguese": "pt",
    "dutch": "nl",
    "japanese": "ja",
    "korean": "ko",
    "russian": "ru",
    "polish": "pl",
    "swedish": "sv",
    "danish": "da",
    "norwegian": "no",
    "finnish": "fi",
    "turkish": "tr",
    "arabic": "ar",
    "hindi": "hi",
    "czech": "cs",
    "greek": "el",
    "hungarian": "hu",
    "ukrainian": "uk",
}

Saver = Callable[[bytes, str], dict[str, Any]]


class Refused(Exception):
    """A request that can't start, with the message key (srv.<key>) that says why."""

    def __init__(self, sentence: str, key: str):
        super().__init__(sentence)
        self.key = key


_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}  # film path -> its job (the last one, finished ones for an hour)
_queue: queue.Queue[str] = queue.Queue()
_worker: dict[str, threading.Thread | None] = {"thread": None}


def _rag_config() -> dict[str, Any]:
    from backend.services.rag_engine import get_rag_engine

    try:
        return get_rag_engine().get_config()
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Captions] Kib's settings could not be read", exc_info=True)
        return {}


def elsewhere(endpoint: str) -> str:
    """Why the speech server may not get a film's sound ('' when it runs on this machine)."""
    why = ssrf_guard.on_this_machine(transcribe.url_for(endpoint)) if endpoint else "No speech server is set."
    if why:
        logger.debug("[Captions] the speech server is not used for captions: %s", why)
    return why


def why_not(cfg: dict[str, Any] | None = None) -> str:
    """Why Kib can't make captions now ("no_server", "not_here"), or "" when it can."""
    endpoint = transcribe.settings(_rag_config() if cfg is None else cfg)["endpoint"]
    if not endpoint:
        return "no_server"
    return "not_here" if elsewhere(endpoint) else ""


NOT_HERE = "Kib makes captions only with a speech server on this Kiboto."


def lang_code(value: str) -> str:
    v = str(value or "").strip().lower()
    if v in LANG_CODES:
        return LANG_CODES[v]
    if len(v) in (2, 3) and v.isalpha():
        return v
    return "und"


# --- times and text -----------------------------------------------------------------------------


def _clock(secs: float) -> str:
    ms = max(0, int(round(secs * 1000)))
    h, rest = divmod(ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _chunks(text: str, size: int) -> list[str]:
    """Words joined into pieces no longer than `size` (a longer word stands alone)."""
    out: list[str] = []
    line = ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > size:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    if line:
        out.append(line)
    return out


def split_cue(start: float, end: float, text: str) -> list[tuple[float, float, str]]:
    """One stretch of speech as cues of at most two lines, the time shared by the length of each."""
    parts = _chunks(" ".join(text.split()), CUE_CHARS)
    if not parts:
        return []
    total = sum(len(p) for p in parts) or 1
    span = max(0.0, end - start)
    out, at = [], start
    for p in parts:
        nxt = at + span * len(p) / total
        out.append((at, nxt, "\n".join(_chunks(p, LINE_CHARS))))
        at = nxt
    return out


def cues_from(answer: dict[str, Any], offset: float, piece_secs: float) -> list[tuple[float, float, str]]:
    """The cues of one piece: from its segments, or (a server that gave only text) spread over the piece."""
    segments = answer.get("segments")
    out: list[tuple[float, float, str]] = []
    if isinstance(segments, list) and segments:
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            text = str(seg.get("text") or "").strip()
            try:
                start, end = float(seg.get("start") or 0), float(seg.get("end") or 0)
            except (TypeError, ValueError):
                continue
            if text and end > start:
                out += split_cue(offset + start, offset + min(end, piece_secs), text)
        return out
    text = str(answer.get("text") or "").strip()
    return split_cue(offset, offset + piece_secs, text) if text else []


def to_srt(cues: list[tuple[float, float, str]]) -> str:
    return "".join(f"{i}\n{_clock(a)} --> {_clock(b)}\n{text}\n\n" for i, (a, b, text) in enumerate(cues, start=1))


# --- jobs ---------------------------------------------------------------------------------------


def _public(job: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "path", "status", "percent", "language", "sidecar", "error", "error_key", "started_at")
    return {k: job.get(k) for k in keys}


def _prune(now: float) -> None:
    for path, job in list(_jobs.items()):
        if job["status"] not in ACTIVE and now - (job.get("finished_at") or now) > KEEP_FINISHED_SECS:
            del _jobs[path]


def state(path: str, user: str) -> dict[str, Any] | None:
    """The film's captions job as its owner sees it (another person's job is not shown)."""
    with _lock:
        job = _jobs.get(path)
        return _public(job) if job and job["owner"] == user.lower() else None


def start(path: str, user: str, language: str, save: Saver, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Queues captions for a film; the film's job that is already queued or running is returned as it is."""
    user = user.lower()
    why = why_not(cfg)
    if why == "no_server":
        raise Refused("Kib has no speech model to make captions with.", "captions_no_server")
    if why:
        raise Refused(NOT_HERE, "captions_not_here")
    name = path.rsplit("/", 1)[-1]
    with _lock:
        _prune(time.time())
        job = _jobs.get(path)
        if job and job["status"] in ACTIVE:
            if job["owner"] != user:
                raise Refused("Someone else is making captions for this film right now.", "captions_other")
            return _public(job)
        if sum(1 for j in _jobs.values() if j["owner"] == user and j["status"] in ACTIVE) >= PER_PERSON:
            raise Refused("You have three films waiting for captions. Try again when one is done.", "captions_busy")
        reg = job_manager.register(
            "captions",
            f"Captions for {name}",
            owner=user,
            cancel=lambda: cancel(path, user),
            title_id="jobs.t.video_captions",
            title_params={"name": name},
        )
        job = {
            "id": reg.id,
            "path": path,
            "owner": user,
            "status": "queued",
            "percent": 0.0,
            "language": lang_code(language) if language else "",
            "sidecar": None,
            "error": None,
            "error_key": None,
            "started_at": time.time(),
            "save": save,
            "cancel": False,
        }
        _jobs[path] = job
        job_manager.update(reg.id, status="queued", percent=0.0)
        _queue.put(path)
        _ensure_worker()
        return _public(job)


def cancel(path: str, user: str, everyone: bool = False) -> bool:
    with _lock:
        job = _jobs.get(path)
        if not job or job["status"] not in ACTIVE or (job["owner"] != user.lower() and not everyone):
            return False
        job["cancel"] = True
        if job["status"] == "queued":
            _finish(job, "cancelled")
        return True


def _ensure_worker() -> None:
    thread = _worker["thread"]
    if thread is None or not thread.is_alive():
        thread = threading.Thread(target=_run, name="kiboto-captions", daemon=True)
        _worker["thread"] = thread
        thread.start()


def _run() -> None:
    while True:
        if run_next(timeout=60):
            continue
        with _lock:
            if _queue.empty():
                _worker["thread"] = None
                return


def run_next(timeout: float = 0.0) -> bool:
    """Makes the next queued film's captions; False when nothing was queued (within `timeout`)."""
    try:
        path = _queue.get(timeout=timeout) if timeout else _queue.get_nowait()
    except queue.Empty:
        return False
    with _lock:
        job = _jobs.get(path)
        if not job or job["status"] != "queued":
            return True
        job["status"] = "running"
    job_manager.update(job["id"], status="running")
    try:
        make(job)
    except (OSError, ValueError, RuntimeError, LookupError, TypeError):  # one film's failure never stops the queue
        logger.warning("[Captions] making captions failed", exc_info=True)
        with _lock:
            _finish(job, "error", "The captions could not be made.", "captions_failed")
    return True


def _finish(job: dict[str, Any], status: str, error: str | None = None, key: str | None = None) -> None:
    """Ends a job (the caller holds _lock)."""
    job.update(status=status, error=error, error_key=key, finished_at=time.time())
    job.pop("save", None)
    if status == "done":
        job["percent"] = 100.0
    job_manager.finish(job["id"], status=status, error=error, error_id=f"srv.{key}" if key else "")


def _progress(job: dict[str, Any], percent: float) -> None:
    with _lock:
        job["percent"] = round(percent, 1)
    job_manager.update(job["id"], percent=job["percent"])


def _heard(answers: list[dict[str, Any]]) -> str:
    for a in answers:
        if a.get("language"):
            return lang_code(str(a["language"]))
    return "und"


def make(job: dict[str, Any], cfg: dict[str, Any] | None = None) -> None:
    """Does the work of one job: the film's sound in pieces, their cues, the SRT saved."""
    from backend.services import gpu_queue

    s = transcribe.settings(_rag_config() if cfg is None else cfg)
    path = job["path"]
    secs = transcribe.duration_secs(path)
    if not secs:
        with _lock:
            _finish(job, "error", "This film has no sound to make captions from.", "captions_no_sound")
        return
    if secs > MAX_SECS:
        with _lock:
            _finish(job, "error", "This film is too long for captions.", "captions_too_long")
        return
    total = max(1, math.ceil(secs / transcribe.PIECE_SECS))
    cues: list[tuple[float, float, str]] = []
    answers: list[dict[str, Any]] = []
    url = transcribe.url_for(s["endpoint"])
    try:
        for i, wav in enumerate(transcribe.wav_pieces(path)):
            if job.get("cancel"):
                with _lock:
                    _finish(job, "cancelled")
                return
            if elsewhere(s["endpoint"]):  # checked before every piece: no sound leaves the NAS
                with _lock:
                    _finish(job, "error", NOT_HERE, "captions_not_here")
                return
            gpu_queue.wait_turn(gpu_queue.INDEX)
            with gpu_queue.use(gpu_queue.INDEX):
                answer = transcribe.send_piece_timed(url, s["model"], wav, job["language"])
            answers.append(answer)
            piece_secs = max(0.0, (len(wav) - 44) / (transcribe.RATE * 2))
            cues += cues_from(answer, i * transcribe.PIECE_SECS, piece_secs)
            _progress(job, min(99.0, (i + 1) * 100.0 / total))
    except (urllib.error.URLError, OSError, ValueError) as e:
        logger.info("[Captions] the speech server failed (%s)", getattr(e, "reason", e))
        with _lock:
            _finish(job, "error", "Kib's speech model did not answer.", "captions_server_failed")
        return
    if not cues:
        with _lock:
            _finish(job, "error", "No speech was heard in this film.", "captions_none_heard")
        return
    language = job["language"] or _heard(answers)
    sidecar = job["save"](to_srt(cues).encode("utf-8"), language)
    with _lock:
        job["language"] = language
        job["sidecar"] = {**sidecar, "language": language, "label": language, "format": "srt"}
        _finish(job, "done")
    logger.info("[Captions] %d cues from %.0f s of sound", len(cues), secs)
