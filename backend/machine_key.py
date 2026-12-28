"""The data key of a machine set up for Kiboto, sealed to that machine.

In a container the key that encrypts the AI chats and the AI search index comes from the
container's settings (KIBOTO_DATA_KEY), and without one they stay plain. On a machine of its own
Kiboto makes the key itself at the first start, so they are always encrypted there, and keeps it
sealed by systemd-creds: to the machine's security chip (TPM 2.0) together with a secret on the
system disk, or to that secret alone where there is no chip. A copy of the data folder cannot open
it, and neither can the system disk in another machine. The key is not bound to the firmware's
measurements, so a firmware update does not lock it.

The way back is a recovery key, six groups of four letters and digits, that the person writes
down: the data key is also kept wrapped under it. After a new board, or with a copy of the
settings on a system that was set up again, the recovery key opens the wrapped copy and the key is
sealed to the machine as it is now. Everything here lives outside the data folder, so no backup
and no snapshot of the data folder carries it.

`run` is the command runner; tests hand in their own."""

import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import time
from collections.abc import Callable
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from backend import runtime
from backend.config import logger
from backend.fsutil import atomic_write_json, read_json

DIR = "/etc/kiboto/keys"
CRED = "data-key.cred"  # the key, sealed to this machine
WRAPPED = "data-key.recovery"  # the same key under the recovery key
SHOWN = "recovery-key"  # the recovery key itself, until the person has written it down
STATE = "state.json"
NAME = "kiboto-data-key"
# E1: while the key is being replaced, the one before stays sealed beside it, so whatever still
# carries it (the AI databases until Kiboto's next start) opens; dropped once everything moved
PREVIOUS = "data-key-previous.cred"
PREVIOUS_NAME = "kiboto-data-key-previous"
# OS9-STORAGE-7: a new key's files are written as <name>.next first, all synced to the disk; then
# COMMIT names them and they take their places. A stop before COMMIT drops the .next files (the
# old files are untouched); a stop after it finishes the renames at the next look (_settle)
NEXT = ".next"
COMMIT = "keys.commit"
_SETS = (CRED, WRAPPED, SHOWN)
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0, 1
GROUPS = 6
_AAD = b"kiboto:data-key:recovery:v1"
LOCKED = (
    "This machine could not open its data key: its security chip or its system disk is not the one "
    "the key was sealed to. Type the recovery key under Settings, Storage, Drive care."
)
# The chip's own lock-out (TPM2_RC_LOCKOUT, 0x921): a chip that lost its power a few times opens and
# seals nothing for a while. It says nothing about the key: nothing is sealed, made or asked for then.
CHIP_WAITS = (
    "This machine's security chip does not open its keys just now. After a few power cuts it locks itself for "
    "a while, from minutes to a few hours, and then opens them again by itself. Leave the machine on; the "
    "recovery key is not needed for this."
)
_LOCK_OUT = ("0x00000921", "dictionary attack", "No locks available")  # systemd-creds' and the chip library's words
NOT_THE_KEY = "That is not this machine's recovery key."
MISMATCH = (
    "This machine's data key and the copy kept under its recovery key are not the same key. "
    "Make a new recovery key under Settings, Storage, Drive care."
)
Run = Callable[..., tuple[int, str, str]]
ASK_AGAIN_AFTER = 60.0  # seconds before a chip that refused is asked again
_cache: dict[str, str] = {}
_refused_until = [0.0]
_refused_with = [LOCKED]  # what the last refusal said, for whoever asks before the chip is asked again


class MachineKeyError(RuntimeError):
    """The data key cannot be opened or sealed; the message is for the person."""


def run(cmd: list[str], feed: str | None = None, timeout: float = 60) -> tuple[int, str, str]:
    try:
        done = subprocess.run(  # noqa: S603
            cmd, input=feed, capture_output=True, text=True, timeout=timeout, check=False
        )
        return done.returncode, done.stdout or "", (done.stderr or "").strip()
    except subprocess.TimeoutExpired as e:
        logger.debug("[Key] command timed out: %s", e)
        return 127, "", "command timed out"
    except FileNotFoundError as e:
        logger.debug("[Key] command not found: %s", e)
        return 127, "", "command not found"
    except PermissionError as e:
        logger.debug("[Key] command permission denied: %s", e)
        return 127, "", "permission denied"
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug("[Key] command failed: %s", e)
        return 127, "", "command failed"


def _path(name: str) -> str:
    return os.path.join(DIR, name)


def active() -> bool:
    return runtime.managed_host()


