"""A copy of Kiboto's own Headscale server's state (ADR 0029 H5): its settings (etc), its certificate
(tls), and its database with its noise and relay keys (lib), taken while the server is stopped (stop,
copy, start: a pause of a few seconds for sign-ins and the relay; devices' tunnels keep running) and
sealed with the install's key (secret_box) into DATA_DIR/headscale/copy.sealed.

- A settings backup carries that copy and state.json, never the live files (backup_engine): a plain
  backup holds none of the server's keys in the clear, and an encrypted one carries the install's key
  that opens the copy. A copy made within the hour, or one nothing changed since, is used again, so the
  nightly backups stop the server once at most.
- A settings restore brings it back and leaves a mark; the scheduler's next look puts it in place
  (after_restore): the server stopped, lib emptied, the files written for the server's group, the
  server started again if it ran. A copy from a newer Headscale than this Kiboto pins is not put in
  place: an older Headscale can't read the database a newer one changed.
- The pinned upgrade (headscale_upgrade) keeps one from just before it and puts it back when the new
  version does not start.

lib's files are the server's own (root in its container, keys 0600): they are read through Docker's
archive of the container's folder, which works while it is stopped. Kiboto writes them back itself
(the folder is its own), readable and writable by the server's group only."""

from __future__ import annotations

import base64
import binascii
import io
import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import threading
import time
from typing import Any

from backend import secret_box
from backend.config import logger
from backend.fsutil import read_small_file
from backend.services import headscale_api, headscale_state

CONTAINER = headscale_api.CONTAINER
LIB_IN = "/var/lib/headscale"  # lib's place in the server's container (headscale_config.LIB)
PARTS = ("etc", "tls", "lib")
FORMAT = 1
FRESH_SECS = 3600  # a copy this young is used again by the next settings backup
WAIT_SECS = 180.0  # how long a settings backup waits for an upgrade or a restore that is running
MAX_BYTES = 32 * 1024 * 1024  # a household's server is a few MB; more is not this server's state
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_KEY = re.compile(r"^(etc|tls|lib)/[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_MODES = {"etc": 0o640, "tls": 0o640, "lib": 0o660}

# Serialize copies, restores and server lifecycle changes, including the entire pinned upgrade.
LOCK = threading.Lock()


class CopyError(RuntimeError):
    """Why no copy was made, or a copy was not put in place, in words the page shows."""


def folder(part: str) -> str:
    return os.path.join(headscale_state.HOME, part)


def copy_path() -> str:
    return os.path.join(headscale_state.HOME, headscale_state.COPY_NAME)


def mark_path(home: str = "") -> str:
    return os.path.join(home or headscale_state.HOME, headscale_state.RESTORED_MARK)


# ------------------------------------------------------------------------------------- the container
def docker(method: str, path: str) -> tuple[int, Any]:
    from backend.docker_client import docker_request

    try:
        return docker_request(method, path)
    except RuntimeError:
        return 0, None


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def container_info(*, require_state: bool = False) -> dict[str, Any]:
    """{exists, running, version} of the server's container (version from the label Kiboto gave it)."""
    st, info = docker("GET", f"/containers/{CONTAINER}/json")
    running = _obj(_obj(info).get("State")).get("Running")
    if require_state and (st != 200 or not isinstance(running, bool)):
        raise CopyError("Kiboto could not verify whether the server is running.")
    if st != 200 or not isinstance(info, dict):
        return {"exists": False, "running": False, "version": ""}
    config = _obj(info.get("Config"))
    labels = _obj(config.get("Labels"))
    return {
        "exists": True,
        "running": bool(running),
        "version": str(labels.get("kiboto.headscale.version") or ""),
    }


def stop() -> bool:
    return docker("POST", f"/containers/{CONTAINER}/stop?t=10")[0] in (204, 304)


def start() -> bool:
    return docker("POST", f"/containers/{CONTAINER}/start")[0] in (204, 304)


# ---------------------------------------------------------------------------------------- gathering
def _own_files(part: str) -> dict[str, bytes]:
    """The regular files of one of the server's folders that Kiboto can read (not below it)."""
    top = folder(part)
    out: dict[str, bytes] = {}
    try:
        names = sorted(os.listdir(top))
    except FileNotFoundError:
        return out
    for name in names:
        path = os.path.join(top, name)
        try:
            regular = stat.S_ISREG(os.lstat(path).st_mode)
        except FileNotFoundError:
            continue  # gone since the folder was read
        if not _NAME.match(name) or not regular:
            continue  # tls's mount point inside etc, a writer's temporary file
        data = read_small_file(path, limit=MAX_BYTES)
        if data is None:
            raise CopyError(f"The server's {part}/{name} could not be read.")
        out[f"{part}/{name}"] = data
    return out


def _lib_from_docker() -> dict[str, bytes] | None:
    """lib as Docker reads it from the container (its owner's keys included); None without Docker."""
    from backend.docker_client import DockerError, raw_request

    try:
        st, raw = raw_request("GET", f"/containers/{CONTAINER}/archive?path={LIB_IN}", timeout=60.0)
    except DockerError:
        return None
    if st != 200:
        return None
    out: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            for m in tar.getmembers():
                parts = m.name.strip("/").split("/")
                if len(parts) != 2 or not m.isreg() or not _NAME.match(parts[1]):
                    continue  # the folder itself, and anything that is not one of its own files
                if m.size > MAX_BYTES:
                    raise CopyError(f"The server's {parts[1]} is larger than a copy takes.")
                f = tar.extractfile(m)
                out[f"lib/{parts[1]}"] = f.read() if f is not None else b""
    except tarfile.TarError:
        raise CopyError("Docker's copy of the server's folder could not be read.") from None
    return out


def gather(exists: bool) -> dict[str, bytes]:
    """etc, tls and lib as they are now. The caller has stopped the server (lib's database must not
    change while it is read). lib comes through Docker while the container is there."""
    files = {**_own_files("etc"), **_own_files("tls")}
    lib = _lib_from_docker() if exists else None
    files.update(lib if lib is not None else _own_files("lib"))
    if sum(len(v) for v in files.values()) > MAX_BYTES:
        raise CopyError("The server's state is larger than a copy takes.")
    return files


def seal(files: dict[str, bytes], version: str, now: float, path: str = "") -> None:
    """The files sealed with the install's key into copy.sealed (or `path`), owner only."""
    doc = {
        "format": FORMAT,
        "version": version,
        "made_at": now,
        "files": {k: base64.b64encode(v).decode("ascii") for k, v in sorted(files.items())},
    }
    _write(path or copy_path(), secret_box.seal(json.dumps(doc)).encode("ascii"), 0o600)


def opened(path: str = "") -> dict[str, Any]:
    """A sealed copy opened: {version, made_at, files}. CopyError when it is missing, not sealed,
    sealed by another install, or not a copy of this kind."""
    raw = read_small_file(path or copy_path(), limit=3 * MAX_BYTES)
    if raw is None:
        raise CopyError("There is no copy of the server.")
    text = raw.decode("ascii", errors="replace").strip()
    if not secret_box.is_sealed(text):
        raise CopyError("The server's copy is not sealed, so it is not used.")
    try:
        doc = json.loads(secret_box.unseal(text))
    except secret_box.SecretBoxError:
        raise CopyError(
            "The server's copy was sealed by another Kiboto: restore an encrypted settings backup, which "
            "carries the key that opens it."
        ) from None
    except ValueError:
        raise CopyError("The server's copy is damaged.") from None
    found = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(found, dict):
        raise CopyError("The server's copy is of a kind this Kiboto does not know.")
    files: dict[str, bytes] = {}
    for key, value in found.items():
        if not isinstance(key, str) or not _KEY.match(key) or not isinstance(value, str):
            raise CopyError("The server's copy is damaged.")
        try:
            files[key] = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error):
            raise CopyError("The server's copy is damaged.") from None
    return {"version": str(doc.get("version") or ""), "made_at": float(doc.get("made_at") or 0), "files": files}


