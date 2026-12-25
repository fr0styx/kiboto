"""Terminal sessions that keep running after their tab closes (persistent terminals).

With the Terminal setting "Keep sessions running after I close the tab" on (`keep_sessions` in
terminal_settings.json, off by default on both editions), a shell no longer lives as long as one WebSocket. The
broker here owns each running shell as a Session: its name, owner, limits, timers, audit lines and the last
RING_BYTES of what it printed. WebSockets come and go as the session's viewers (up to MAX_VIEWERS screens at once);
closing a tab, a phone locking or Wi-Fi dropping detaches a viewer and the shell runs on.

With keeping off nothing here runs: the Terminal's WebSockets stream exactly as before
(host_terminal.stream_host_terminal, docker_terminal.stream_container_terminal).

Holders hold the shell itself: "pty" (a host shell on a pseudo-terminal, as today, started by host_terminal),
"docker" (an app's exec stream, opened by docker_terminal) and, on Kiboto OS with tmux installed, "tmux" (a host
shell in the tmux server of the kiboto-term service, term_tmux). pty and docker end when Kiboto restarts; the session
list then says why. A tmux session outlives Kiboto: at its next start the broker opens it again (`Broker.ensure_loaded`
reconciles the list it kept with the server's sessions) and seeds its replay from tmux's history.

Bounds (security review in the design): only the owner opens a session, with a fresh permit (password) from every
new tab or device, or the same tab's resume token within RESUME_SECONDS of a disconnect (memory only, single use);
a session with no screen at its prompt ends after the chosen background limit, any session after LIFE_SECONDS;
all of them end when keeping or the host shell is turned off or the owner is no longer an enabled administrator,
and an owner's host sessions end on "sign out everywhere" unless a screen of a still signed-in browser shows them.
Output and input never leave memory: the metadata file holds names, owners, kinds and times only.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import math
import os
import secrets
import string
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from backend import rate_limit, settings
from backend.config import DATA_DIR, logger
from backend.fast_json import dumps as fast_dumps
from backend.fsutil import atomic_write_json
from backend.logging_config import one_line
from backend.services import host_terminal, term_tmux
from backend.state import Z_STATE

RING_BYTES = 1 << 20  # what a session printed last, replayed to a screen that opens it
_COALESCE_MAX_BYTES = 16 * 1024
VIEWER_QUEUE_BYTES = 1 << 20  # a screen that falls this far behind is dropped and opens again from the ring
MAX_VIEWERS = 4
MAX_HOST_PER_ADMIN = host_terminal.MAX_SESSIONS_PER_USER  # today's number of host shells
MAX_PER_ADMIN = host_terminal.MAX_TABS  # today's number of tabs
MAX_PER_BOX = 24
SWEEP_SECONDS = 15.0
LIFE_SECONDS = 7 * 86400
LIFE_WARN_SECONDS = 600
RESUME_SECONDS = 120.0
ENDED_KEEP_SECONDS = 86400
ENDED_PER_ADMIN = 20
NAME_MAX = 40
ATTACH_PER_USER = 20  # attaches a minute
ATTACH_PER_IP = 60
_REPLAY_CHUNK = 64 * 1024
_ID_CHARS = string.ascii_lowercase + string.digits

# why a session ended, as the list says it (the page words each one)
REASONS = (
    "exited",
    "ended_by_owner",
    "ended_by_admin",
    "background_limit",
    "life_limit",
    "keeping_off",
    "host_shell_off",
    "owner_removed",
    "signed_out_everywhere",
    "app_stopped",
    "kiboto_restarted",
    "machine_restarted",
    "ended_away",  # a tmux session found gone at Kiboto's start, the machine still running
)


class SessionError(ValueError):
    """A session could not be made or changed; `code` says why (the page words it)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Holder(Protocol):
    """What holds a running shell: started once, written to, resized, asked what runs in front, closed once."""

    name: str
    survives_restart: bool

    async def start(
        self, cols: int, rows: int, on_output: Callable[[bytes], None], on_exit: Callable[[str], None]
    ) -> None: ...

    async def write(self, data: bytes) -> bool: ...

    async def resize(self, cols: int, rows: int) -> None: ...

    def foreground(self) -> tuple[bool, str]: ...

    async def close(self) -> None: ...


