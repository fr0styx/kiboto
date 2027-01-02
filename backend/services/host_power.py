"""Restarting or switching off the host, checked (SET-31, Power stage 4; Power finding A11).

The manual route ran the first command it found with Popen and said "dispatched" without looking
at the answer. Inside a container "reboot" and "poweroff" do not reach the host at all, and when
nothing worked it fell back to the kernel's emergency keys, which cut the power without stopping
anything. Now there is one list of commands that really act on the host, used by the Restart and
Shut down buttons and by the UPS shutdown alike; each is run and its answer read; and when there is
none the page says so before anything is stopped, instead of pretending.

While apt changes packages it holds a lock with systemd (an inhibitor), and `poweroff` is refused, for
root too. That is right for the buttons and the schedule: they wait. Two things cannot wait, a UPS
battery that is nearly empty and drives that stay too hot (switch_off_now).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
from collections.abc import Callable
from typing import Any

from backend.settings import test_mode

logger = logging.getLogger(__name__)

# commands mounted from the host (docker-compose: /host/reboot, /host/powerdown) or the host's own
# (Unraid's /usr/local/sbin), then, only when Kiboto runs on the host itself, the system's
HOST_COMMANDS = {
    "reboot": ("/host/reboot", "/usr/local/sbin/reboot"),
    "shutdown": ("/host/powerdown", "/usr/local/sbin/powerdown"),
}
OWN_COMMANDS = {"reboot": ("reboot",), "shutdown": ("poweroff",)}
CONTAINER_MARK = "/.dockerenv"
WAIT_SECS = 20  # a command that is still running after this is taken as the host going down
NOTE_SECS = 2  # as long as the note in Activity may take
OFF_TARGET = ("systemctl", "start", "--no-block", "poweroff.target")  # systemd stops everything in order
SYSTEMD_RUNS = "/run/systemd/system"  # there while systemd runs the machine (sd_booted)
CANNOT_WAIT = ("ups", "heat")  # why a power-off may go past updates that are being installed
LOCKS = (
    *("busctl", "--json=short", "call", "org.freedesktop.login1", "/org/freedesktop/login1"),
    *("org.freedesktop.login1.Manager", "ListInhibitors"),
)
APT = "APT"  # the name apt gives with its lock (apt-get, unattended-upgrades and Kiboto's own installs)


def in_container() -> bool:
    return os.path.exists(CONTAINER_MARK)


def commands(action: str) -> list[str]:
    """The commands that restart ("reboot") or switch off ("shutdown") the host, best first."""
    if action not in HOST_COMMANDS:
        raise ValueError("action is reboot or shutdown")
    found = [p for p in HOST_COMMANDS[action] if os.path.isfile(p) and os.access(p, os.X_OK)]
    if not in_container():
        found += [w for w in (shutil.which(n) for n in OWN_COMMANDS[action]) if w]
    return found


def can(action: str) -> dict[str, Any]:
    """Whether Kiboto can do it here, and if not, why (for the page, before anything is stopped)."""
    if test_mode():
        return {"ok": True, "how": "test", "why": ""}
    found = commands(action)
    if found:
        return {"ok": True, "how": found[0], "why": ""}
    name = "reboot" if action == "reboot" else "powerdown"
    if in_container():
        why = (
            f"Kiboto runs in a container and no host command is mounted. Mount the host's {name} command at "
            f"/host/{name}, or use the host's own menu."
        )
        text = {"msg_key": "srv.power_no_host_command", "params": {"name": name}}  # gitleaks:allow (a text key)
    else:
        why = "No restart or shut-down command was found on this system."
        text = {"msg_key": "srv.power_no_command", "params": {}}  # gitleaks:allow (a text key)
    # the sentence's key and values beside it, so the page shows it in the reader's language
    return {"ok": False, "how": "", "why": why, "text": text}


def run(action: str, cmds: list[str] | None = None) -> dict[str, Any]:
    """Runs the first command that answers (of cmds, or of commands(action)); {started, how, error}.
    Never the kernel's emergency keys. On a machine Kiboto runs the host door does it (ADR 0006),
    with its own list of commands."""
    if test_mode():
        logger.info("[Power] Test mode: %s not run", action)
        return {"started": True, "how": "test", "error": ""}
    from backend import door

    if action in HOST_COMMANDS and door.available():
        try:
            return dict(door.call("power.run", action=action))
        except door.DoorError as e:
            if str(e).startswith("the door did not finish"):  # it took the request: the machine is going down
                return {"started": True, "how": "door", "error": ""}
            return {"started": False, "how": "", "error": str(e)}
        except OSError:
            logger.debug("[Power] no door to ask; done here")
    return _run_here(action, cmds)


def _own_systemd() -> bool:
    """Kiboto runs the machine itself, with systemd, and its power-off is systemd's own."""
    host = [p for p in HOST_COMMANDS["shutdown"] if os.path.exists(p)]
    return not in_container() and not host and os.path.isdir(SYSTEMD_RUNS)


