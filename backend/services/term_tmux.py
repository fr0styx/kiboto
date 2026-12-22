"""Kept host shells that outlive a Kiboto restart or update, on Kiboto OS (persistent terminals, term-3).

With keeping on (term_sessions), a kept host shell on Kiboto OS lives in a tmux server of its own service,
`kiboto-term`, instead of in Kiboto's process: a restart or an update of Kiboto ends only Kiboto's tmux client of
it, and the next Kiboto opens the session again from the list it kept (term_sessions.Broker reconciles at start).
Nothing of this runs while keeping is off, on Companion, or where tmux is not installed: host shells are then
term_sessions' in-memory pty holders, ended by a restart as before.

Root's part is two host door operations with no arguments (ADR 0006): `terminal.keep_start` starts the service
with exactly the user and the protections of kiboto.service (web_user.unit_text(): Kiboto's own user, no new
privileges, a read-only system), as root only where Kiboto itself runs as root (web_user off), plus the EXTRAS
below; `terminal.keep_stop` stops it, ending every kept host shell (the backstop when Kiboto cannot reach the
server). The command is fixed: `tmux -D -S <socket> -f /dev/null` (no configuration file anyone else writes).
The web process does the rest as the same user through the server's socket, in a folder only that user enters:
the options, the sessions, what a session printed before a restart. Output never leaves tmux and Kiboto's memory.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable

from backend import door, runtime, settings
from backend.config import logger
from backend.logging_config import one_line
from backend.services import host_basics

UNIT = "kiboto-term"
RUN_DIR = "/run/kiboto-term"  # the service's RuntimeDirectory: 0700, its user's, gone when it stops
SOCKET = RUN_DIR + "/keep.sock"
PREFIX = "kb-"  # a kept session's tmux name: kb-<its id>
HISTORY = 10000  # lines a tmux session keeps; a restart brings them back to the screen
PROGRAM_DIRS = ("/usr/bin", "/bin")
START_WAIT_SECS = 5.0
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# what the service has beyond kiboto.service's user and protections (tests pin both)
EXTRAS = (
    "RuntimeDirectory=kiboto-term",
    "RuntimeDirectoryMode=0700",
    "Restart=no",
    "KillMode=control-group",
    "TasksMax=1024",
)
# the server's options, set through its socket when it starts: no status line, no prefix key or mouse (every
# key goes to the shell), no wait after Escape, 10,000 lines of history, the window as big as the screen that
# typed last, no alternate screen on the outside (lines scrolled away reach the page's own scrollback), no
# titles, no environment taken from Kiboto's client, kept while no client shows a session
OPTIONS: tuple[tuple[str, ...], ...] = (
    ("-s", "exit-empty", "off"),
    ("-g", "status", "off"),
    ("-g", "prefix", "None"),
    ("-g", "prefix2", "None"),
    ("-g", "mouse", "off"),
    ("-s", "escape-time", "0"),
    ("-g", "history-limit", str(HISTORY)),
    ("-gw", "window-size", "latest"),
    ("-s", "terminal-overrides", "xterm*:smcup@:rmcup@"),
    ("-as", "terminal-features", "xterm*:RGB"),  # the page's terminal shows 24-bit colour (it is never asked)
    ("-g", "set-titles", "off"),
    ("-g", "update-environment", ""),
    ("-g", "destroy-unattached", "off"),
)
TERMINFO_DIRS = ("/usr/share/terminfo", "/lib/terminfo", "/etc/terminfo")
# what Kiboto's tmux client asks the terminal outside when it attaches (device attributes, version, the
# colours). Taken out of what the screens get: kept in the replay, every screen opening the session later
# would answer again, and tmux, which no longer waits for an answer, would type the answer into the shell.
QUERIES = re.compile(rb"\x1b\[>?0?c|\x1b\[>0?q|\x1b\](?:1[0-9]|4;[0-9]{1,3});\?(?:\x1b\\|\x07)")

Run = Callable[..., tuple[int, str]]
_lock = threading.Lock()  # a server started or stopped while a session is made or ended


def program(dirs: tuple[str, ...] = PROGRAM_DIRS) -> str:
    """The system's own tmux: a file owned by root that nobody else can change. ValueError when there is none."""
    for d in dirs:
        path = os.path.realpath(os.path.join(d, "tmux"))
        try:
            st = os.stat(path)
        except OSError:
            continue
        if os.path.isfile(path) and st.st_uid == 0 and not st.st_mode & 0o022:
            return path
    raise ValueError("tmux is not installed.")


def usable() -> bool:
    """Whether a new kept host shell lives in the tmux service: Kiboto OS with its host door and tmux, never in
    tests. Elsewhere it is an in-memory pty holder, ended by a restart."""
    if settings.test_mode() or runtime.edition() != "os" or not door.available():
        return False
    try:
        program()
    except ValueError:
        return False
    return True