def _proc_name(pid: int) -> str:
    try:
        with open(f"/proc/{int(pid)}/comm", encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()[:32]
    except (OSError, ValueError):
        return ""


def _stat_front(pid: int) -> tuple[bool, str]:
    """(at its prompt, the program in front) of a shell process from /proc: at its prompt when the terminal's
    foreground group is the shell's own; (True, "") when it can't be read (no /proc, another pid namespace)."""
    try:
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace") as fh:
            fields = fh.read().rsplit(")", 1)[1].split()
        pgrp, tpgid = int(fields[2]), int(fields[5])
    except (OSError, ValueError, IndexError):
        return True, ""
    if tpgid <= 0 or tpgid == pgrp:
        return True, ""
    return False, _proc_name(tpgid)


class PtyHolder:
    """A host shell on a pseudo-terminal in this process, as today's host shell; ends with Kiboto."""

    name = "pty"
    survives_restart = False

    def __init__(self, spawn: Callable[[], tuple[int, Any]] | None = None, *, cwd: str = "") -> None:
        self._spawn = spawn
        self._cwd = cwd
        self.fd = -1
        self.proc: Any = None
        self._stop = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None

    async def start(
        self, cols: int, rows: int, on_output: Callable[[bytes], None], on_exit: Callable[[str], None]
    ) -> None:
        spawn = self._spawn
        if spawn is None:
            if settings.test_mode():
                raise OSError("host shells are not started in test mode")
            cwd = self._cwd
            spawn = (lambda: host_terminal.spawn_shell_pty(cwd=cwd)) if cwd else host_terminal.spawn_shell_pty
        self.fd, self.proc = await asyncio.to_thread(spawn)
        host_terminal.resize_pty(self.fd, cols, rows)
        loop = self._loop = asyncio.get_running_loop()
        fd = self.fd

        def readable() -> None:
            try:
                chunk = os.read(fd, 65536)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return
                chunk = b""
            if chunk:
                on_output(chunk)
                return
            with contextlib.suppress(ValueError, OSError):
                loop.remove_reader(fd)
            if not self._stop.is_set():
                on_exit("exited")

        loop.add_reader(fd, readable)

    async def write(self, data: bytes) -> bool:
        if self.fd < 0 or self._loop is None or self._stop.is_set():
            return False
        return await host_terminal.write_pty(self._loop, self.fd, data, self._stop)

    async def resize(self, cols: int, rows: int) -> None:
        host_terminal.resize_pty(self.fd, cols, rows)

    def foreground(self) -> tuple[bool, str]:
        try:
            front = os.tcgetpgrp(self.fd)
        except OSError:
            return True, ""
        if self.proc is None or front == self.proc.pid:
            return True, ""
        return False, _proc_name(front)

    async def close(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        if self._loop is not None and self.fd >= 0:
            with contextlib.suppress(ValueError, OSError):
                self._loop.remove_reader(self.fd)
            with contextlib.suppress(ValueError, OSError):
                self._loop.remove_writer(self.fd)
        if self.proc is not None:
            await asyncio.to_thread(host_terminal.terminate_proc, self.proc)
        if self.fd >= 0:
            with contextlib.suppress(OSError):
                os.close(self.fd)
            self.fd = -1


class DockerHolder:
    """An app's shell: its Docker exec stream, held here instead of by one WebSocket. Ends when the app stops or
    Kiboto restarts."""

    name = "docker"
    survives_restart = False

    def __init__(self, container_id: str, shell: str, user: str = "") -> None:
        self.container_id, self.shell, self.user = container_id, shell, user
        self.exec_id = ""
        self.pid = 0
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task[None] | None = None
        self._closing = False

    async def start(
        self, cols: int, rows: int, on_output: Callable[[bytes], None], on_exit: Callable[[str], None]
    ) -> None:
        from backend.services import docker_terminal

        opened = await docker_terminal.open_exec_stream(self.container_id, self.shell, self.user)
        if opened is None:
            raise OSError("the app's shell could not be started")
        self._reader, self._writer, self.exec_id, leftover = opened
        if leftover:
            on_output(leftover)
        self._task = asyncio.create_task(self._pump(on_output, on_exit))
        await self.resize(cols, rows)
        self.pid = await asyncio.to_thread(docker_terminal.exec_pid, self.exec_id)

    async def _pump(self, on_output: Callable[[bytes], None], on_exit: Callable[[str], None]) -> None:
        reader = self._reader
        while reader is not None:
            try:
                data = await reader.read(65536)
            except OSError:
                data = b""
            if not data:
                break
            on_output(data)
        if not self._closing:
            on_exit("app_stopped")

    async def write(self, data: bytes) -> bool:
        if self._writer is None or self._closing:
            return False
        try:
            self._writer.write(data)
            await self._writer.drain()
        except OSError:
            return False
        return True

    async def resize(self, cols: int, rows: int) -> None:
        if self.exec_id:
            from backend.services import docker_terminal

            await docker_terminal.resize_exec(self.exec_id, cols, rows)

    def foreground(self) -> tuple[bool, str]:
        return _stat_front(self.pid) if self.pid else (True, "")

    async def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._writer is not None:
            # EOF and a hang-up end the exec's shell, as closing today's terminal does
            with contextlib.suppress(OSError, RuntimeError):
                self._writer.close()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, OSError):
                await self._task


class TmuxHolder(PtyHolder):
    """A host shell in the tmux server of the kiboto-term service (Kiboto OS, term_tmux): it outlives Kiboto. Kiboto
    holds one tmux client per session on a pseudo-terminal of its own and treats it as a pty holder (the bytes go
    both ways as they are, however many screens show the session). Where the service can't be had, the shell is
    held in memory as a pty holder's, as before.

    Kiboto's client ending is not the shell ending: the client lives in kiboto.service and goes when Kiboto stops
    (the server lives in its own service and keeps the shell). So when the client's terminal closes, tmux is asked
    whether the session's pane still runs: only a session that is gone has ended. While Kiboto stops nothing more
    is done (its next start opens the session again); otherwise the client is started again, at most
    REATTACH_MAX times in REATTACH_WINDOW_S (after that the shell runs on unseen until Kiboto's next start, or until
    its owner ends it from the list)."""

    name = "tmux"
    survives_restart = True
    REATTACH_MAX = 3
    REATTACH_WINDOW_S = 60.0

    def __init__(self, session_id: str = "", pane_pid: int = 0) -> None:
        super().__init__()
        self.session_id = session_id
        self.pane_pid = pane_pid  # the shell's process id; set for a session found at Kiboto's start
        self._size = (100, 30)
        self._on_output: Callable[[bytes], None] = lambda _chunk: None
        self._on_exit: Callable[[str], None] = lambda _why: None
        self._reattached: list[float] = []
        self._looking: asyncio.Task[None] | None = None

    def bind(self, session_id: str) -> None:
        self.session_id = session_id

    async def start(
        self, cols: int, rows: int, on_output: Callable[[bytes], None], on_exit: Callable[[str], None]
    ) -> None:
        if not self.pane_pid:
            env = host_terminal.clean_env()
            try:
                self.pane_pid = await asyncio.to_thread(
                    term_tmux.new_session, self.session_id, cols, rows, host_terminal.pick_shell(), env["HOME"]
                )
            except OSError as exc:
                logger.warning("[Terminal] A kept host shell is held in memory: %s", one_line(exc))
                self.name, self.survives_restart = "pty", False
                await super().start(cols, rows, on_output, on_exit)
                return
        self._on_output, self._on_exit = on_output, on_exit
        try:
            await self._attach(cols, rows)
        except OSError:
            await asyncio.to_thread(term_tmux.end_session, self.session_id)
            raise

    def _shown(self, chunk: bytes) -> None:
        chunk = term_tmux.without_queries(chunk)
        if chunk:
            self._on_output(chunk)

    async def _attach(self, cols: int, rows: int) -> None:
        """Kiboto's client of the session, on a new pseudo-terminal."""
        argv = term_tmux.attach_argv(self.session_id)
        self._spawn = lambda: host_terminal.spawn_program_pty(argv)
        self._size = (cols, rows)
        await PtyHolder.start(self, cols, rows, self._shown, self._client_gone)

    def _client_gone(self, why: str) -> None:
        """Kiboto's client's terminal closed (PtyHolder's end of output): ask tmux what that means."""
        if not self._stop.is_set():
            self._looking = asyncio.ensure_future(self._after_client(why))

    async def _after_client(self, why: str) -> None:
        if not await asyncio.to_thread(term_tmux.session_alive, self.session_id):
            self._on_exit(why)  # the shell ended (or its server went): the session has ended
            return
        if self._stop.is_set() or Z_STATE.shutting_down:
            logger.info("[Terminal] A kept host session runs on while Kiboto stops: %s", self.session_id)
            return
        now = time.monotonic()
        self._reattached = [t for t in self._reattached if now - t < self.REATTACH_WINDOW_S]
        if len(self._reattached) >= self.REATTACH_MAX:
            logger.warning(
                "[Terminal] Kiboto's view of a kept host session keeps ending; it runs on: %s", self.session_id
            )
            return
        self._reattached.append(now)
        await self._drop_client()
        try:
            await self._attach(*self._size)
        except OSError as exc:
            logger.warning("[Terminal] A kept host session could not be shown again: %s", one_line(exc))
            return
        if self._stop.is_set():  # ended while the client started again
            await self._drop_client()

    async def _drop_client(self) -> None:
        fd, proc = self.fd, self.proc
        self.fd, self.proc = -1, None
        if self._loop is not None and fd >= 0:
            with contextlib.suppress(ValueError, OSError):
                self._loop.remove_reader(fd)
        if proc is not None:
            await asyncio.to_thread(host_terminal.terminate_proc, proc)
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)

    async def resize(self, cols: int, rows: int) -> None:
        self._size = (cols, rows)
        await super().resize(cols, rows)

    def foreground(self) -> tuple[bool, str]:
        if self.name != "tmux":
            return super().foreground()
        return _stat_front(self.pane_pid)  # the client's terminal is not the shell's: ask the shell's own

    async def close(self) -> None:
        if self._stop.is_set():
            return
        in_tmux = self.name == "tmux"
        await super().close()  # Kiboto's client goes
        if in_tmux:
            await asyncio.to_thread(term_tmux.end_session, self.session_id)  # and the shell with its tmux session


