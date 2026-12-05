"""THE FACE MODEL DOWNLOAD for People in photos (photo_faces.py, face_model.py).

Kiboto's image carries no face model. When an administrator turns People on and agrees to the
one-time download, this module fetches four fixed files and nothing else:

- the YuNet face detector (MIT) and the SFace recogniser (Apache-2.0) from the OpenCV Zoo
  repository, at one fixed commit;
- the opencv-python-headless (Apache-2.0) and NumPy (BSD-3-Clause) wheels for this machine from
  PyPI (Linux on x86-64 or ARM64, CPython 3.13: the image's Python).

Every file has a fixed address and a fixed SHA-256. Nothing a person types can change either. A
file that does not match is deleted and the download says so. The files are kept in
`<DATA_DIR>/models/faces/`; the two wheels are unpacked into `site/` beside them. That folder is
used only by the face reader, a `python -I` process of its own that the worker starts when it loads
the model (face_yunet.py, face_reader.py): it never joins the web process's `sys.path`, and OpenCV
and NumPy never load there. Each load checks every file again: the four downloads against their
pins and every unpacked file against the RECORD inside its verified wheel (a changed or added file
is refused, and the folder is unpacked again from the verified wheels).

Downloads go through safe_fetch.safe_open (every address checked, HTTPS only here, timeouts). A
download can be cancelled; a restart in the middle carries on from the part already fetched when the
server allows it, and starts the file again when it does not.
"""

from __future__ import annotations

import base64
import contextlib
import csv
import hashlib
import http.client
import io
import os
import platform
import shutil
import stat
import sys
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from backend import config
from backend.config import logger
from backend.services import face_model, safe_fetch
from backend.services.jobs import job_manager

CHUNK = 512 * 1024
TIMEOUT = 30.0
PYTHON = (3, 13)
MAX_UNPACKED = 700 * 1024 * 1024  # both wheels unpacked are about 200 MB; more is not a real wheel
SITE = "site"
MARKER = ".kiboto-unpacked"
HOSTS = frozenset({"media.githubusercontent.com", "files.pythonhosted.org"})
_ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/"
_PYPI = "https://files.pythonhosted.org/packages/"


@dataclass(frozen=True)
class Pin:
    name: str  # the file's name in models/faces
    url: str
    sha256: str
    size: int
    title: str
    licence: str
    wheel: bool = False


MODELS = (
    Pin(
        "face_detection_yunet_2023mar.onnx",
        _ZOO + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        232589,
        "YuNet face detector",
        "MIT",
    ),
    Pin(
        "face_recognition_sface_2021dec.onnx",
        _ZOO + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
        38696353,
        "SFace face recogniser",
        "Apache-2.0",
    ),
)
_OPENCV = "opencv-python-headless 4.14.0.94"
_NUMPY = "NumPy 2.5.5"
WHEELS = {
    "x86_64": (
        Pin(
            "opencv_python_headless-4.14.0.94-cp37-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
            _PYPI + "de/06/14c8c5d331bc72738683a9b227966aceaa4c6d08752f33d64578aebcb6f8/"
            "opencv_python_headless-4.14.0.94-cp37-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
            "5e02669eac0ba67b2a22d7245af1e8ee1a2ef1185ee526a063d8f0555224bd52",
            57534165,
            _OPENCV,
            "Apache-2.0",
            True,
        ),
        Pin(
            "numpy-2.5.5-cp313-cp313-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
            _PYPI + "40/d6/68dd5a83914bbcaf32b3165993f7955979916708cb0156d1e28231e18803/"
            "numpy-2.5.5-cp313-cp313-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
            "824025655df929268bfe6b47ed91a00d14209a6f760847cf150be446829e1ce4",
            15713899,
            _NUMPY,
            "BSD-3-Clause",
            True,
        ),
    ),
    "aarch64": (
        Pin(
            "opencv_python_headless-4.14.0.94-cp37-abi3-manylinux2014_aarch64.manylinux_2_17_aarch64.whl",
            _PYPI + "7d/91/83c51e3fe000b5dfce4f3be5c5d320e07ebab5c1742abc4e45674503f90f/"
            "opencv_python_headless-4.14.0.94-cp37-abi3-manylinux2014_aarch64.manylinux_2_17_aarch64.whl",
            "29714d7716dbfddf9fec20ffb878765e94ccaecd7d3ebd6750877420296e2dc5",
            35405458,
            _OPENCV,
            "Apache-2.0",
            True,
        ),
        Pin(
            "numpy-2.5.5-cp313-cp313-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl",
            _PYPI + "57/06/de83b859944409bb9058bc6110581a3d7fc1f54d6df1222744911d7f6b19/"
            "numpy-2.5.5-cp313-cp313-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl",
            "ae2b8285d0b4eed24739c3ca9ec0fa424a0247489c01e1d5fe2815a599e11d33",
            15278148,
            _NUMPY,
            "BSD-3-Clause",
            True,
        ),
    ),
}
_MACHINES = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}