def server_up() -> bool:
    return os.path.exists(SOCKET)


def session_name(session_id: str) -> str:
    return PREFIX + str(session_id)


# ---- root's side (the host door) ----


def _home(user: str) -> str:
    import pwd

    try:
        home = pwd.getpwnam(user).pw_dir
    except KeyError:
        return ""
    return home if os.path.isabs(home) and not any(c.isspace() or c in "\"'\\%$" for c in home) else ""


def service_properties(web_user_on: bool, home: str, data_dir: str = "", pool_path: str = "") -> list[str]:
    """The service's properties: kiboto.service's user and protections where Kiboto runs as its own user, the
    EXTRAS, and the shells' clean environment."""
    from backend.services import web_user

    props: list[str] = []
    if web_user_on:
        text = web_user.unit_text(data_dir, pool_path)
        props = [ln for ln in text.splitlines() if ln and not ln.startswith(("#", "[")) and "=" in ln]
    env = f"Environment=PATH={PATH} LANG=C.UTF-8 COLORTERM=truecolor"
    return [*props, *EXTRAS, env + (f" HOME={home}" if home else "")]


def unit_command(tmux: str, props: list[str]) -> list[str]:
    cmd = ["systemd-run", "--unit", UNIT, "--quiet", "--collect", "--description", "Kiboto: kept terminal sessions"]
    for prop in props:
        cmd += ["-p", prop]
    return [*cmd, "--", tmux, "-D", "-S", SOCKET, "-f", "/dev/null"]


def _state(run: Run) -> str:
    return run(["systemctl", "is-active", UNIT], timeout=15)[1].strip()


def _active(run: Run) -> bool:
    return _state(run) in ("active", "activating")


def keep_start_here(
    run: Run | None = None,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], object] = time.sleep,
) -> bool:
    """The host door's operation terminal.keep_start (no arguments): starts the kept sessions' tmux server in its
    own service, as Kiboto's own user with kiboto.service's protections (as root only where Kiboto runs as root).
    True when it runs (also when it ran already)."""
    from backend import config
    from backend.services import web_user

    run = run or host_basics.run
    tmux = program()  # ValueError: tmux is not installed
    state, deadline = _state(run), clock() + START_WAIT_SECS
    while state == "deactivating" and clock() < deadline:  # the server that just ended its last session
        pause(0.2)
        state = _state(run)
    if state in ("active", "activating"):
        return True
    run(["systemctl", "reset-failed", UNIT], timeout=15)  # an earlier run's end, kept for its exit status
    on = web_user.is_on()
    props = service_properties(on, _home(web_user.USER if on else "root"), config.DATA_DIR, config.POOL_PATH)
    code, said = run(unit_command(tmux, props), timeout=30)
    if code != 0:
        logger.warning("[Terminal] The kept sessions' service could not start: %s", one_line(said))
    return code == 0


def keep_stop_here(run: Run | None = None) -> bool:
    """The host door's operation terminal.keep_stop (no arguments): stops the service, ending every kept host
    shell. True when it is not running afterwards (also when it was not running)."""
    run = run or host_basics.run
    run(["systemctl", "stop", UNIT], timeout=30)
    return not _active(run)


# ---- the web process's side, through the server's socket (same user) ----


def _binary() -> str:
    try:
        return program()
    except ValueError as exc:
        raise OSError(str(exc)) from None


def _tmux(*args: str, run: Run | None = None, timeout: float = 10) -> tuple[int, str]:
    try:
        cmd = [_binary(), "-S", SOCKET, *args]
    except OSError as exc:
        return 127, str(exc)
    return (run or host_basics.run)(cmd, timeout=timeout)


def _default_terminal(dirs: tuple[str, ...] = TERMINFO_DIRS) -> str:
    name = "tmux-256color"
    return name if any(os.path.exists(os.path.join(d, name[0], name)) for d in dirs) else "screen-256color"


def configure(run: Run | None = None) -> list[str]:
    """Sets the server's options, one at a time (one an older tmux does not know leaves the others set).
    Returns the options it refused."""
    refused = []
    for scope, name, value in (*OPTIONS, ("-s", "default-terminal", _default_terminal())):
        code, said = _tmux("set-option", scope, name, value, run=run)
        if code != 0:
            refused.append(name)
            logger.warning("[Terminal] tmux refused the option %s: %s", name, one_line(said))
    return refused


def list_sessions(run: Run | None = None) -> dict[str, tuple[int, int]] | None:
    """The server's sessions: {name: (made at, its shell's process id)}; None when no server answers."""
    if not server_up():
        return None
    code, out = _tmux("list-sessions", "-F", "#{session_name}\t#{session_created}\t#{pane_pid}", run=run)
    if code != 0:
        return {} if "no sessions" in out else None
    found: dict[str, tuple[int, int]] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            found[parts[0]] = (int(parts[1]), int(parts[2]))
    return found


