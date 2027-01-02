"""What a machine set up for Kiboto shows on its own screen, above the console's login prompt.

Kiboto's mark and wordmark drawn in block characters, where to open Kiboto, and the machine's state:
its name, system, pools, updates, SSH and when it started. While the first sign-in is waiting, the
code for it in a box; while the machine runs from a copy kept before an update, a notice that says so.

Root (the host door) writes it to /etc/issue.d/kiboto.issue; agetty puts the machine's name (\\n) and
address (\\4) in when it draws the prompt. The colours are the console's sixteen, which the kernel line
sets to Kiboto's (packaging/brand/grub/kiboto-look.cfg): black is the lagoon ground, magenta the
display black of Kib's face. Nothing here wakes a disk: pools come from `zpool list` (kept in memory)
and statvfs of mounted pools, updates from the note the update check leaves in DATA_DIR."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from typing import Any

from backend import config, runtime
from backend.config import logger

UPDATES_NOTE = "console-updates.json"  # in DATA_DIR, written by the update check (api/system.py)
WIDTH = 76  # fits an 80-column console, the smallest Terminus gives on a 1280 x 800 screen

ESC = "\033["
RESET, BOLD = f"{ESC}0m", f"{ESC}1m"
TEAL, GLOW, AMBER, INK = f"{ESC}36m", f"{ESC}96m", f"{ESC}33m", f"{ESC}37m"
MUTED, WHITE, GREEN, RED = f"{ESC}90m", f"{ESC}97m", f"{ESC}92m", f"{ESC}91m"
ON_DISPLAY, ON_TEAL = f"{ESC}45m", f"{ESC}46m"
_ESCAPES = re.compile(r"\033\[[0-9;]*m")

Run = Callable[[list[str]], tuple[int, str, str]]


_UNPRINTABLE = re.compile(r"[\x00-\x1f\x7f-\x9f\\]")


def plain(text: object, limit: int = 40) -> str:
    """Text from a file the web process writes (a pool's name, the update's version), as the console
    may show it: no control characters or escape sequences, which would reach the terminal, and no
    backslash, which agetty reads as one of its own escapes (OS9-DOOR-29)."""
    return _UNPRINTABLE.sub("?", str(text or ""))[:limit]


def _paint(color: str, text: str) -> str:
    return f"{color}{text}{RESET}"


def art() -> list[str]:
    """The front-panel mark (18 x 9: display with two eyes, the seam, the tray with its amber light)
    and the wordmark (41 x 5, the i's dot amber) beside it. A pixel is two full blocks, square in the
    console's 12 x 24 cells: the Terminus console font has no half blocks, only full blocks, box
    lines and a small square, so the art uses nothing else."""
    t = TEAL
    disp = _paint(ON_DISPLAY, " " * 14)
    gap = lambda n: _paint(ON_DISPLAY, " " * n)  # noqa: E731
    eyes = gap(3) + _paint(GLOW, "██") + gap(4) + _paint(GLOW, "██") + gap(3)
    rim = " " + _paint(t, "█" * 16) + " "  # one column short at both ends: the rounded corners
    mark = [
        rim,
        _paint(t, "██") + disp + _paint(t, "██"),
        _paint(t, "██") + eyes + _paint(t, "██"),
        _paint(t, "██") + eyes + _paint(t, "██"),
        _paint(t, "██") + disp + _paint(t, "██"),
        _paint(t, "█" * 18),
        _paint(f"{ESC}30;46m", "─" * 18),  # the seam: a lagoon line across the teal
        _paint(t, "█" * 12) + _paint(f"{ESC}33;46m", "■") + _paint(t, "█" * 5),
        rim,
    ]
    letters = (
        ("██    ", "██    ", "██  ██", "████  ", "██  ██"),  # k
        ("██", "  ", "██", "██", "██"),  # i
        ("██    ", "██    ", "█████ ", "██  ██", "█████ "),  # b
        ("      ", "      ", " ████ ", "██  ██", " ████ "),  # o
        ("     ", "██   ", "█████", "██   ", " ████"),  # t
        ("      ", "      ", " ████ ", "██  ██", " ████ "),  # o
    )
    word = [
        "  ".join(
            _paint(AMBER if (n, row) == (1, 0) else WHITE + BOLD, letter[row]) for n, letter in enumerate(letters)
        )
        for row in range(5)
    ]
    return [m + ("    " + word[i - 3] if 3 <= i < 8 else "") for i, m in enumerate(mark)]


def visible(text: str) -> int:
    return len(_ESCAPES.sub("", text))


def boxed(lines: list[str], color: str) -> list[str]:
    inner = WIDTH - 4
    out = [_paint(color, "┌" + "─" * (WIDTH - 2) + "┐")]
    for line in lines:
        out.append(_paint(color, "│ ") + line + " " * max(0, inner - visible(line)) + _paint(color, " │"))
    out.append(_paint(color, "└" + "─" * (WIDTH - 2) + "┘"))
    return out


def _gb(n: float) -> str:
    tb = n / 1e12
    return f"{tb:.1f} TB" if tb >= 1 else f"{n / 1e9:.0f} GB"


def _zfs(run: Run) -> dict[str, tuple[str, int, int]]:
    """name -> (health, allocated, size) from ZFS's own memory (no disk is read)."""
    code, out, _ = run(["zpool", "list", "-H", "-p", "-o", "name,health,alloc,size"])
    pools: dict[str, tuple[str, int, int]] = {}
    for line in (out or "").splitlines() if code == 0 else []:
        parts = line.split("\t")
        if len(parts) == 4 and parts[2].isdigit() and parts[3].isdigit():
            pools[parts[0]] = (parts[1], int(parts[2]), int(parts[3]))
    return pools


def pool_lines(run: Run, rows: list[dict[str, Any]] | None = None) -> list[str]:
    """One line per pool Kiboto knows: its health in words (with colour) and how full it is."""
    if rows is None:
        from backend.hardware.pal import pool_registry

        rows = pool_registry.load()
    zfs = _zfs(run) if any(r.get("fs_type") == "zfs" for r in rows) else {}
    width = max([len(plain(r.get("name"))) for r in rows] + [4]) + 2
    out = []
    for r in rows:
        name = plain(r.get("name"))
        if r.get("ejected"):
            out.append(f"{name:<{width}}{_paint(MUTED, 'ejected')}")
            continue
        if r.get("fs_type") == "zfs" and str(r.get("name") or "") in zfs:
            health, used, size = zfs[str(r.get("name") or "")]
            word = {"ONLINE": _paint(GREEN, "healthy"), "DEGRADED": _paint(AMBER, "degraded")}.get(
                health, _paint(RED, plain(health.lower(), 12))
            )
        else:
            mp = str(r.get("mountpoint") or "")
            if not mp or not os.path.ismount(mp):
                out.append(f"{name:<{width}}{_paint(RED, 'away')}")
                continue
            st = os.statvfs(mp)
            size, used = st.f_blocks * st.f_frsize, (st.f_blocks - st.f_bfree) * st.f_frsize
            word = _paint(GREEN, "mounted")
        pad = " " * (9 - visible(word))
        out.append(f"{name:<{width}}{word}{pad}  {_gb(used)} of {_gb(size)} used")
    return out


def updates_line(data_dir: str, now: float | None = None) -> str:
    from backend.fsutil import read_small_file

    try:  # the web process's file, read by root: never through a link or a pipe
        note = json.loads(read_small_file(os.path.join(data_dir, UPDATES_NOTE), 64 * 1024) or b"")
    except ValueError:
        return _paint(MUTED, "not checked yet")
    if not isinstance(note, dict):
        return _paint(MUTED, "not checked yet")
    if note.get("failed"):
        return _paint(AMBER, "check failed") + _paint(MUTED, "   Settings, System, Updates")
    checked = float(note.get("checked_at") or 0)
    when = time.strftime("%d %b %H:%M", time.localtime(checked)) if checked else ""
    if ((now or time.time()) - checked) > 3 * 86400:
        return _paint(MUTED, f"last checked {when}")
    if note.get("update_available"):
        latest = plain(note.get("latest") or "a new version", 20)
        return _paint(AMBER, f"Kiboto {latest} is ready") + _paint(MUTED, "   Settings, System, Updates")
    return f"up to date{_paint(MUTED, f', checked {when}')}"


def recovery_line() -> str:
    """For two weeks after the recovery key changed: when, so an owner who did not change it sees."""
    from backend import machine_key

    try:
        at = machine_key.recovery_changed_at()
    except (OSError, ValueError):
        return ""
    if not at:
        return ""
    when = time.strftime("%d %b %H:%M", time.localtime(at))
    return _paint(AMBER, f"changed {when}") + _paint(MUTED, "  if nobody here did that, make a new one in Kiboto")


def ssh_line(run: Run) -> str:
    code, out, _ = run(["systemctl", "is-active", "ssh"])
    if code == 0 and out.strip() == "active":
        return "on"
    return "off" + _paint(MUTED, "   turn it on in Settings, Security, Remote shell (SSH)")


def system_line() -> str:
    version = ""
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            version = dict(line.strip().split("=", 1) for line in f if "=" in line).get("VERSION_ID", "").strip('"')
    except OSError:
        version = ""
    return f"Debian {version or '13'}, kernel {os.uname().release}"


def filling_box() -> list[str]:
    """While a second system disk is filled or taken away, or Kiboto moves to another: which one, and
    that none may be pulled out."""
    from backend.services import system_disk_start

    comes, goes = plain(system_disk_start.at_work("add")), plain(system_disk_start.at_work("remove"))
    new = plain(system_disk_start.at_work("move"))
    if not comes and not goes and not new:
        return []
    what = f"Kiboto is copying itself to a second disk: {comes}" if comes else f"Kiboto is leaving this disk: {goes}"
    if new:
        what = f"Kiboto is moving to another disk: {new}"
    said = _paint(AMBER + BOLD, "Don't pull a disk out until this is finished.")
    return boxed([said, what[: WIDTH - 4]], AMBER) + [""]


def started_line() -> str:
    try:
        with open("/proc/stat", encoding="utf-8") as f:
            btime = next(int(line.split()[1]) for line in f if line.startswith("btime "))
    except (OSError, StopIteration, ValueError):
        return ""
    return time.strftime("%d %b %Y %H:%M", time.localtime(btime))


def render(
    code: str = "",
    *,
    run: Run | None = None,
    pools: list[dict[str, Any]] | None = None,
    copy: dict[str, Any] | None = None,
    data_dir: str | None = None,
) -> str:
    """The whole banner (agetty's escapes \\n and \\4 included, never inside a box, where the
    address would push the right border out; no other backslash)."""
    from backend import __version__

    run = run or _run
    label = lambda text: _paint(MUTED, f"{text:<15}")  # noqa: E731
    # 33 rows on a 1280 x 800 screen: the version sits under the wordmark, so the banner and the
    # prompt fit without scrolling the mark away (with up to two pools)
    lines = art()
    lines[-1] += "    " + _paint(MUTED, f"Kiboto {__version__} on {system_line().split(',')[0]}")
    lines.append("")
    if code:
        lines += boxed(
            [
                f"{BOLD}Kiboto is ready to be set up.{RESET}",
                "Open the address below and sign in the first time as  admin  with:",
                "",
                f"    {_paint(AMBER + BOLD, code)}",
                _paint(MUTED, "You then choose your own password, and this code goes away."),
            ],
            TEAL,
        ) + [""]
    if copy:
        made = copy.get("made_at") or 0
        when = time.strftime("%d %b %Y, %H:%M", time.localtime(float(made))) if made else ""
        before = plain(copy.get("before") or "an update")
        lines += boxed(
            [
                _paint(AMBER + BOLD, f"This start is from the copy made before Kiboto {before}"[: WIDTH - 4]),
                (f"({when}). " if when else "") + "The system and settings are as they were then.",
                "Restart to return to the current system.",
            ],
            AMBER,
        ) + [""]
    lines += filling_box()
    from backend.services import short_address
    from backend.tls_names import scheme

    web, number = scheme(), short_address.number()
    lines += [
        label("Open Kiboto")
        + _paint(WHITE + BOLD, f"{web}://\\n.local{number}")
        + ("" if number else _paint(MUTED, f"   then shows :{short_address.own_port()}")),
        " " * 15 + f"{web}://\\4{number}" + _paint(MUTED, "   on a phone or computer on the same network"),
        "",
        label("Name") + "\\n",
        label("System") + system_line(),
    ]
    plines = pool_lines(run, pools)
    for i, p in enumerate(plines or [_paint(MUTED, "no pool yet: make one in Settings, Storage")]):
        lines.append((label("Storage") if i == 0 else " " * 15) + p)
    lines += [
        label("Updates") + updates_line(data_dir or config.DATA_DIR),
        label("SSH") + ssh_line(run),
    ]
    started = started_line()
    if started:
        lines.append(label("Started") + started)
    changed = recovery_line()
    if changed:
        lines.append(label("Recovery key") + changed)
    lines += [
        "",
        _paint(MUTED, "This screen is for the machine's administrator. Everyday use is in the browser."),
        "",
        "",  # agetty takes the last line break for its own
    ]
    return "\n".join(lines)


def _read(path: str) -> str | None:
    """The banner as it stands; None when there is none yet (or it cannot be read: written anew)."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None
    except OSError as e:
        logger.debug("The console's banner could not be read: %s", e)
        return None


def _run(cmd: list[str]) -> tuple[int, str, str]:
    from backend import machine_key

    return machine_key.run(cmd, timeout=10)


def write(code: str = "", path: str | None = None, run: Run | None = None) -> bool:
    """Writes the banner when it differs (root, managed host). True when it changed; then the
    console draws it again. Mode 600: it may hold the first sign-in code (agetty runs as root)."""
    if not runtime.managed_host():
        return False
    if path is None:
        from backend import first_run

        path = first_run.ISSUE  # one banner file, which the first-time notice also uses
    try:
        from backend.services import boot_environments

        copy = boot_environments.started_from(boot_environments.detect_root_layout())
    except (OSError, ValueError):
        copy = None
    text = render(code, run=run, copy=copy)
    if _read(path) == text:
        return False
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        part = path + ".part"
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(part, path)
    except OSError as e:
        logger.warning("The console's banner could not be written: %s", e)
        return False
    return True


def redraw(run: Run | None = None) -> None:
    """The console prints its banner when it draws the login prompt: agetty --reload draws it again."""
    code, _, said = (run or _run)(["agetty", "--reload"])
    if code != 0:
        logger.info("The console could not draw its banner again: %s", said.strip()[:200])


def refresh_here() -> bool:
    """The banner as it should be now (the first sign-in code while it waits), drawn again if it changed."""
    from backend import first_run  # here: first_run reaches this module

    changed = write(first_run.read_code())  # never through a link: root reads it
    if changed:
        redraw()
    return changed


def refresh() -> None:
    """From the web process: through the host door (root writes /etc)."""
    if not runtime.managed_host():
        return
    from backend import door

    door.via("console.refresh", refresh_here)


def note_update_check(result: dict[str, Any], data_dir: str | None = None) -> None:
    """The update check's answer, for the console (the web process keeps it only in memory)."""
    from backend.fsutil import atomic_write_json

    # A timeout can have an empty message. Keep only the outcome on the machine's public screens.
    failed = result.get("error") is not None
    note = {
        "checked_at": time.time(),
        "failed": failed,
        "update_available": not failed and bool(result.get("update_available")),
        "latest": "" if failed else str(result.get("latest_version") or result.get("latest") or "")[:32],
    }
    try:
        atomic_write_json(os.path.join(data_dir or config.DATA_DIR, UPDATES_NOTE), note)
    except OSError:
        logger.debug("console_screen: the update note could not be written", exc_info=True)