def _read_meta() -> dict[str, Any]:
    """The metadata file's contents ({} when there is none or it can't be read)."""
    try:
        with open(meta_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def make_host_holder(cwd: str = "") -> Holder:
    """The holder of a new kept host shell: in the tmux service where it can be had (Kiboto OS with tmux; it outlives
    Kiboto restarts and updates), else in memory."""
    return TmuxHolder() if (not cwd and term_tmux.usable()) else PtyHolder(cwd=cwd)


def make_app_holder(container_id: str, shell: str, user: str = "") -> Holder:
    return DockerHolder(container_id, shell, user)


@dataclass(eq=False)
class Viewer:
    """One screen showing a session (a WebSocket). Its queue holds what the shell printed since it opened, plus the
    session's notes to it (text frames); `close_with` makes its sender close it after sending what is queued."""

    id: str
    ws: Any
    sign_in_token: str = ""  # the browser's sign-in (memory only): still signed in after "sign out everywhere"?
    queue: deque[bytes | str] = field(default_factory=deque)
    queued: int = 0
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    last_input: float = 0.0
    cols: int = 0
    rows: int = 0
    close_with: tuple[int, str] | None = None
    detach_reason: str = ""


@dataclass(eq=False)
class Session:
    id: str
    owner_id: str
    owner_name: str
    kind: str  # "host" | "container"
    name: str
    holder: Holder
    created_wall: float
    created_at: float  # the broker's clock (monotonic)
    container_id: str = ""
    container_name: str = ""
    last_input_at: float = 0.0
    detached_since: float | None = None
    prompt_since: float | None = None
    ring: bytearray = field(default_factory=bytearray)
    viewers: dict[str, Viewer] = field(default_factory=dict)
    cols: int = 100
    rows: int = 30
    size_owner: str = ""
    warned_life: bool = False
    started: bool = False
    ended: str = ""


def ring_add(ring: bytearray, chunk: bytes, limit: int = RING_BYTES) -> None:
    """Appends output to a ring and keeps its last `limit` bytes, cut after a line end where there is one, so a
    replay does not start inside an escape sequence."""
    ring += chunk
    if len(ring) <= limit:
        return
    cut = len(ring) - limit
    nl = ring.find(b"\n", cut)
    del ring[: nl + 1 if nl != -1 else cut]


def clean_name(raw: Any) -> str:
    """An administrator's name for a session: 1 to NAME_MAX printable characters."""
    name = str(raw or "").strip()
    if not name or len(name) > NAME_MAX:
        raise SessionError("bad_name", f"A session name is 1 to {NAME_MAX} characters.")
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") for ch in name):
        raise SessionError("bad_name", "A session name has no control characters.")
    return name


def meta_path() -> str:
    return os.path.join(DATA_DIR, "terminal_sessions.json")


def boot_id() -> str:
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as fh:
            return fh.read().strip()
    except OSError:
        return ""


async def _audit_default(event: str, actor_id: str, actor_name: str, ip: str, details: dict[str, Any]) -> None:
    from backend.users_db import log_security_event

    await asyncio.to_thread(
        log_security_event,
        event,
        "success",
        actor_id=actor_id,
        actor_username=actor_name,
        actor_ip=ip,
        details=details,
    )


def _owner_ok_default(owner_id: str) -> bool:
    """Whether the account is still an enabled administrator (as Terminal's own check: role admin or every right)."""
    from backend.users_db import get_user_by_id

    user = get_user_by_id(owner_id)
    if not user or (user.get("status") or "active") != "active":
        return False
    scopes = user.get("scopes") or []
    if "*" not in scopes and "system:config" not in scopes:
        return False
    return user.get("role_id") == "admin" or "*" in scopes


def _signed_in_default(token: str) -> bool:
    from backend.users_db import validate_user_session

    return bool(token) and bool(validate_user_session(token))


def _settings_default() -> dict[str, Any]:
    return {**host_terminal.load_settings(), **host_terminal.load_keep_settings()}


class Broker:
    """Every kept session of this Kiboto. Runs on the web process's event loop; `end_signed_out` is the only entry
    from another thread."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        audit: Callable[[str, str, str, str, dict[str, Any]], Awaitable[None]] = _audit_default,
        owner_ok: Callable[[str], bool] = _owner_ok_default,
        signed_in: Callable[[str], bool] = _signed_in_default,
        load_settings: Callable[[], dict[str, Any]] = _settings_default,
    ) -> None:
        self.clock, self.wall, self.audit = clock, wall, audit
        self.owner_ok, self.signed_in, self.load_settings = owner_ok, signed_in, load_settings
        self.sessions: dict[str, Session] = {}
        self.ended: list[dict[str, Any]] = []
        self.resume: dict[str, list[Any]] = {}  # token -> [user id, session id, usable until]
        self._loaded = False
        self._pending: list[dict[str, Any]] | None = None  # tmux sessions from before Kiboto's start, not yet opened
        self._same_boot = False
        self._reconciling: asyncio.Lock | None = None
        self._resume_task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sweep: asyncio.Task[None] | None = None
        self._file_lock = threading.Lock()

    # ---- the metadata file (names, owners, times; never output) ----

    def load(self) -> None:
        """Once per process: what the file says ran when Kiboto stopped has ended (its holders died with the process),
        unless a holder that outlives Kiboto takes it back; ended entries younger than a day stay listed."""
        if not self._loaded:
            self._apply_loaded(_read_meta())

    async def ensure_loaded(self) -> None:
        """load(), with the file read off the event loop (the first request after Kiboto started); then, once, the
        sessions the tmux service kept through Kiboto's restart open again (the reconcile)."""
        if not self._loaded:
            data = await asyncio.to_thread(_read_meta)
            if not self._loaded:
                self._apply_loaded(data)
        if self._pending is None:
            return
        lock = self._reconciling = self._reconciling or asyncio.Lock()
        async with lock:
            if self._pending is not None:
                rows, self._pending = self._pending, None
                await self._reconcile(rows)

    def _apply_loaded(self, data: dict[str, Any]) -> None:
        self._loaded = True
        same_boot = self._same_boot = bool(data.get("boot_id")) and data.get("boot_id") == boot_id()
        now = self.wall()
        ended = [e for e in data.get("ended") or [] if isinstance(e, dict)]
        pending = []
        for row in data.get("running") or []:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            if row.get("holder") == "tmux" and same_boot:
                pending.append(row)  # may still run in the tmux service: the reconcile looks
                continue
            reason = "kiboto_restarted" if same_boot else "machine_restarted"
            ended.append({**self._public(row), "reason": reason, "ended_at": now, "by": ""})
        self._pending = pending if pending or term_tmux.server_up() else None
        self.ended = ended
        self._prune_ended()
        self._write()

    async def _reconcile(self, rows: list[dict[str, Any]]) -> None:
        """Kiboto's start on Kiboto OS: each host session the list kept that still runs in the tmux service opens
        again (its replay seeded with tmux's history); one gone from it has ended; a tmux session Kiboto does not
        list ends (nothing runs that Kiboto cannot show), and the service with the last one."""
        found = await asyncio.to_thread(term_tmux.list_sessions) or {}
        back: set[str] = set()
        for row in rows:
            info = found.get(term_tmux.session_name(str(row["id"])))
            s = await self._adopt(row, info[1]) if info else None
            if s is None:
                self.ended.append({**self._public(row), "reason": "ended_away", "ended_at": self.wall(), "by": ""})
            else:
                back.add(term_tmux.session_name(s.id))
        await asyncio.to_thread(term_tmux.tidy, back)
        self._prune_ended()
        self._write()
        if self.sessions:
            self._ensure_sweep()

    async def _adopt(self, row: dict[str, Any], pane_pid: int) -> Session | None:
        if row.get("kind") != "host" or not row.get("owner_id") or str(row["id"]) in self.sessions:
            return None
        try:
            started = float(row.get("started_at") or 0) or self.wall()
            name = clean_name(row.get("name") or "")
        except (TypeError, ValueError):
            return None
        now = self.clock()
        s = Session(
            id=str(row["id"]),
            owner_id=str(row["owner_id"]),
            owner_name=str(row.get("owner_name") or ""),
            kind="host",
            name=name,
            holder=TmuxHolder(str(row["id"]), pane_pid),
            created_wall=started,
            created_at=now - max(0.0, self.wall() - started),  # the life limit counts from its real start
            last_input_at=now,
            detached_since=now,
        )
        ring_add(s.ring, await asyncio.to_thread(term_tmux.capture, s.id))
        self.sessions[s.id] = s
        try:
            await s.holder.start(s.cols, s.rows, lambda chunk: self._output(s, chunk), lambda why: self._exited(s, why))
        except OSError as exc:
            self.sessions.pop(s.id, None)
            logger.warning("[Terminal] A kept host session could not be opened again: %s", one_line(exc))
            return None
        s.started = True
        self._loop = asyncio.get_running_loop()
        logger.info("[Terminal] A kept host session ran on through Kiboto's restart: %s", s.id)
        return s

    @staticmethod
    def _public(row: dict[str, Any]) -> dict[str, Any]:
        keys = ("id", "owner_id", "owner_name", "kind", "name", "app", "started_at")
        return {k: row.get(k, "") for k in keys}

    def _prune_ended(self) -> None:
        now = self.wall()
        fresh = [e for e in self.ended if now - float(e.get("ended_at") or 0) < ENDED_KEEP_SECONDS]
        fresh.sort(key=lambda e: float(e.get("ended_at") or 0), reverse=True)
        per: dict[str, int] = {}
        kept = []
        for e in fresh:
            owner = str(e.get("owner_id") or "")
            per[owner] = per.get(owner, 0) + 1
            if per[owner] <= ENDED_PER_ADMIN:
                kept.append(e)
        self.ended = kept

    def _row(self, s: Session) -> dict[str, Any]:
        return {
            "id": s.id,
            "owner_id": s.owner_id,
            "owner_name": s.owner_name,
            "kind": s.kind,
            "name": s.name,
            "app": s.container_name,
            "started_at": s.created_wall,
            "holder": s.holder.name,
        }

    def _write(self) -> None:
        running = [self._row(s) for s in self.sessions.values() if s.started and not s.ended]
        payload = {
            "boot_id": boot_id(),
            "running": running + list(self._pending or []),
            "ended": self.ended,
        }
        with self._file_lock:
            try:
                atomic_write_json(meta_path(), payload, indent=1)
            except OSError as exc:
                logger.warning("[Terminal] Could not write the session list: %s", one_line(exc))

    # ---- listing ----

    def mine(self, user_id: str) -> list[Session]:
        return [s for s in self.sessions.values() if s.owner_id == user_id and not s.ended]

    def get(self, session_id: str) -> Session | None:
        s = self.sessions.get(str(session_id or ""))
        return s if s and s.started and not s.ended else None

    def listing(self, user_id: str) -> dict[str, Any]:
        """The administrator's own sessions (with what the page shows), what ended of theirs today, and that other
        administrators' sessions exist (owner, kind, started, screens: nothing to open them by)."""
        self.load()
        limit = int(self.load_settings().get("background_limit_seconds") or host_terminal.DEFAULT_KEEP_BACKGROUND)
        now = self.clock()
        own, others = [], []
        for s in self.sessions.values():
            if not s.started or s.ended:
                continue
            if s.owner_id != user_id:
                others.append(
                    {
                        "id": s.id,
                        "owner": s.owner_name,
                        "kind": s.kind,
                        "started_at": s.created_wall,
                        "viewers": len(s.viewers),
                    }
                )
                continue
            at_prompt, busy = s.holder.foreground()
            left = None
            if not s.viewers and at_prompt:
                since = max(s.detached_since or now, s.prompt_since or now)
                left = max(0, int(limit - (now - since)))
            own.append(
                {
                    "id": s.id,
                    "name": s.name,
                    "kind": s.kind,
                    "app": s.container_name,
                    "container_id": s.container_id,
                    "holder": s.holder.name,
                    "started_at": s.created_wall,
                    "last_used_at": self.wall() - (now - max(s.last_input_at, s.created_at)),
                    "viewers": len(s.viewers),
                    "busy": "" if at_prompt else busy,
                    "background_left_s": left,
                    "survives_restart": bool(s.holder.survives_restart),
                }
            )
        ended = [
            {k: e.get(k) for k in ("id", "name", "kind", "app", "reason", "started_at", "ended_at", "by")}
            for e in self.ended
            if e.get("owner_id") == user_id
        ]
        return {"sessions": own, "ended": ended, "others": others}

    # ---- making, renaming, ending ----

    def room_for(self, owner_id: str, kind: str) -> None:
        """Raises SessionError when this administrator (or this box) runs as many sessions as allowed."""
        live = [s for s in self.sessions.values() if not s.ended]
        mine = [s for s in live if s.owner_id == owner_id]
        if len(live) >= MAX_PER_BOX:
            raise SessionError("box_full", f"This NAS runs {MAX_PER_BOX} terminal sessions. End one first.")
        if len(mine) >= MAX_PER_ADMIN:
            raise SessionError("too_many", f"You have {MAX_PER_ADMIN} terminal sessions running. End one first.")
        if kind == "host" and sum(1 for s in mine if s.kind == "host") >= MAX_HOST_PER_ADMIN:
            raise SessionError(
                "too_many_host", f"You have {MAX_HOST_PER_ADMIN} host sessions running. End one under Sessions first."
            )

    def _new_id(self) -> str:
        while True:
            sid = "".join(secrets.choice(_ID_CHARS) for _ in range(12))
            if sid not in self.sessions:
                return sid

    def _default_name(self, owner_id: str, kind: str, app: str) -> str:
        if kind != "host":
            return (app or "App")[:NAME_MAX]
        taken = {s.name for s in self.mine(owner_id)}
        n = 1
        while f"Host {n}" in taken:
            n += 1
        return f"Host {n}"

    async def create(
        self,
        *,
        owner_id: str,
        owner_name: str,
        kind: str,
        holder: Holder,
        name: str = "",
        container_id: str = "",
        container_name: str = "",
        cols: int = 100,
        rows: int = 30,
        ip: str = "",
    ) -> Session:
        """Starts a kept session (its slot is taken before the holder starts, so two at once can't pass the limit)."""
        await self.ensure_loaded()
        self.room_for(owner_id, kind)
        now = self.clock()
        s = Session(
            id=self._new_id(),
            owner_id=owner_id,
            owner_name=owner_name,
            kind=kind,
            name=clean_name(name) if name else self._default_name(owner_id, kind, container_name),
            holder=holder,
            created_wall=self.wall(),
            created_at=now,
            container_id=container_id,
            container_name=container_name,
            last_input_at=now,
            detached_since=now,
            cols=max(10, min(500, int(cols or 100))),
            rows=max(4, min(200, int(rows or 30))),
        )
        self.sessions[s.id] = s
        bind = getattr(holder, "bind", None)
        if bind is not None:
            bind(s.id)  # a tmux holder names its tmux session after the session
        try:
            await holder.start(s.cols, s.rows, lambda chunk: self._output(s, chunk), lambda why: self._exited(s, why))
        except OSError:
            self.sessions.pop(s.id, None)
            raise
        s.started = True
        self._loop = asyncio.get_running_loop()
        self._write()
        await self.audit(
            "terminal.session.started",
            owner_id,
            owner_name,
            ip,
            {"sid": s.id, "kind": kind, "app": container_name, "holder": holder.name},
        )
        self._ensure_sweep()
        return s

    async def rename(self, session_id: str, user_id: str, user_name: str, name: str, ip: str = "") -> Session:
        s = self.get(session_id)
        if s is None or s.owner_id != user_id:
            raise SessionError("not_found", "No such session.")
        s.name = clean_name(name)
        self._write()
        for v in s.viewers.values():
            self._note(v, {"type": "session", "id": s.id, "name": s.name, "kind": s.kind})
        await self.audit("terminal.session.renamed", user_id, user_name, ip, {"sid": s.id})
        return s

    async def end(self, session_id: str, reason: str, *, by_id: str = "", by_name: str = "", ip: str = "") -> bool:
        """Ends a session: its screens are told why and closed, its holder ends the shell as today's terminal does,
        it moves to the ended list. False when it had already ended."""
        s = self.sessions.pop(str(session_id or ""), None)
        if s is None or s.ended:
            return False
        s.ended = reason
        for v in list(s.viewers.values()):
            v.detach_reason = "ended"
            self._note(v, {"type": "ended", "reason": reason})
            v.close_with = (1000, "Session ended")
            v.wake.set()
        for token, entry in list(self.resume.items()):
            if entry[1] == s.id:
                self.resume.pop(token, None)
        await s.holder.close()
        duration = int(self.clock() - s.created_at)
        self.ended.append(
            {
                **self._public(self._row(s)),
                "reason": reason,
                "ended_at": self.wall(),
                "by": by_name if by_id and by_id != s.owner_id else "",
            }
        )
        self._prune_ended()
        self._write()
        await self.audit(
            "terminal.session.ended",
            by_id or s.owner_id,
            by_name or s.owner_name,
            ip,
            {"sid": s.id, "reason": reason, "duration_s": duration, "by": by_name or "system", "owner": s.owner_name},
        )
        return True

    async def end_all(self, reason: str, *, kind: str = "", by_id: str = "", by_name: str = "", ip: str = "") -> int:
        ids = [s.id for s in self.sessions.values() if s.started and not s.ended and (not kind or s.kind == kind)]
        n = 0
        for sid in ids:
            n += await self.end(sid, reason, by_id=by_id, by_name=by_name, ip=ip)
        return n

    async def _disconnect_viewer(self, v: Viewer, reason: str = "signed_out") -> None:
        if v.close_with is not None:
            return
        v.detach_reason = reason
        v.close_with = (1008, "Session ended")
        v.wake.set()

    def end_signed_out(self, user_id: str) -> int:
        """users_db's hook after a person's sign-ins were ended (sign out everywhere, a lost device, a new password),
        called from a worker thread: all of their kept sessions (host, container, light) end unless shown by a still
        signed-in browser, and any revoked viewers are actively disconnected."""
        loop = self._loop
        if loop is None or not self.sessions:
            return 0
        doomed: list[str] = []
        revoked_viewers: list[Viewer] = []
        token_ok: dict[str, bool] = {}

        def _is_ok(tok: str) -> bool:
            if not tok:
                return False
            if tok not in token_ok:
                token_ok[tok] = bool(self.signed_in(tok))
            return token_ok[tok]

        for s in list(self.sessions.values()):
            if s.owner_id != user_id or s.ended or not s.started:
                continue
            viewers = list(s.viewers.values())
            alive_viewer = False
            session_revoked: list[Viewer] = []
            for v in viewers:
                if v.sign_in_token and _is_ok(v.sign_in_token):
                    alive_viewer = True
                elif v.sign_in_token:
                    session_revoked.append(v)
            if alive_viewer:
                revoked_viewers.extend(session_revoked)
                continue
            doomed.append(s.id)
        for v in revoked_viewers:
            with contextlib.suppress(RuntimeError):
                asyncio.run_coroutine_threadsafe(self._disconnect_viewer(v), loop)
        for sid in doomed:
            with contextlib.suppress(RuntimeError):  # the loop has stopped: the process is ending anyway
                asyncio.run_coroutine_threadsafe(self.end(sid, "signed_out_everywhere"), loop)
        return 0  # nothing here is a sign-in of its own (users_db counts those)

    # ---- output, input, screens ----

    def _output(self, s: Session, chunk: bytes) -> None:
        ring_add(s.ring, chunk)
        for v in list(s.viewers.values()):
            if v.close_with is not None:
                continue
            if v.queued + len(chunk) > VIEWER_QUEUE_BYTES:
                # a screen too far behind never slows the shell: it opens again from the ring
                v.detach_reason = "slow"
                v.close_with = (4408, "Reconnecting")
            else:
                v.queue.append(chunk)
                v.queued += len(chunk)
            v.wake.set()

    def _exited(self, s: Session, why: str) -> None:
        if not s.ended:
            asyncio.ensure_future(self.end(s.id, why))

    @staticmethod
    def _note(v: Viewer, frame: dict[str, Any]) -> None:
        v.queue.append(fast_dumps(frame))
        v.wake.set()

    def _broadcast_viewers(self, s: Session) -> None:
        for v in s.viewers.values():
            self._note(v, {"type": "viewers", "n": len(s.viewers)})

    async def _apply_size(self, s: Session, v: Viewer) -> None:
        if v.cols <= 0 or v.rows <= 0 or (v.cols, v.rows) == (s.cols, s.rows):
            s.size_owner = v.id
            return
        s.size_owner = v.id
        s.cols, s.rows = v.cols, v.rows
        await s.holder.resize(s.cols, s.rows)
        for other in s.viewers.values():
            if other is not v:
                self._note(other, {"type": "size", "cols": s.cols, "rows": s.rows})

    async def _send_loop(self, v: Viewer) -> None:
        while True:
            if not v.queue and v.close_with is None:
                v.wake.clear()
                if not v.queue and v.close_with is None:
                    await v.wake.wait()
            while v.queue:
                item = v.queue[0]
                if isinstance(item, str):
                    v.queue.popleft()
                    await v.ws.send_text(item)
                    continue
                batch = bytearray()
                while (
                    v.queue
                    and isinstance(v.queue[0], bytes)
                    and (not batch or len(batch) + len(v.queue[0]) <= _COALESCE_MAX_BYTES)
                ):
                    chunk = v.queue.popleft()
                    assert isinstance(chunk, bytes)
                    v.queued -= len(chunk)
                    batch.extend(chunk)
                await v.ws.send_bytes(bytes(batch))
            if v.close_with is not None:
                with contextlib.suppress(RuntimeError, OSError):
                    await v.ws.close(code=v.close_with[0], reason=v.close_with[1])
                return

    async def _recv_loop(self, s: Session, v: Viewer) -> None:
        while True:
            msg = await v.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                code = msg.get("code") or 1000
                v.detach_reason = v.detach_reason or ("tab_closed" if code in (1000, 1001) else "network")
                return
            data = msg.get("bytes")
            if data:
                v.last_input = s.last_input_at = self.clock()
                if s.size_owner != v.id:
                    await self._apply_size(s, v)
                await s.holder.write(data)
                continue
            try:
                ctrl = json.loads(msg.get("text") or "")
            except ValueError:
                continue
            if not isinstance(ctrl, dict):
                continue
            if ctrl.get("type") == "resize":
                try:
                    v.cols = max(10, min(500, int(ctrl.get("cols", 0))))
                    v.rows = max(4, min(200, int(ctrl.get("rows", 0))))
                except (TypeError, ValueError):
                    continue
                if s.size_owner in ("", v.id) or len(s.viewers) == 1:
                    await self._apply_size(s, v)
            elif ctrl.get("type") == "focus":
                await self._apply_size(s, v)

    async def serve(
        self,
        s: Session,
        ws: Any,
        *,
        via: str,
        user_id: str,
        user_name: str,
        ip: str = "",
        sign_in_token: str = "",
    ) -> str:
        """Shows the session on one accepted WebSocket until it closes; returns why the screen went (the shell runs
        on). The screen gets the session, the replay of the ring, then live output and its resume token."""
        if len(s.viewers) >= MAX_VIEWERS:
            await ws.close(code=1008, reason="This session is open on too many screens")
            return "too_many_screens"
        now = self.clock()
        v = Viewer(id=secrets.token_hex(6), ws=ws, sign_in_token=sign_in_token, last_input=now)
        replay = bytes(s.ring)  # taken with the screen added, before any await: later output goes to its queue
        s.viewers[v.id] = v
        s.detached_since = None
        token = self.issue_resume(s.owner_id, s.id)
        self._loop = asyncio.get_running_loop()
        try:
            await ws.send_text(json.dumps({"type": "session", "id": s.id, "name": s.name, "kind": s.kind}))
            await ws.send_text(json.dumps({"type": "replay", "bytes": len(replay)}))
            for at in range(0, len(replay), _REPLAY_CHUNK):
                await ws.send_bytes(replay[at : at + _REPLAY_CHUNK])
            await ws.send_text(json.dumps({"type": "live"}))
            await ws.send_text(json.dumps({"type": "resume", "token": token}))
            await self.audit("terminal.session.attached", user_id, user_name, ip, {"sid": s.id, "via": via})
            self._broadcast_viewers(s)
            if replay:  # full-screen programs draw again for the new screen
                await s.holder.resize(s.cols, max(4, s.rows - 1))
                await s.holder.resize(s.cols, s.rows)
            v.wake.set()
            tasks = [asyncio.create_task(self._send_loop(v)), asyncio.create_task(self._recv_loop(s, v))]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, RuntimeError) as exc:
            v.detach_reason = v.detach_reason or "network"
            logger.debug("[Terminal] A session screen went: %s", one_line(exc))
        finally:
            s.viewers.pop(v.id, None)
            self.arm_resume(token)
            if not s.viewers and not s.ended:
                s.detached_since = self.clock()
                s.prompt_since = None
            if s.size_owner == v.id:
                s.size_owner = ""
            if not s.ended:
                self._broadcast_viewers(s)
        reason = v.detach_reason or "network"
        if reason != "ended":
            await self.audit("terminal.session.detached", user_id, user_name, ip, {"sid": s.id, "reason": reason})
        return reason

    # ---- resume tokens: the same tab, back within RESUME_SECONDS, without the password ----

    def issue_resume(self, user_id: str, session_id: str) -> str:
        now = self.clock()
        for token, entry in list(self.resume.items()):
            if entry[2] < now:
                self.resume.pop(token, None)
        token = secrets.token_urlsafe(24)
        self.resume[token] = [user_id, session_id, math.inf]
        return token

    def arm_resume(self, token: str) -> None:
        entry = self.resume.get(token)
        if entry is not None:
            entry[2] = self.clock() + RESUME_SECONDS

    def take_resume(self, token: str, user_id: str, session_id: str) -> bool:
        """Used up: True when it was this person's for this session, its screen has gone and it is still in time.
        Does not burn the token if the old screen has not finished closing yet (brief half-open network drop)."""
        key = str(token or "")
        entry = self.resume.get(key)
        if entry is None:
            return False
        who, sid, until = entry
        if who != user_id or sid != session_id:
            return False
        if until == math.inf:
            return False
        self.resume.pop(key, None)
        return until >= self.clock()

    # ---- timers ----

    def _ensure_sweep(self) -> None:
        if self._sweep is None or self._sweep.done():
            self._sweep = asyncio.get_running_loop().create_task(self._sweep_loop())

    async def _sweep_loop(self) -> None:
        while self.sessions:
            await asyncio.sleep(SWEEP_SECONDS)
            try:
                await self.sweep_once()
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
                logger.warning("[Terminal] Session check failed: %s", one_line(exc))

    async def sweep_once(self) -> None:
        """One look (every SWEEP_SECONDS): owners and switches, the life limit, the background limit at the prompt,
        and screens left without typing for the idle time (they close; the session runs on)."""
        cfg = await asyncio.to_thread(self.load_settings)
        now = self.clock()
        owners: dict[str, bool] = {}
        tokens_ok: dict[str, bool] = {}
        for s in list(self.sessions.values()):
            if not s.started or s.ended:
                continue
            if s.owner_id not in owners:
                owners[s.owner_id] = await asyncio.to_thread(self.owner_ok, s.owner_id)
            why = self._why_end(s, cfg, owners[s.owner_id], now)
            if why:
                await self.end(s.id, why)
                continue
            if now - s.created_at >= LIFE_SECONDS - LIFE_WARN_SECONDS and not s.warned_life:
                s.warned_life = True
                left = max(0, int(LIFE_SECONDS - (now - s.created_at)))
                for v in s.viewers.values():
                    self._note(v, {"type": "ending", "in_s": left, "reason": "life_limit"})
            idle = int(cfg.get("idle_timeout_seconds") or host_terminal.DEFAULT_IDLE_TIMEOUT)
            for v in list(s.viewers.values()):
                if v.close_with is not None:
                    continue
                if v.sign_in_token:
                    if v.sign_in_token not in tokens_ok:
                        tokens_ok[v.sign_in_token] = await asyncio.to_thread(self.signed_in, v.sign_in_token)
                    if not tokens_ok[v.sign_in_token]:
                        v.detach_reason = "signed_out"
                        v.close_with = (1008, "Session ended")
                        v.wake.set()
                        continue
                if now - v.last_input >= idle:
                    v.detach_reason = "idle"
                    self._note(v, {"type": "idle", "minutes": max(1, round(idle / 60))})
                    v.close_with = (4000, "Closed after a time without typing")
                    v.wake.set()

    def _why_end(self, s: Session, cfg: dict[str, Any], owner_ok: bool, now: float) -> str:
        if not owner_ok:
            return "owner_removed"
        if not cfg.get("keep_sessions"):
            return "keeping_off"
        if s.kind == "host" and not cfg.get("host_shell_enabled"):
            return "host_shell_off"
        if now - s.created_at >= LIFE_SECONDS:
            return "life_limit"
        if s.viewers:
            s.prompt_since = None
            return ""
        at_prompt, _busy = s.holder.foreground()
        if not at_prompt:
            s.prompt_since = None  # a program runs: the countdown starts again once it is back at its prompt
            return ""
        if s.prompt_since is None:
            s.prompt_since = now
        since = max(s.detached_since or now, s.prompt_since)
        limit = int(cfg.get("background_limit_seconds") or host_terminal.DEFAULT_KEEP_BACKGROUND)
        return "background_limit" if now - since >= limit else ""


