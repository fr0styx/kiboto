"""Newer Apple TVs over AirPlay 2, through pyatv: paired once with the PIN the TV shows, then sent
the film the way the legacy path sends it (cast_airplay.py), at the same short-lived address.

pyatv (MIT) and the aiohttp and zeroconf it needs are imported here only, inside functions, when an
administrator pairs an Apple TV or a film goes to one that was paired. The web app never imports
them when it starts, and casting works as before without them: available() says whether they are
there, and pairing is offered only then.

Pairing is AirPlay's own (HAP pair-setup): Kiboto asks the TV, the TV shows four digits, and the
administrator types them in Kiboto within PAIR_WAIT_S. The credentials pyatv returns are kept sealed
with the data key (secret_box) in cast_paired.json, under the TV's AirPlay device id; "Forget this
device" removes them, and so does nothing else.

pyatv never browses the network here. It asks one address only: the one Kiboto's own finder heard
the TV answer from, which must be a home-network IPv4 address (cast_find.home_address), by unicast
DNS-SD and for AirPlay only. An answer from any other address, or from another device than the one
that was paired, is refused.

pyatv runs on an event loop of its own, in one thread; the web app's threads wait on it (run()).
A film plays while pyatv's play_url holds its connection open, so each cast keeps that task. Play,
pause and seek go over the remote control channel AirPlay 2 opens beside it, where the TV offers one;
Stop closes the connection, which stops the film on the TV.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import importlib
import importlib.util
import ipaddress
import os
import re
import secrets
import threading
import time
from collections.abc import Coroutine
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from backend import config, product, secret_box
from backend.config import logger
from backend.errors import SaidError
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import cast_find

PAIRED_FILE = "cast_paired.json"
PAIR_WAIT_S = 120.0  # a started pairing waits this long for the PIN
MAX_PAIRINGS = 4
SCAN_S = 3  # pyatv's unicast question to the one address
CALL_S = 20.0
PLAY_CHECK_S = 2.0  # a refusal comes within this; a film that plays keeps the task running
END_WAIT_S = 5.0
SHOWN_AS = product.NAME  # the name in the TV's list of paired devices
DEVICE_ID = re.compile(r"[0-9A-F]{2}(:[0-9A-F]{2}){5}")
STATES = {"Playing": "playing", "Paused": "paused", "Loading": "buffering", "Seeking": "buffering"}


class AppleTVError(RuntimeError):
    """The Apple TV refused or did not answer; `pairing` when it no longer takes Kiboto's pairing,
    `only_stop` when it offers no remote control beside the film."""

    def __init__(self, message: str, pairing: bool = False, only_stop: bool = False):
        super().__init__(message)
        self.pairing = pairing
        self.only_stop = only_stop


@functools.cache
def _installed() -> bool:
    return importlib.util.find_spec("pyatv") is not None


def available() -> bool:
    """pyatv is installed (it is in the image; a hand-made install may lack it)."""
    return _installed()


def _lib() -> SimpleNamespace:
    """pyatv's few entry points, imported now (never at the web app's start)."""
    try:
        pyatv = importlib.import_module("pyatv")
        const = importlib.import_module("pyatv.const")
        exc = importlib.import_module("pyatv.exceptions")
    except ImportError as e:
        raise AppleTVError("Kiboto's AirPlay 2 library is not installed") from e
    errors = tuple(v for v in vars(exc).values() if isinstance(v, type) and issubclass(v, Exception))
    return SimpleNamespace(
        scan=pyatv.scan,
        pair=pyatv.pair,
        connect=pyatv.connect,
        airplay=const.Protocol.AirPlay,
        errors=(*errors, OSError),
        refused=(exc.AuthenticationError, exc.InvalidCredentialsError, exc.NoCredentialsError),
        not_supported=exc.NotSupportedError,
    )


# --- pyatv's own loop -----------------------------------------------------------------------------
_loop_lock = threading.Lock()
_loop: dict[str, Any] = {"loop": None, "thread": None}


def _event_loop() -> asyncio.AbstractEventLoop:
    with _loop_lock:
        loop, thread = _loop["loop"], _loop["thread"]
        if loop is None or thread is None or not thread.is_alive():
            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=loop.run_forever, name="kiboto-appletv", daemon=True)
            thread.start()
            _loop.update(loop=loop, thread=thread)
        return loop


def run(coro: Coroutine[Any, Any, Any], timeout: float = CALL_S) -> Any:
    """Runs one step on pyatv's loop and waits for it (from a web app thread)."""
    fut = asyncio.run_coroutine_threadsafe(coro, _event_loop())
    try:
        return fut.result(timeout)
    except concurrent.futures.TimeoutError as e:
        fut.cancel()
        raise AppleTVError("the Apple TV did not answer in time") from e