def _door(op: str, here: Callable[..., Any], **args: Any) -> Any:
    """`op` in the host door where it runs (ADR 0006): the key's folder and the security chip are
    root's. A refusal there is a MachineKeyError with the same words."""
    from backend import door

    try:
        return door.via(op, here, **args)
    except MachineKeyError:
        raise
    except RuntimeError as e:
        raise MachineKeyError(str(e)) from None


def _forget() -> None:
    """This process's copy of the key, after the door sealed it again (_seal does it there)."""
    _cache.clear()
    _refused_until[0] = 0.0


def wanted() -> bool:
    """This machine has a data key of its own, sealed or waiting for the recovery key."""
    return active() and bool(_door("keys.wanted", _wanted_here))


def _wanted_here() -> bool:
    return os.path.exists(_path(CRED)) or os.path.exists(_path(WRAPPED))


def has_chip(do: Run | None = None) -> bool:
    """A TPM 2.0 that systemd can use (chip, driver and libraries)."""
    do = do or run
    return do(["systemd-analyze", "has-tpm2"])[0] == 0


# --- the recovery key --------------------------------------------------------------------------
def new_recovery_key() -> str:
    """120 bits a person can copy by hand: no letters or digits that look alike."""
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(GROUPS))


def tidy(typed: str) -> str:
    """What was typed, as the key is written; '' when it cannot be a recovery key."""
    letters = "".join(ch for ch in (typed or "").upper() if ch.isalnum())
    if len(letters) != 4 * GROUPS or any(ch not in ALPHABET for ch in letters):
        return ""
    return "-".join(letters[i : i + 4] for i in range(0, len(letters), 4))


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _stretched(recovery_key: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(recovery_key.encode("ascii"))


def wrap(data_key: str, recovery_key: str) -> dict[str, Any]:
    salt, nonce = os.urandom(16), os.urandom(12)
    sealed = AESGCM(_stretched(recovery_key, salt)).encrypt(nonce, data_key.encode("ascii"), _AAD)
    return {"v": 1, "salt": _b64(salt), "nonce": _b64(nonce), "key": _b64(sealed)}


def key_id(data_key: str) -> str:
    """Names a data key without giving it away: the box under the recovery key carries it, so a box
    and a sealed key that are not the same key are told apart."""
    return hmac.new(data_key.encode("ascii"), b"kiboto:data-key:id", hashlib.sha256).hexdigest()[:24]


def _wrap_data(data_key: str, recovery_key: str) -> dict[str, Any]:
    return {**wrap(data_key, recovery_key), "id": key_id(data_key)}


def check_pair(data_key: str, wrapped: str) -> None:
    """Raises MachineKeyError(MISMATCH) when the box under the recovery key names another data key
    than the one sealed here (a box from before key ids names none and passes)."""
    try:
        box = json.loads(wrapped or "{}")
    except ValueError:
        box = {}
    named = box.get("id") if isinstance(box, dict) else None
    if named and not hmac.compare_digest(str(named), key_id(data_key)):
        raise MachineKeyError(MISMATCH)


def unwrap(box: dict[str, Any], recovery_key: str) -> str:
    try:
        salt, nonce, sealed = (base64.b64decode(box[name]) for name in ("salt", "nonce", "key"))
        return AESGCM(_stretched(recovery_key, salt)).decrypt(nonce, sealed, _AAD).decode("ascii")
    except (InvalidTag, KeyError, TypeError, ValueError):
        raise MachineKeyError(NOT_THE_KEY) from None


# --- files only root reads ---------------------------------------------------------------------
def _fsync(path: str) -> None:
    """A file's bytes, or a folder's names, on the disk."""
    fd = os.open(path, os.O_RDONLY | (getattr(os, "O_DIRECTORY", 0) if os.path.isdir(path) else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_secret(path: str, text: str) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    tmp = path + ".part"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync(os.path.dirname(path))


def _drop_next() -> None:
    for name in _SETS:
        with contextlib.suppress(OSError):
            os.remove(_path(name) + NEXT)


def _settle() -> None:
    """Finishes the renames a stop cut short after COMMIT, or drops .next files written before it."""
    try:
        with open(_path(COMMIT), encoding="utf-8") as f:
            names = [n for n in f.read().split() if n in _SETS]
    except FileNotFoundError:
        _drop_next()
        return
    for name in names:
        if os.path.exists(_path(name) + NEXT):
            os.replace(_path(name) + NEXT, _path(name))
    _fsync(DIR)
    os.remove(_path(COMMIT))
    _fsync(DIR)


def _commit(names: list[str]) -> None:
    """Every .next file is on the disk: COMMIT says so, then they take their places."""
    _fsync(DIR)
    _write_secret(_path(COMMIT), "\n".join(names) + "\n")
    _settle()


def _state() -> dict[str, Any]:
    data = read_json(_path(STATE), {}) if os.path.exists(_path(STATE)) else {}
    return data if isinstance(data, dict) else {}


def _note(**changes: Any) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    atomic_write_json(_path(STATE), {**_state(), **changes})


# --- sealing -----------------------------------------------------------------------------------
def chip_waits(said: str) -> bool:
    """systemd-creds failed because the security chip is in its own lock-out, not because of the key."""
    return any(sign in said for sign in _LOCK_OUT)


def _seal(data_key: str, do: Run, file: str = CRED, name: str = NAME) -> str:
    """Seals the key to this machine; says to what: 'chip' or 'disk'."""
    chip = has_chip(do)
    how = ["--with-key=host+tpm2", "--tpm2-pcrs="] if chip else ["--with-key=host"]
    part = _path(file) + ".part"
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    code, _, said = do(["systemd-creds", "encrypt", f"--name={name}", *how, "-", part], feed=data_key)
    if code != 0 or not os.path.exists(part):
        if code != 0 and chip_waits(said):
            raise MachineKeyError(CHIP_WAITS)
        raise MachineKeyError(f"The data key could not be sealed to this machine: {said or 'systemd-creds failed'}")
    os.chmod(part, 0o600)
    _fsync(part)
    os.replace(part, _path(file))
    _fsync(DIR)
    if file != CRED:
        return "chip" if chip else "disk"
    _cache.clear()
    _refused_until[0] = 0.0
    _note(sealed_to="chip" if chip else "disk")
    return "chip" if chip else "disk"


def key_text(do: Run | None = None) -> str:
    """The data key, opened by this machine (by the host door where it runs). Raises
    MachineKeyError with LOCKED when it cannot, with CHIP_WAITS while the chip is in its own lock-out."""
    if "key" in _cache:
        return _cache["key"]
    if time.monotonic() < _refused_until[0]:
        raise MachineKeyError(_refused_with[0])  # asked a moment ago: the chip is not asked for every page
    try:
        key = str(_door("keys.text", _opened)) if do is None else _opened(do)
    except MachineKeyError as e:
        _refused_until[0], _refused_with[0] = time.monotonic() + ASK_AGAIN_AFTER, str(e)
        raise
    _cache["key"] = key
    return key


def _opened(do: Run | None = None) -> str:
    do = do or run
    code, out, said = do(["systemd-creds", "decrypt", f"--name={NAME}", _path(CRED), "-"])
    key = out.strip()
    if code != 0 or len(key) < 32:
        logger.error("[Key] The data key could not be opened: %s", (said or "no key came back").splitlines()[-1][:200])
        raise MachineKeyError(CHIP_WAITS if code != 0 and chip_waits(said) else LOCKED)
    return key


def ensure(do: Run | None = None) -> str:
    """At start. 'off' where Kiboto is a guest; 'sealed' when the key is there; 'made' at the first
    start (key made, sealed, recovery key waiting to be written down); 'locked' when only the
    wrapped copy is there and the recovery key has to be typed."""
    if not active():
        return "off"
    if do is None:
        return str(_door("keys.ensure", _ensure_here))
    return _ensure_here(do)


def _ensure_here(do: Run | None = None) -> str:
    do = do or run
    if os.path.isdir(DIR):
        _settle()
    if os.path.exists(_path(CRED)):
        return "sealed"
    if os.path.exists(_path(WRAPPED)):
        waiting = recovery_key_to_write_down()
        if not waiting:
            return "locked"
        unlock(waiting, do)  # a first start that was cut short between the two files
        return "sealed"
    data_key, recovery = secrets.token_hex(32), new_recovery_key()
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    atomic_write_json(_path(WRAPPED), _wrap_data(data_key, recovery))
    os.chmod(_path(WRAPPED), 0o600)
    _write_secret(_path(SHOWN), recovery)
    where = _seal(data_key, do)
    _note(made_at=time.time(), written_down_at=None)
    logger.info("[Key] This machine has its data key, sealed to its %s", "security chip" if where == "chip" else "disk")
    return "made"


# --- for the page ------------------------------------------------------------------------------
def recovery_key_to_write_down() -> str:
    return str(_door("keys.to_write_down", _to_write_down_here))


def _to_write_down_here() -> str:
    try:
        with open(_path(SHOWN), encoding="utf-8") as f:
            return tidy(f.read())
    except OSError:
        return ""


def wrapped_text() -> str:
    """The data key wrapped under the recovery key (what the settings copy on the pools carries):
    through the door where it runs, the key's folder being root's."""
    return str(_door("keys.wrapped", _wrapped_here))


def _wrapped_here() -> str:
    with open(_path(WRAPPED), encoding="utf-8") as f:
        return f.read()


def written_down() -> bool:
    """The person has the recovery key: Kiboto forgets it."""
    return bool(_door("keys.written_down", _written_down_here))


def _written_down_here() -> bool:
    if not os.path.exists(_path(SHOWN)):
        return False
    os.remove(_path(SHOWN))
    _note(written_down_at=time.time())
    return True


def unlock(typed: str, do: Run | None = None) -> str:
    """Opens the wrapped copy with the recovery key and seals the key to the machine as it is now."""
    if do is None:
        where = str(_door("keys.unlock", lambda typed: _unlock_here(typed), typed=str(typed or "")))
        _forget()
        return where
    return _unlock_here(typed, do)


def _unlock_here(typed: str, do: Run | None = None) -> str:
    do = do or run
    recovery = tidy(typed)
    box = read_json(_path(WRAPPED), None) if os.path.exists(_path(WRAPPED)) else None
    if not recovery or not isinstance(box, dict):
        raise MachineKeyError(NOT_THE_KEY)
    where = _seal(unwrap(box, recovery), do)
    logger.info("[Key] The data key was opened with the recovery key and sealed to this machine again")
    return where


def adopt(data_key: str, box: dict[str, Any], do: Run | None = None, user_id: str = "", password: str = "") -> str:
    """Takes the data key of the install whose settings are being brought back: sealed to this
    machine, and that install's recovery key stays the recovery key (the person just typed it).
    The host door takes it only with an administrator's password (`user_id`, `password`)."""
    if do is None:
        where = str(
            _door(
                "keys.adopt",
                lambda data_key, box, user_id, password: _adopt_here(data_key, box),
                data_key=data_key,
                box=box,
                user_id=user_id,
                password=password,
            )
        )
        _forget()
        return where
    return _adopt_here(data_key, box, do)


def _adopt_here(data_key: str, box: dict[str, Any], do: Run | None = None) -> str:
    do = do or run
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    atomic_write_json(_path(WRAPPED), box)
    os.chmod(_path(WRAPPED), 0o600)
    if os.path.exists(_path(SHOWN)):
        os.remove(_path(SHOWN))  # the key this machine made for itself opens nothing any more
    where = _seal(data_key, do)
    _note(written_down_at=time.time())
    return where


def renew_recovery_key(do: Run | None = None, user_id: str = "", password: str = "") -> bool:
    """A new recovery key; the one before stops working. For a key that was lost or seen by someone.
    The host door makes it only with an administrator's password (`user_id`, `password`)."""
    if do is None:
        here = lambda user_id, password: _renew_here()  # noqa: E731
        return bool(_door("keys.renew", here, user_id=user_id, password=password))
    return _renew_here(do)


RECOVERY_SHOWN_DAYS = 14  # the machine's screen says the recovery key changed for this long


def note_recovery_changed() -> None:
    """Root: the recovery key changed now (renewed, replaced or taken from settings brought back)."""
    _note(recovery_changed_at=time.time())


def recovery_changed_at() -> float:
    """When the recovery key last changed, while the machine's screen still says so; 0 otherwise."""
    at = _state().get("recovery_changed_at") if active() else None
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return 0.0
    return float(at) if time.time() - at < RECOVERY_SHOWN_DAYS * 86400 else 0.0


def _renew_here(do: Run | None = None) -> bool:
    _settle()
    data_key = key_text(do)
    recovery = new_recovery_key()
    try:  # the new box and the key to write down land together, or neither does
        _write_secret(_path(WRAPPED) + NEXT, json.dumps(_wrap_data(data_key, recovery)))
        _write_secret(_path(SHOWN) + NEXT, recovery)
    except OSError:
        _drop_next()
        raise
    _commit([WRAPPED, SHOWN])
    _note(written_down_at=None)
    logger.info("[Key] A new recovery key was made; the one before no longer opens the data key")
    return True


# --- replacing the key everywhere (E1) ----------------------------------------------------------
def replace_data_key(do: Run | None = None, user_id: str = "", password: str = "") -> dict[str, Any]:
    """A new data key and a new recovery key, for a key that may have been copied (a quick new
    recovery key leaves the data key as it is). The pools' key boxes take the new key at once; the
    AI databases and the pools' settings copies move at Kiboto's next start (finish_replacing),
    and until then the key before stays sealed beside the new one. Root's work: the host door,
    only with an administrator's password."""
    if do is None:
        here = lambda user_id, password: _replace_here()  # noqa: E731
        return dict(_door("keys.replace", here, user_id=user_id, password=password))
    return _replace_here(do)


def _replace_here(do: Run | None = None, boxes: Callable[[str, Run], dict[str, str]] | None = None) -> dict[str, Any]:
    """`boxes(old_key, do)` moves the pools' key boxes (the host door passes pool_keybox.to_new_key:
    the pools are a layer above this module)."""
    do = do or run
    _settle()
    old = _opened(do)  # never the cache: the key on the disk now
    if os.path.exists(_path(PREVIOUS)):
        raise MachineKeyError("The key is being replaced already: restart Kiboto to finish that first.")
    _seal(old, do, PREVIOUS, PREVIOUS_NAME)  # first: whatever carries the old key keeps opening
    new, recovery = secrets.token_hex(32), new_recovery_key()
    try:  # the sealed key, its box and the key to write down: all three change, or none (OS9-STORAGE-7)
        _write_secret(_path(WRAPPED) + NEXT, json.dumps(_wrap_data(new, recovery)))
        _write_secret(_path(SHOWN) + NEXT, recovery)
        where = _seal(new, do, CRED + NEXT)
    except (OSError, MachineKeyError):
        _drop_next()
        with contextlib.suppress(OSError):
            os.remove(_path(PREVIOUS))
        raise
    _commit([CRED, WRAPPED, SHOWN])
    _forget()
    _note(sealed_to=where, replaced_at=time.time(), written_down_at=None)
    logger.warning("[Key] The data key was replaced; the AI data and the settings copies move at the next start")
    return {"ok": True, "pools": boxes(old, do) if boxes else {}}


def previous_text(do: Run | None = None) -> str:
    """The key before, while a replacement is finishing; '' when there is none."""
    if do is None:
        return str(_door("keys.previous", _previous_here) or "")
    return _previous_here(do)


def _previous_here(do: Run | None = None) -> str:
    if not os.path.exists(_path(PREVIOUS)):
        return ""
    do = do or run
    code, out, said = do(["systemd-creds", "decrypt", f"--name={PREVIOUS_NAME}", _path(PREVIOUS), "-"])
    key = out.strip()
    if code != 0 or len(key) < 32:
        logger.error(
            "[Key] The key before could not be opened: %s", (said or "nothing came back").splitlines()[-1][:200]
        )
        return ""
    return key


def drop_previous(do: Run | None = None) -> bool:
    """Everything carries the new key: the one before goes."""
    if do is None:
        return bool(_door("keys.drop_previous", _drop_previous_here))
    return _drop_previous_here(do)


def _drop_previous_here(do: Run | None = None) -> bool:
    try:
        os.remove(_path(PREVIOUS))
    except FileNotFoundError:
        return False
    _note(replaced_finished_at=time.time())
    logger.info("[Key] The key before was removed: everything carries the new data key")
    return True


def status(do: Run | None = None) -> dict[str, Any]:
    """What the page shows: never a key."""
    if not active():
        return {"managed": False}
    if do is None:
        return dict(_door("keys.status", _status_here))
    return _status_here(do)


def _status_here(do: Run | None = None) -> dict[str, Any]:
    there = os.path.exists(_path(CRED))
    locked = not there and os.path.exists(_path(WRAPPED))
    mismatch = waiting = False
    if there:
        try:
            check_pair(key_text(do), _wrapped_here() if os.path.exists(_path(WRAPPED)) else "")
        except MachineKeyError as e:
            mismatch, waiting = str(e) == MISMATCH, str(e) == CHIP_WAITS
            locked = not mismatch and not waiting
    saved = _state()
    return {
        "managed": True,
        "on": there or locked,
        "locked": locked,
        "waiting": waiting,  # the chip is in its own lock-out: it opens the key again by itself
        "sealed_to": saved.get("sealed_to") or "",
        "to_write_down": bool(recovery_key_to_write_down()),
        "written_down_at": saved.get("written_down_at"),
        "replacing": os.path.exists(_path(PREVIOUS)),  # the AI data moves at the next start (E1)
        "replaced_at": saved.get("replaced_at"),
        "mismatch": mismatch,  # the recovery key would not open this data key (OS9-STORAGE-7)
    }