class FetchError(Exception):
    """A download or check that failed, with the code the Photos app words for the reader."""

    def __init__(self, code: str, message: str, **params: Any) -> None:
        super().__init__(message)
        self.code, self.params = code, params


class _Cancelled(Exception):
    pass


# ---------- where and for which machine ----------


def folder() -> str:
    return os.path.join(config.DATA_DIR, "models", "faces")


def _machine() -> str:
    return platform.machine().lower()


def _python() -> tuple[int, int]:
    return sys.version_info[:2]


def _system() -> str:
    return sys.platform


def platform_key() -> str | None:
    """x86_64 or aarch64 when this machine can run the pinned wheels, else None."""
    if _system() != "linux" or _python() != PYTHON:
        return None
    return _MACHINES.get(_machine())


def pins(key: str | None = None) -> tuple[Pin, ...]:
    key = key or platform_key()
    if key not in WHEELS:
        py = ".".join(str(n) for n in _python())
        raise FetchError(
            "face_model_platform",
            f"The face model runs on Linux on x86-64 or ARM64 with Python 3.13; this NAS is {_system()} "
            f"on {_machine() or 'an unknown processor'} with Python {py}.",
            machine=_machine(),
            python=py,
        )
    return MODELS + WHEELS[str(key)]


def _path(pin: Pin) -> str:
    return os.path.join(folder(), pin.name)


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _matches(path: str, pin: Pin) -> bool:
    try:
        return os.path.getsize(path) == pin.size and sha256_of(path) == pin.sha256
    except OSError:
        return False