# --- the pairings kept ----------------------------------------------------------------------------
def _file() -> str:
    return os.path.join(config.DATA_DIR, PAIRED_FILE)


def _data() -> dict[str, Any]:
    raw = read_json(_file(), {})
    if not isinstance(raw, dict) or not isinstance(raw.get("devices"), dict):
        return {"devices": {}}
    return raw


def pair_id(txt: dict[str, Any]) -> str:
    """The TV's AirPlay device id (its TXT deviceid, AA:BB:CC:DD:EE:FF): what a pairing is kept by."""
    raw = str(txt.get("deviceid") or "").strip().upper()
    return raw if DEVICE_ID.fullmatch(raw) else ""


def paired() -> list[dict[str, Any]]:
    """The Apple TVs paired with Kiboto (never their credentials)."""
    out = []
    for key, dev in sorted(_data()["devices"].items()):
        if isinstance(dev, dict):
            name = str(dev.get("name") or key)
            out.append(
                {"id": key, "name": name, "model": str(dev.get("model") or ""), "paired_at": int(dev.get("at") or 0)}
            )
    return out


def is_paired(key: str) -> bool:
    dev = _data()["devices"].get(key) if key else None
    return isinstance(dev, dict) and bool(dev.get("secret"))


def credentials(key: str) -> str:
    dev = _data()["devices"].get(key) if key else None
    if not isinstance(dev, dict) or not dev.get("secret"):
        return ""
    try:
        return secret_box.unseal(str(dev["secret"]))
    except secret_box.SecretBoxError:
        logger.warning("[Cast] an Apple TV's pairing can't be unsealed; it has to be paired again")
        return ""


def _remember(key: str, dev: dict[str, Any], creds: str, by: str) -> None:
    with locked_json(_file()):
        data = _data()
        data["devices"][key] = {
            "name": str(dev.get("name") or key)[:100],
            "model": str(dev.get("model") or "")[:100],
            "secret": secret_box.seal(creds),  # gitleaks:allow (sealed pairing, not a literal)
            "at": int(time.time()),
            "by": by[:64],
        }
        atomic_write_json(_file(), data)


def forget(key: str) -> bool:
    """Removes a pairing ("Forget this device"); False when there was none."""
    with locked_json(_file()):
        data = _data()
        gone = data["devices"].pop(key, None) is not None
        if gone:
            atomic_write_json(_file(), data)
    return gone


# --- asking the one address -----------------------------------------------------------------------
def _home_v4(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).version == 4 and cast_find.home_address(ip)
    except ValueError:
        return False


async def _config(lib: SimpleNamespace, dev: dict[str, Any]) -> Any:
    """pyatv's description of the Apple TV at the address Kiboto heard, asked there only."""
    ip = str(dev.get("ip") or "")
    if not _home_v4(ip):
        raise AppleTVError("the Apple TV is not at a home-network address")
    try:
        found = await lib.scan(asyncio.get_running_loop(), timeout=SCAN_S, hosts=[ip], protocol=lib.airplay)
    except lib.errors as e:
        raise AppleTVError(f"the Apple TV did not answer: {e}") from e
    want = str(dev.get("pair_id") or "")
    for conf in found or []:
        address = str(getattr(conf, "address", ""))
        service = conf.get_service(lib.airplay) if address == ip and cast_find.home_address(address) else None
        if service is not None and (not want or pair_id(dict(service.properties or {})) == want):
            return conf
    raise AppleTVError("no Apple TV with that id answered at its address")


# --- pairing --------------------------------------------------------------------------------------
@dataclass
class _Pairing:
    handler: Any
    device: dict[str, Any]
    by: str
    expires: float


_pairings: dict[str, _Pairing] = {}
_pair_lock = threading.Lock()