# ------------------------------------------------------------------------------------ putting back
def _write(path: str, data: bytes, mode: int) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):  # not handed over: nothing half-written stays behind
            os.unlink(tmp)


def _folders() -> None:
    """The server's folders as headscale_server makes them (and the folder above, Kiboto's alone)."""
    os.makedirs(headscale_state.HOME, mode=0o700, exist_ok=True)
    for part, mode in headscale_state.FOLDERS.items():
        os.makedirs(folder(part), mode=mode, exist_ok=True)
        os.chmod(folder(part), mode)
    os.makedirs(os.path.join(folder("etc"), "tls"), mode=0o750, exist_ok=True)


def _empty_lib() -> None:
    """Everything in lib goes first: a database's write-ahead log left from after the copy would be
    read into the copy's database. The folder is Kiboto's, so the server's own files can go too."""
    lib = folder("lib")
    for name in os.listdir(lib):
        path = os.path.join(lib, name)
        if stat.S_ISDIR(os.lstat(path).st_mode):
            shutil.rmtree(path)
        else:
            os.remove(path)


def put_back(files: dict[str, bytes]) -> None:
    """The copy's files in place (the server is stopped): lib exactly as copied, etc's and tls's
    files over the ones there, each readable (lib: writable) by the server's group only."""
    _folders()
    _empty_lib()
    for key, data in sorted(files.items()):
        part, name = key.split("/", 1)
        if part not in PARTS or not _NAME.match(name):
            raise CopyError("The server's copy is damaged.")
        _write(os.path.join(folder(part), name), data, _MODES[part])