def updates_hold_it() -> bool:
    """Whether apt is what refuses a power-off now: it changes packages and holds systemd's lock for it.
    Read from the list systemd-logind keeps (anyone may read it), not from a refusal's sentence."""
    if not _own_systemd():
        return False
    try:
        res = _command(LOCKS)
        held = json.loads(res.stdout)["data"][0] if res.returncode == 0 else []
        return any(
            who == APT and uid == 0 and mode == "block" and "shutdown" in what.split(":")
            for what, who, _why, mode, uid, _pid in held
        )
    except (OSError, subprocess.TimeoutExpired, ValueError, LookupError, TypeError, AttributeError) as e:
        logger.warning("[Power] What holds the power-off could not be read: %s", e)
        return False


def switch_off_now(why: str, cmds: list[str] | None = None, told: Callable[[], Any] | None = None) -> dict[str, Any]:
    """The power-off for what cannot wait: a UPS battery nearly empty ("ups"), drives too hot ("heat").
    First the normal way, as run("shutdown"). Only when that is refused because updates are being
    installed, systemd's own power-off is started past them; `told` runs just before, so the reason is
    kept. {started, how, error}, and `cut_updates` when it came to that."""
    if why not in CANNOT_WAIT:
        raise ValueError("why is ups or heat")
    done = run("shutdown", cmds)
    if done["started"] or test_mode() or not _own_systemd():
        return done
    if not updates_hold_it():
        return run("shutdown", cmds)  # they may have ended meanwhile; anything else refuses it again
    logger.critical("[Power] Updates are being installed and cannot be waited for (%s): switching off past them", why)
    if told is not None:
        # beside this one: an error or a hang there may lose the note, never the power-off
        note = threading.Thread(target=told, name="power-note", daemon=True)
        note.start()
        note.join(NOTE_SECS)
    from backend import door

    if door.available():
        try:
            return dict(door.call("power.off_past_updates", why=why))
        except door.DoorLost:  # it took the request: the machine is going down
            return {"started": True, "how": "door", "error": "", "cut_updates": True}
        except door.DoorError as e:  # refused, or a door of the version before, which has no such operation
            logger.error("[Power] Not switched off past the updates: %s", e)
            return {"started": False, "how": "", "error": str(e)}
        except OSError:
            logger.debug("[Power] no door to ask; done here")
    return off_past_updates(why)


def off_past_updates(why: str) -> dict[str, Any]:
    """The root side of switch_off_now: one fixed command, and only while updates are what refuses the
    normal way (tried once more first, they may have just ended)."""
    if why not in CANNOT_WAIT:
        raise ValueError("why is ups or heat")
    if test_mode():
        return {"started": True, "how": "test", "error": ""}
    if not updates_hold_it():
        return _run_here("shutdown")
    how = " ".join(OFF_TARGET)
    logger.critical("[Power] Switching off while updates are being installed (%s): %s", why, how)
    try:
        res = _command(OFF_TARGET)
    except subprocess.TimeoutExpired:
        return {"started": True, "how": how, "error": "", "cut_updates": True}
    except OSError as e:
        return {"started": False, "how": "", "error": f"{how} could not be run ({e.strerror or e})"}
    if res.returncode == 0:
        return {"started": True, "how": how, "error": "", "cut_updates": True}
    logger.error("[Power] %s failed (exit %s): %s", how, res.returncode, (res.stderr or "").strip()[:200])
    return {"started": False, "how": "", "error": f"{how} failed (exit {res.returncode})"}


def _command(argv: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, timeout=WAIT_SECS)


def _run_here(action: str, cmds: list[str] | None = None) -> dict[str, Any]:
    error = ""
    for cmd in commands(action) if cmds is None else cmds:
        try:
            res = _command((cmd,))
        except subprocess.TimeoutExpired:
            logger.warning("[Power] %s is still running: the host is going down", cmd)
            return {"started": True, "how": cmd, "error": ""}
        except OSError as e:
            error = f"{cmd} could not be run ({e.strerror or e})"
            logger.error("[Power] %s", error)
            continue
        if res.returncode == 0:
            logger.critical("[Power] Host %s started with %s", action, cmd)
            return {"started": True, "how": cmd, "error": ""}
        error = f"{cmd} failed (exit {res.returncode})"
        logger.error("[Power] %s: %s", error, (res.stderr or "").strip()[:200])
    return {"started": False, "how": "", "error": error or can(action)["why"]}