async def _begin(dev: dict[str, Any]) -> Any:
    lib = _lib()
    conf = await _config(lib, dev)
    handler = None
    try:
        handler = await lib.pair(conf, lib.airplay, asyncio.get_running_loop(), name=SHOWN_AS)
        await handler.begin()
    except lib.errors as e:
        if handler is not None:
            await _close_handler(handler)
        raise AppleTVError(f"pairing did not start: {e}") from e
    return handler


async def _finish(handler: Any, pin: str) -> str:
    lib = _lib()
    try:
        handler.pin(int(pin))
        await handler.finish()
    except lib.errors as e:
        raise AppleTVError(f"the PIN was refused: {e}") from e
    creds = str(getattr(handler.service, "credentials", "") or "") if handler.has_paired else ""
    if not creds:
        raise AppleTVError("the Apple TV did not pair")
    return creds


async def _close_handler(handler: Any) -> None:
    lib = _lib()
    try:
        await handler.close()
    except lib.errors as e:
        logger.info("[Cast] a pairing did not close cleanly: %s", e)


def _unavailable() -> SaidError:
    return SaidError("Kiboto can't pair with this device.", "cast_pair_unavailable")


def begin_pairing(dev: dict[str, Any], by: str) -> dict[str, Any]:
    """Asks the Apple TV to show a PIN; {pairing, name, expires_in} for the PIN step."""
    if not available() or dev.get("kind") != "airplay" or not dev.get("pair_id"):
        raise _unavailable()
    _purge_pairings()
    with _pair_lock:
        if len(_pairings) >= MAX_PAIRINGS:
            raise SaidError("Too many pairings are open. Finish or cancel one first.", "cast_pair_busy")
    try:
        handler = run(_begin(dev))
    except AppleTVError as e:
        logger.info("[Cast] pairing with an Apple TV did not start: %s", e)
        raise SaidError(
            "The Apple TV did not start pairing. Check that it is on, then try again.", "cast_pair_failed"
        ) from e
    token = secrets.token_hex(8)
    with _pair_lock:
        full = len(_pairings) >= MAX_PAIRINGS  # counted again: another pairing may have started meanwhile
        if not full:
            _pairings[token] = _Pairing(handler, dev, by, time.time() + PAIR_WAIT_S)
    if full:
        run(_close_handler(handler))
        raise SaidError("Too many pairings are open. Finish or cancel one first.", "cast_pair_busy")
    return {"pairing": token, "name": dev.get("name") or "", "expires_in": int(PAIR_WAIT_S)}


def _take(token: str) -> _Pairing | None:
    with _pair_lock:
        return _pairings.pop(token, None)


def finish_pairing(token: str, pin: str, by: str) -> dict[str, Any]:
    """The PIN the TV shows: pairs, keeps the credentials sealed, and ends the pairing either way."""
    p = _take(token)
    if p is None or p.expires < time.time():
        if p is not None:
            run(_close_handler(p.handler))
        raise SaidError("This pairing has ended. Start again.", "cast_pair_gone")
    try:
        creds = run(_finish(p.handler, pin))
    except AppleTVError as e:
        logger.info("[Cast] pairing with an Apple TV failed: %s", e)
        raise SaidError("That PIN was not accepted. Start again and type the PIN the TV shows.", "cast_pair_pin") from e
    finally:
        run(_close_handler(p.handler))
    key = str(p.device["pair_id"])
    _remember(key, p.device, creds, by)
    logger.info("[Cast] %s paired an Apple TV", by)
    return {"paired": True, "id": key, "name": p.device.get("name") or key}


def cancel_pairing(token: str) -> bool:
    p = _take(token)
    if p is not None:
        run(_close_handler(p.handler))
    return p is not None


def cancel_pairings() -> None:
    """Every pairing still waiting for its PIN ends (casting was turned off)."""
    with _pair_lock:
        every = list(_pairings)
    for token in every:
        cancel_pairing(token)


def _purge_pairings() -> None:
    now = time.time()
    with _pair_lock:
        old = [t for t, p in _pairings.items() if p.expires < now]
    for token in old:
        cancel_pairing(token)