# ----------------------------------------------------------------------------- for a settings backup
def _newest_change() -> float:
    newest = 0.0
    for part in PARTS:
        try:
            names = os.listdir(folder(part))
        except FileNotFoundError:
            continue
        for name in names:
            try:
                newest = max(newest, os.lstat(os.path.join(folder(part), name)).st_mtime)
            except FileNotFoundError:
                continue
    return newest


def _fresh(now: float) -> bool:
    """The copy there may go into a backup as it is: it opens here, and it is under an hour old or
    nothing of the server changed since it was made."""
    try:
        made = os.path.getmtime(copy_path())
        opened()
    except (OSError, CopyError):
        return False
    return now - float(headscale_state.state()["copy_at"] or 0) < FRESH_SECS or _newest_change() <= made


def copy_now(now: float) -> None:
    """Stop, copy, start (the caller holds LOCK). The server is started again whatever happened."""
    c = container_info()
    if c["running"] and not stop():
        raise CopyError("The server could not be stopped for its copy.")
    try:
        files = gather(c["exists"])
    finally:
        if c["running"] and not start():
            logger.warning("[Headscale] the server did not start again after its copy")
            headscale_state.update(last_error="The server did not start again after its copy.")
    seal(files, c["version"], now)
    headscale_state.update(copy_at=now, copy_error="")


def keep_fresh(now: float | None = None) -> bool:
    """Before a settings backup: an up-to-date sealed copy of the server (made now when needed). False
    when there is none to carry; a copy that failed is said on the server's page and the backup goes
    on with the copy before it, if any. Nothing at all when the server never ran here."""
    now = time.time() if now is None else now
    if not os.path.isdir(folder("lib")) or not os.listdir(folder("lib")):
        return os.path.exists(copy_path())  # never ran here (or a restore's copy waits): keep what is there
    if os.path.exists(mark_path()) or _fresh(now):
        return True
    if not LOCK.acquire(timeout=WAIT_SECS):
        logger.warning("[Headscale] an update of the server is running: the backup takes the copy before it")
        return os.path.exists(copy_path())
    try:
        copy_now(now)
        return True
    except (CopyError, OSError, ValueError, secret_box.SecretBoxError) as e:
        why = str(e) if isinstance(e, CopyError) else "The server's copy could not be written."
        logger.warning("[Headscale] no copy for the settings backup: %s", e)
        headscale_state.update(copy_error=why)
        return os.path.exists(copy_path())
    finally:
        LOCK.release()


# --------------------------------------------------------------------------- after a settings restore
def mark_restored(data_dir: str) -> None:
    """A settings restore brought the server's copy back (backup_engine.apply_staged_restore)."""
    home = os.path.join(data_dir, os.path.basename(headscale_state.HOME))
    if os.path.isdir(home):
        _write(mark_path(home), b"", 0o600)


def restore_waiting() -> bool:
    return os.path.exists(mark_path())


def _version(text: str) -> tuple[int, int, int] | None:
    m = _VERSION.search(text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def newer(version: str, than: str) -> bool:
    """Whether `version` is a later Headscale than `than` (unknown: not newer)."""
    a, b = _version(version), _version(than)
    return bool(a and b and a > b)


def _done(now: float, why: str) -> str:
    with_mark = mark_path()
    if os.path.exists(with_mark):
        os.remove(with_mark)
    if why:
        logger.warning("[Headscale] the restored copy was not put in place: %s", why)
        headscale_state.update(restore_error=why)
    else:
        logger.info("[Headscale] the restored copy is in place")
        headscale_state.update(restore_error="", restored_at=now)
    return why


def after_restore(pinned: str, now: float | None = None) -> str:
    """The copy a settings restore brought back put in place (see the module's text). "" when it is,
    else why not (said on the server's page). A server that could not be stopped is tried again at the
    next look."""
    now = time.time() if now is None else now
    if not LOCK.acquire(blocking=False):
        return "busy"
    try:
        try:
            copy = opened()
        except CopyError as e:
            return _done(now, str(e))
        if newer(copy["version"], pinned):
            return _done(
                now,
                f"The server's copy comes from Headscale {copy['version']}, newer than the {pinned} this Kiboto "
                "runs: update Kiboto, then restore the settings backup again.",
            )
        c = container_info()
        if c["running"] and not stop():
            return "The server could not be stopped to put its copy in place."
        try:
            put_back(copy["files"])
        except (CopyError, OSError) as e:
            return _done(now, str(e) if isinstance(e, CopyError) else f"The server's copy could not be written: {e}")
        finally:
            if c["running"] and not start():
                headscale_state.update(last_error="The server did not start again after its copy was put back.")
        return _done(now, "")
    finally:
        LOCK.release()