def session_alive(session_id: str, run: Run | None = None) -> bool:
    """Whether a kept session's shell still runs: the server answers and has the session with a live pane. Kiboto's
    own client ending (Kiboto stopping, or the client killed) leaves this True; the shell exiting makes it False."""
    if not server_up():
        return False
    code, out = _tmux("list-panes", "-s", "-t", "=" + session_name(session_id), "-F", "#{pane_dead}", run=run)
    return code == 0 and any(line.strip() == "0" for line in out.splitlines())


def _ask_door(op: str) -> bool:
    try:
        return bool(door.call(op))
    except (OSError, door.DoorError) as exc:
        logger.warning("[Terminal] The host door did not do %s: %s", op, one_line(exc))
        return False


def ensure_server(
    run: Run | None = None,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], object] = time.sleep,
) -> None:
    """A running server with its options set: started through the host door when none answers. OSError when it
    can't be had (the caller then holds the shell in memory)."""
    if list_sessions(run) is not None:
        return
    if not _ask_door("terminal.keep_start"):
        raise OSError("the kept sessions' service did not start")
    deadline = clock() + START_WAIT_SECS
    while list_sessions(run) is None:
        if clock() >= deadline:
            raise OSError("the kept sessions' service did not answer")
        pause(0.1)
    configure(run)


def new_session(session_id: str, cols: int, rows: int, shell: str, home: str, run: Run | None = None) -> int:
    """Starts a kept session's shell in the server (started first where needed); returns the shell's process id."""
    with _lock:
        ensure_server(run)
        args = ["new-session", "-d", "-P", "-F", "#{pane_pid}", "-s", session_name(session_id)]
        args += ["-x", str(int(cols)), "-y", str(int(rows))]
        if home:
            args += ["-c", home]
        code, out = _tmux(*args, shell, "-i", run=run)  # two words: tmux runs the shell itself, not through sh -c
    pid = out.strip().splitlines()[-1] if code == 0 and out.strip() else ""
    if not pid.isdigit():
        raise OSError(f"tmux did not start the shell: {one_line(out)}")
    return int(pid)


def attach_argv(session_id: str) -> list[str]:
    """Kiboto's client of one session (on a pseudo-terminal of its own). OSError when tmux is not installed."""
    return [_binary(), "-S", SOCKET, "attach-session", "-t", "=" + session_name(session_id)]


def without_queries(chunk: bytes) -> bytes:
    """Output of Kiboto's tmux client without its questions to the terminal (QUERIES)."""
    return QUERIES.sub(b"", chunk) if b"\x1b" in chunk else chunk


def capture(session_id: str, run: Run | None = None) -> bytes:
    """What a session printed (its history and its screen, with colours), as a screen opening it shows it."""
    pane = "=" + session_name(session_id) + ":"  # its window's pane (a bare "=name" is no pane)
    try:
        code, out = _tmux("capture-pane", "-p", "-e", "-J", "-S", f"-{HISTORY}", "-t", pane, run=run)
    except ValueError:  # not text: nothing to bring back
        return b""
    if code != 0 or not out:
        return b""
    return out.replace("\n", "\r\n").encode("utf-8", "replace") + b"\r\n"


def stop_server() -> bool:
    """The backstop: the host door stops the service (all kept host shells end). False when it could not."""
    if not server_up() or not door.available():
        return not server_up()
    return _ask_door("terminal.keep_stop")


def _empty_or_stop(run: Run | None, ended_one: bool) -> None:
    left = list_sessions(run)
    if left == {}:
        _tmux("kill-server", run=run)  # nothing kept: the service ends with its server
    elif left is None and not ended_one and server_up():
        stop_server()  # a server that does not answer any more: the door ends it


def end_session(session_id: str, run: Run | None = None) -> None:
    """Ends a kept session's shell (tmux hangs it up); the server goes with its last session."""
    with _lock:
        code, _said = _tmux("kill-session", "-t", "=" + session_name(session_id), run=run)
        _empty_or_stop(run, code == 0)


def tidy(keep: set[str], run: Run | None = None) -> list[str]:
    """After Kiboto's start: every session of the server that Kiboto does not list ends (nothing runs that
    Kiboto cannot show), and the server with them when none is left. Returns the names it ended."""
    with _lock:
        found = list_sessions(run)
        if found is None:
            if server_up():
                stop_server()
            return []
        gone = sorted(name for name in found if name not in keep)
        for name in gone:
            _tmux("kill-session", "-t", "=" + name, run=run)
        if not keep:
            _tmux("kill-server", run=run)
        return gone