# --- a film on a paired Apple TV ------------------------------------------------------------------
class Session:
    """One film on one paired Apple TV: pyatv's connection, and the task that plays while it lasts.
    The same calls as cast_airplay.Session, except that play() takes seconds, not a fraction."""

    def __init__(self, device: dict[str, Any], creds: str):
        self.device = device
        self.creds = creds
        self.atv: Any = None
        self.task: asyncio.Future[Any] | None = None
        self.position = 0.0

    def play(self, url: str, at: float = 0.0) -> None:
        if not url.startswith("http://"):  # pyatv would serve a local path itself
            raise AppleTVError("only an address is sent")
        run(self._play(url, at), CALL_S + PLAY_CHECK_S + END_WAIT_S)

    async def _connect(self, lib: SimpleNamespace) -> Any:
        conf = await _config(lib, self.device)
        conf.set_credentials(lib.airplay, self.creds)
        try:
            return await lib.connect(conf, asyncio.get_running_loop())
        except lib.errors as e:
            raise AppleTVError(f"no connection: {e}", pairing=isinstance(e, lib.refused)) from e

    async def _play(self, url: str, at: float) -> None:
        lib = _lib()
        if self.atv is None:
            self.atv = await self._connect(lib)
        await self._end(lib)
        self.position = max(0.0, at)
        task = asyncio.ensure_future(self.atv.stream.play_url(url, position=int(self.position)))
        self.task = task
        done, _ = await asyncio.wait({task}, timeout=PLAY_CHECK_S)
        if done:
            err = None if task.cancelled() else task.exception()
            if err is None:
                raise AppleTVError("the Apple TV did not play the film")
            raise AppleTVError(f"the Apple TV refused the film: {err}", pairing=isinstance(err, lib.refused)) from err

    async def _end(self, lib: SimpleNamespace) -> None:
        """Stops the film playing now (its connection closes) and waits for its task to end."""
        task, self.task = self.task, None
        if task is None or task.done():
            return
        try:
            await self.atv.remote_control.stop()
        except lib.errors as e:
            logger.info("[Cast] the Apple TV did not take the stop: %s", e)
        _done, pending = await asyncio.wait({task}, timeout=END_WAIT_S)
        for left in pending:
            left.cancel()

    def command(self, action: str, value: float | None = None) -> None:
        run(self._command(action, value))

    async def _command(self, action: str, value: float | None) -> None:
        lib = _lib()
        if self.atv is None:
            raise AppleTVError("not connected")
        rc = self.atv.remote_control
        try:
            if action == "play":
                await rc.play()
            elif action == "pause":
                await rc.pause()
            elif action == "seek":
                await rc.set_position(int(max(0.0, float(value or 0))))
            elif action == "stop":
                await self._end(lib)
            else:
                raise AppleTVError(f"unknown action {action}")
        except lib.not_supported as e:
            raise AppleTVError("the Apple TV takes only Stop", only_stop=True) from e
        except lib.errors as e:
            raise AppleTVError(f"the Apple TV refused {action}: {e}") from e

    def status(self) -> dict[str, Any]:
        return run(self._status())

    async def _status(self) -> dict[str, Any]:
        lib = _lib()
        task = self.task
        if task is None or task.done():
            failed = task is not None and not task.cancelled() and task.exception() is not None
            return {"state": "lost" if failed else "ended", "position": self.position, "duration": None}
        try:
            now = await self.atv.metadata.playing()
        except lib.not_supported:
            return {"state": "playing", "position": self.position, "duration": None}
        except lib.errors as e:
            raise AppleTVError(f"no status: {e}") from e
        self.position = float(getattr(now, "position", 0) or 0.0)
        total = getattr(now, "total_time", None)
        state = STATES.get(getattr(getattr(now, "device_state", None), "name", ""), "buffering")
        return {"state": state, "position": self.position, "duration": float(total) if total else None}

    def close(self) -> None:
        if self.atv is None and self.task is None:
            return
        try:
            run(self._close(), END_WAIT_S * 2 + 1)
        except AppleTVError as e:
            logger.info("[Cast] the Apple TV's connection did not close cleanly: %s", e)

    async def _close(self) -> None:
        lib = _lib()
        if self.atv is None:
            self.task = None
            return
        await self._end(lib)
        atv, self.atv = self.atv, None
        pending = atv.close()
        if pending:
            await asyncio.wait(pending, timeout=END_WAIT_S)