async def _resume(brk: Broker) -> None:
    try:
        await brk.ensure_loaded()
    except (OSError, ValueError, RuntimeError) as exc:
        logger.warning("[Terminal] The kept host sessions were not opened again: %s", one_line(exc))


def resume_at_start() -> None:
    """Kiboto's start (main.lifespan): where the tmux service kept host sessions through the restart, they open again
    now, so their limits keep counting before anyone opens Terminal. Nothing where no such service runs."""
    if not term_tmux.server_up():
        return
    brk = broker()
    brk._resume_task = asyncio.get_running_loop().create_task(_resume(brk))


def attach_allowed(user_id: str, ip: str) -> bool:
    """At most ATTACH_PER_USER opens a minute per person and ATTACH_PER_IP per address."""
    if rate_limit.hit(f"term.attach.user.{user_id}", ATTACH_PER_USER, 60):
        return False
    return not (ip and rate_limit.hit(f"term.attach.ip.{ip}", ATTACH_PER_IP, 60))


_BROKER: Broker | None = None


def broker() -> Broker:
    global _BROKER
    if _BROKER is None:
        _BROKER = Broker()
    return _BROKER


def reset_for_tests(new: Broker | None = None) -> None:
    global _BROKER
    _BROKER = new


def _on_sessions_ended(user_id: str) -> int:
    return _BROKER.end_signed_out(user_id) if _BROKER is not None else 0


def register_hooks() -> None:
    """Sign out everywhere (and a lost device, a new password) ends the person's background host sessions."""
    from backend.users_db import on_sessions_ended

    on_sessions_ended(_on_sessions_ended)