def _remove(path: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


def ready() -> bool:
    """Whether every file is here and the wheels were unpacked (cheap: nothing is hashed)."""
    try:
        want = pins()
    except FetchError:
        return False
    if not all(os.path.isfile(_path(p)) for p in want):
        return False
    return _marker_text(want) == _read_marker()


def _marker_text(want: tuple[Pin, ...]) -> str:
    return "\n".join(p.sha256 for p in want if p.wheel)


def _read_marker() -> str:
    try:
        with open(os.path.join(folder(), SITE, MARKER), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ---------- one download ----------


def _open(url: str, headers: dict[str, str]) -> Any:
    """The pinned address through Kiboto's checked opener; HTTPS on the known hosts only."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS:
        raise FetchError("face_model_address", "Kiboto fetches the face model only from its fixed addresses.")
    resp = safe_fetch.safe_open(url, context="public", headers=headers, timeout=TIMEOUT)
    if not str(getattr(resp, "url", url)).startswith("https://"):
        resp.close()
        raise FetchError("face_model_address", "The download was sent to an address without HTTPS.")
    return resp


def fetch_one(pin: Pin, progress: Callable[[int], None], cancelled: Callable[[], bool]) -> None:
    """Fetches one pinned file into models/faces, carrying on from a part left by a restart."""
    final = _path(pin)
    if _matches(final, pin):
        progress(pin.size)
        return
    _remove(final)
    part = final + ".part"
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if have >= pin.size:
        _remove(part)
        have = 0
    try:
        resp = _open(pin.url, {"Range": f"bytes={have}-"} if have else {})
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise FetchError("face_model_network", f"The download stopped: {e}", reason=str(e)) from e
    try:
        if resp.status == 200:
            have = 0
        elif resp.status != 206 or not have:
            raise FetchError("face_model_network", f"The server answered {resp.status}.", reason=str(resp.status))
        progress(have)
        _copy_body(resp, part, have, pin, progress, cancelled)
    finally:
        resp.close()
    if not _matches(part, pin):
        _remove(part)
        raise FetchError(
            "face_model_mismatch",
            f"{pin.name} is not the file Kiboto expects (its fingerprint differs), so it was deleted.",
            name=pin.name,
        )
    os.replace(part, final)


def _copy_body(resp: Any, part: str, have: int, pin: Pin, progress: Callable[[int], None], cancelled: Any) -> None:
    with open(part, "ab" if have else "wb") as out:
        while True:
            if cancelled():
                raise _Cancelled
            try:
                chunk = resp.read(CHUNK)
            except (OSError, ValueError, http.client.HTTPException) as e:
                raise FetchError("face_model_network", f"The download stopped: {e}", reason=str(e)) from e
            if not chunk:
                return
            have += len(chunk)
            if have > pin.size:
                raise FetchError(
                    "face_model_mismatch",
                    f"{pin.name} is larger than the file Kiboto expects, so it was deleted.",
                    name=pin.name,
                )
            out.write(chunk)
            progress(len(chunk))


# ---------- the wheels' folder ----------


def _member_ok(info: zipfile.ZipInfo) -> bool:
    parts = PurePosixPath(info.filename).parts
    if not parts or info.filename.startswith("/") or ".." in parts or "\\" in info.filename:
        return False
    return not stat.S_ISLNK(info.external_attr >> 16)


def _unpack_into(wheel: str, site: str, cancelled: Callable[[], bool] | None = None) -> None:
    with zipfile.ZipFile(wheel) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if not all(_member_ok(i) for i in infos) or sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise FetchError("face_model_package", f"{os.path.basename(wheel)} is not a package Kiboto can unpack.")
        for info in infos:
            if cancelled is not None and cancelled():
                raise _Cancelled
            target = os.path.join(site, *PurePosixPath(info.filename).parts)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, CHUNK)


def unpack(want: tuple[Pin, ...], cancelled: Callable[[], bool] | None = None) -> str:
    """Unpacks the verified wheels into a new site folder and puts it in place of the old one;
    `cancelled` is asked between files (the new folder is deleted and _Cancelled raised)."""
    base = folder()
    site, fresh = os.path.join(base, SITE), os.path.join(base, SITE + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    os.makedirs(fresh, mode=0o750)
    try:
        for pin in want:
            if pin.wheel:
                _unpack_into(_path(pin), fresh, cancelled)
        with open(os.path.join(fresh, MARKER), "w", encoding="utf-8") as f:
            f.write(_marker_text(want))
    except (OSError, zipfile.BadZipFile, FetchError, _Cancelled):
        shutil.rmtree(fresh, ignore_errors=True)
        raise
    shutil.rmtree(site, ignore_errors=True)
    os.replace(fresh, site)
    return site


def _b64_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return base64.urlsafe_b64encode(h.digest()).rstrip(b"=").decode("ascii")


def _expected(wheel: str) -> dict[str, tuple[str, bytes | None]]:
    """Every file of a verified wheel: its RECORD hash, or its bytes where RECORD gives none."""
    out: dict[str, tuple[str, bytes | None]] = {}
    with zipfile.ZipFile(wheel) as z:
        names = [i.filename for i in z.infolist() if not i.is_dir()]
        record = next((n for n in names if n.count("/") == 1 and n.endswith(".dist-info/RECORD")), "")
        hashes: dict[str, str] = {}
        if record:
            for row in csv.reader(io.TextIOWrapper(z.open(record), encoding="utf-8")):
                if len(row) >= 2 and row[1].startswith("sha256="):
                    hashes[row[0]] = row[1][len("sha256=") :]
        for n in names:
            out[n] = (hashes[n], None) if n in hashes else ("", z.read(n))
    return out


def site_problems(want: tuple[Pin, ...]) -> list[str]:
    """What in the site folder differs from the verified wheels (Python's own caches are dropped)."""
    site = os.path.join(folder(), SITE)
    expected: dict[str, tuple[str, bytes | None]] = {MARKER: ("", _marker_text(want).encode())}
    for pin in want:
        if pin.wheel:
            expected.update(_expected(_path(pin)))
    seen: set[str] = set()
    problems: list[str] = []
    for root, dirs, files in os.walk(site):
        for d in [d for d in dirs if d == "__pycache__"]:
            shutil.rmtree(os.path.join(root, d), ignore_errors=True)
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, site).replace(os.sep, "/")
            seen.add(rel)
            if rel not in expected or os.path.islink(full) or not _same(full, *expected[rel]):
                problems.append(rel)
    problems += sorted(set(expected) - seen)
    return problems


def _same(path: str, digest: str, content: bytes | None) -> bool:
    if content is not None:
        with open(path, "rb") as f:
            return f.read(len(content) + 1) == content
    return _b64_sha256(path) == digest


# ---------- the download task ----------

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"thread": None, "cancel": None, "done": 0, "total": 0, "file": "", "error": None}
_STATE["broken"] = False  # the files are here but the model would not start: not tried again until they change


def _set(**fields: Any) -> None:
    with _LOCK:
        _STATE.update(fields)


def downloading() -> bool:
    with _LOCK:
        t = _STATE["thread"]
    return t is not None and t.is_alive()


def start(on_ready: Callable[[], Any] | None = None) -> bool:
    """Starts the one-time download as a task in the Jobs centre. False when one is running already."""
    want = pins()
    with _LOCK:
        if _STATE["thread"] is not None and _STATE["thread"].is_alive():
            return False
        ev = threading.Event()
        job = job_manager.register(
            "face_model",
            "Downloading the face model for People in photos",
            cancel=ev.set,
            title_id="jobs.t.face_model",
        )
        t = threading.Thread(target=_run, args=(want, job.id, ev, on_ready), name="face-model-fetch", daemon=True)
        _STATE.update(thread=t, cancel=ev, done=0, total=sum(p.size for p in want), file="", error=None, broken=False)
    t.start()
    return True


def cancel() -> bool:
    with _LOCK:
        ev, t = _STATE["cancel"], _STATE["thread"]
    if ev is None or t is None or not t.is_alive():
        return False
    ev.set()
    return True


def _space_needed(want: tuple[Pin, ...]) -> int:
    """The downloads plus the unpacked wheels (about three times their size), less what is here."""
    have = sum(p.size for p in want if os.path.isfile(_path(p)))
    return sum(p.size for p in want) - have + 3 * sum(p.size for p in want if p.wheel)


def _check_space(want: tuple[Pin, ...]) -> None:
    os.makedirs(folder(), mode=0o750, exist_ok=True)
    need = _space_needed(want)
    if shutil.disk_usage(folder()).free < need:
        mb = need // (1024 * 1024) + 1
        raise FetchError("face_model_space", f"Kiboto's data folder needs about {mb} MB free.", mb=mb)


def _run(want: tuple[Pin, ...], job_id: str, cancel_ev: threading.Event, on_ready: Callable[[], Any] | None) -> None:
    def progress(n: int) -> None:
        with _LOCK:
            _STATE["done"] += n
            done, total = _STATE["done"], _STATE["total"]
        job_manager.update(job_id, percent=round(100.0 * done / max(total, 1), 1))

    try:
        _check_space(want)
        for pin in want:
            _set(file=pin.name)
            job_manager.update(job_id, detail=pin.title)
            fetch_one(pin, progress, cancel_ev.is_set)
        if cancel_ev.is_set():
            raise _Cancelled
        unpack(want, cancel_ev.is_set)
    except _Cancelled:
        _discard_parts(want)
        job_manager.finish(job_id, status="cancelled")
        return
    except (FetchError, OSError, zipfile.BadZipFile) as e:
        _failed(want, job_id, e)
        return
    finally:
        _set(file="")
    job_manager.finish(job_id)
    logger.info("[Photos] the face model was downloaded and checked")
    if on_ready is not None:
        on_ready()


def _discard_parts(want: tuple[Pin, ...]) -> None:
    for pin in want:
        _remove(_path(pin) + ".part")


def _failed(want: tuple[Pin, ...], job_id: str, e: Exception) -> None:
    _discard_parts(want)
    if isinstance(e, FetchError):
        err = {"code": e.code, "message": str(e), "params": e.params}
    else:
        err = {"code": "face_model_disk", "message": f"Kiboto could not write the face model: {e}", "params": {}}
    if err["code"] == "face_model_package":
        for pin in want:
            if pin.wheel:
                _remove(_path(pin))
    _set(error=err)
    job_manager.finish(job_id, status="error", error=err["message"])
    logger.warning("[Photos] the face model download failed: %s", err["message"])


def state() -> dict[str, Any]:
    """What the Photos app shows an administrator: absent, downloading, ready, failed or unsupported,
    with the sizes, sources and licences the one-time download explains."""
    try:
        want = pins()
    except FetchError as e:
        return {"state": "unsupported", "error": {"code": e.code, "message": str(e), "params": e.params}}
    with _LOCK:
        done, total, file, error = _STATE["done"], _STATE["total"], _STATE["file"], _STATE["error"]
    out: dict[str, Any] = {
        "download_bytes": sum(p.size for p in want),
        "disk_bytes": sum(p.size for p in want) + 3 * sum(p.size for p in want if p.wheel),
        "sources": [
            {"title": p.title, "licence": p.licence, "host": urlsplit(p.url).hostname, "bytes": p.size} for p in want
        ],
        "error": error,
    }
    if downloading():
        out.update(state="downloading", done_bytes=done, total_bytes=total, file=file)
        out["percent"] = round(100.0 * done / max(total, 1), 1)
    elif _STATE["broken"]:  # the files are here but the model would not start: offer the download again
        out["state"] = "failed"
    else:
        out["state"] = "ready" if ready() else ("failed" if error else "absent")
    return out


# ---------- loading and forgetting ----------

_LOAD_LOCK = threading.Lock()


def load() -> Any:
    """Checks every file and, when all match, starts the YuNet+SFace reader process and registers
    the model. Runs in the worker that reads faces; answers the model or None (and notes why)."""
    try:
        want = pins()
    except FetchError:
        return None
    if not ready() or _STATE["broken"]:
        return None
    with _LOAD_LOCK:
        try:
            return _load_checked(want)
        except FetchError as e:
            _set(error={"code": e.code, "message": str(e), "params": e.params}, broken=e.code == "face_model_load")
            logger.warning("[Photos] the face model was not loaded: %s", e)
            return None


def _load_checked(want: tuple[Pin, ...]) -> Any:
    for pin in want:
        if not _matches(_path(pin), pin):
            _remove(_path(pin))
            raise FetchError(
                "face_model_mismatch",
                f"{pin.name} changed since it was downloaded (its fingerprint differs), so it was deleted.",
                name=pin.name,
            )
    if site_problems(want):
        logger.warning("[Photos] the face model's unpacked files differ from the downloads; unpacking again")
        try:
            unpack(want)
        except (OSError, zipfile.BadZipFile) as e:
            raise FetchError("face_model_disk", f"Kiboto could not write the face model: {e}") from e
        if site_problems(want):
            raise FetchError("face_model_package", "The face model's unpacked files could not be checked.")
    from backend.services import face_yunet

    try:  # in a process of its own: site/ never joins this process's path
        model = face_yunet.YuNetSFace(_path(MODELS[0]), _path(MODELS[1]), os.path.join(folder(), SITE))
    except (ImportError, OSError, RuntimeError, AttributeError) as e:
        raise FetchError("face_model_load", f"The face model could not start on this NAS: {e}", reason=str(e)) from e
    face_model.register(model)
    _set(error=None)
    return model


def delete_files() -> bool:
    """Deletes the downloaded files (a running download is stopped first) and takes the model away.
    Raises FetchError (face_model_busy) when the download has not stopped in time, so nothing is
    deleted while it may still write."""
    cancel()
    with _LOCK:
        t = _STATE["thread"]
    if t is not None and t.is_alive():
        t.join(TIMEOUT + 5)
        if t.is_alive():
            raise FetchError("face_model_busy", "The face model download is still stopping. Try again in a moment.")
    unload()
    existed = os.path.isdir(folder())
    shutil.rmtree(folder(), ignore_errors=True)
    _set(error=None, done=0, total=0, broken=False)
    return existed


def unload() -> None:
    """Takes the downloaded model away and ends its reader process (the next read loads and checks
    it again)."""
    current = face_model.current()
    if current is not None and getattr(current, "name", "") == _model_name():
        face_model.register(None)
        close = getattr(current, "close", None)
        if callable(close):
            close()


def _model_name() -> str:
    from backend.services import face_yunet

    return face_yunet.NAME


def model_name() -> str | None:
    """The name the downloaded model reads faces under, once its files are here."""
    return _model_name() if ready() and not _STATE["broken"] else None
