"""A desktop inside a light machine: "Add a desktop" and "Remove the desktop" (Machines), off until pressed.

On a running Debian or Ubuntu light machine, Add a desktop installs from the machine's OWN package
servers, inside the machine only: Xfce (a small set), TigerVNC's server and xrdp. Nothing is added to
this Kiboto. It makes (or uses) the user the person named, never root, sets that user's password
(xrdp signs in with it), and starts a screen (display :1) for that user behind a generated VNC password
that Kiboto keeps sealed (secret_box) and never shows: Kiboto's Screen proxy (lxc_screen) answers the
screen's password itself, so the browser never has it. The screen takes no connection from the network:
it listens on a local socket in the machine's own disk (SCREEN_SOCKET), which Kiboto opens from this
side, and on the machine's own loopback (VNC_PORT); other devices at home never reach it. Remote Desktop
apps on the home network reach xrdp (port RDP_PORT) on a machine joined to the home network; a machine on
the private network is reached only through Screen.

Each step runs as root inside the machine (lxc-attach, in the host door's lxc.desktop on Kiboto OS;
Kiboto itself in Companion) from a FIXED list of programs and arguments: the user name is checked
(USER) and passed as one argument, never through a shell; passwords go only on standard input, never
in arguments, the environment, logs or errors. Remove the desktop stops both services, uninstalls the
packages and the screen's files, and keeps the user and their files.

A desktop added before the screen moved to its socket (its note has no "screen": SCREEN_FORM) is renewed
once, with no one asked: at Kiboto's start (main.autostart_vms) for a running machine, at the machine's
next start or restart from Machines (api/containers), or when Screen opens it. Renewing rewrites the
screen's service and restarts it (renew step).
"""

from __future__ import annotations

import re
import secrets
import string
import threading
import time
from typing import Any

from backend import door
from backend.config import logger
from backend.services import lxc_disks, lxc_host, lxc_machines, lxc_rules
from backend.services.lxc_rules import Refused

DISTROS = lxc_machines.DESKTOP_DISTROS
MIRRORS = {"debian": "deb.debian.org", "ubuntu": "archive.ubuntu.com"}
PACKAGES = (
    "xfce4",
    "xfce4-terminal",
    "dbus-x11",
    "tigervnc-standalone-server",
    "tigervnc-tools",
    "xrdp",
    "xorgxrdp",
)
NEED_KB = 1536 * 1024  # 1.5 GB free inside the machine
VNC_DISPLAY = ":1"
VNC_PORT = 5901  # inside the machine only (its loopback)
SCREEN_STATE = "kiboto-screen"  # the service's StateDirectory: /var/lib/kiboto-screen, made by the guest's systemd
SCREEN_SOCKET = f"/var/lib/{SCREEN_STATE}/vnc"  # where Kiboto reaches the screen, from this side, through its disk
SCREEN_FORM = 2  # the note's "screen" once the desktop's service listens there (1: on the network, before it)
RENEW_TRIES = 6
RENEW_WAIT = 20.0  # seconds between tries: a machine that just started may not run its services yet
RDP_PORT = 3389
UNIT = "kiboto-desktop.service"
UNIT_PATH = "/etc/systemd/system/kiboto-desktop.service"
# TigerVNC 1.14+ (Debian 13) keeps its files here and refuses to start while an old ~/.vnc can't be moved
# there; 1.13 (Ubuntu 24.04) takes the password from here too (-PasswordFile)
VNC_DIR = ".config/tigervnc"
OLD_VNC_PASSWD = ".vnc/passwd"
USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
HOME = re.compile(r"/[A-Za-z0-9._/-]{1,200}")
SYSTEM_USERS = frozenset({"root", "daemon", "bin", "sys", "sync", "nobody", "xrdp", "messagebus", "systemd-network"})
FIRST_PERSON_UID = 1000
PASSWORD_MAX = 128
VNC_PASSWORD_LEN = 8  # the VNC password's own limit
ADD_STEPS = ("check", "lists", "install", "user", "screen", "start")
REMOVE_STEPS = ("stop", "purge")
STEPS = (*ADD_STEPS, *REMOVE_STEPS, "renew")
CODES = ("no_network", "disk", "distro", "not_running", "user", "failed")
PATH_ENV = "PATH=/usr/sbin:/usr/bin:/sbin:/bin"
TIMEOUTS = {"check": 60, "lists": 600, "install": 2400, "user": 60, "screen": 60, "start": 120, "stop": 120}
TIMEOUTS["renew"] = 120
TIMEOUTS["purge"] = 1200


class DesktopError(RuntimeError):
    """A step that failed, said as `<code>: words` (the code survives the door: the page words it)."""

    def __init__(self, code: str, words: str) -> None:
        super().__init__(f"{code}: {words}")
        self.code = code


def code_of(err: BaseException) -> str:
    code = str(err).split(":", 1)[0].strip()
    return code if code in CODES else "failed"


def words_of(err: BaseException) -> str:
    text = str(err)
    code, sep, rest = text.partition(": ")
    return rest if sep and code in CODES else text


# --- root's side (the host door's lxc.desktop on Kiboto OS; Kiboto itself in Companion) -----------------


def _attach(name: str, argv: list[str], timeout: float, data: bytes | None = None) -> tuple[int, str]:
    """One fixed program inside the machine as its root, with a clean environment; its exit code and the last of
    what it printed. `data` goes on its standard input (the only way a password reaches it)."""
    from backend import proc

    cmd = [
        "lxc-attach",
        "-P",
        lxc_host.lxcpath(),
        "-n",
        name,
        "--clear-env",
        "--set-var",
        PATH_ENV,
        "--set-var",
        "DEBIAN_FRONTEND=noninteractive",
        "--set-var",
        "LANG=C.UTF-8",
        "--set-var",
        "HOME=/root",
        "--",
        *argv,
    ]
    done = proc.run_bounded(cmd, timeout=timeout, input=data or b"", capture_output=True)
    text = ((done.stdout or b"") + (done.stderr or b"")).decode("utf-8", "replace").strip()
    return done.returncode, text[-2000:]


def _must(name: str, argv: list[str], step: str, data: bytes | None = None) -> str:
    rc, text = _attach(name, argv, TIMEOUTS[step], data)
    if rc != 0:
        if step in ("lists", "install") and _offline(text):
            raise DesktopError("no_network", f"{name} could not reach its package servers.")
        # what the program said goes to the log only for steps that never see a password
        if data is None:
            logger.warning("[Light machines] %s: %s failed: %s", name, argv[0], text[-300:])
        if rc == TIMED_OUT:
            raise DesktopError("failed", f"{argv[0]} inside {name} took too long and was stopped.")
        if argv[0] == "apt-get":
            raise _apt_error(name, text, rc)
        raise DesktopError("failed", f"{argv[0]} failed inside {name} (exit {rc}).")
    return text


def _offline(text: str) -> bool:
    low = text.lower()
    return any(w in low for w in ("temporary failure resolving", "could not resolve", "network is unreachable"))


TIMED_OUT = 124  # proc.run_bounded's exit code for a program stopped at its time limit
PACKAGE = r"([a-z0-9][a-z0-9+.:~-]{0,99})"  # a Debian package name as apt and dpkg print it
APT_SAYS = (
    (re.compile(r"Could not get lock|Unable to acquire the dpkg frontend lock|is another process using it"), "lock"),
    (re.compile(r"You don't have enough free space|No space left on device"), "space"),
    (re.compile(r"dpkg: error processing package " + PACKAGE + r" \(--configure\)"), "setup"),
    (re.compile(r"dpkg: error processing archive \S*?/" + PACKAGE + r"_[^/\s]*\.deb"), "unpack"),
    (re.compile(r"Unable to locate package " + PACKAGE), "missing"),
    (re.compile(r"dpkg was interrupted"), "interrupted"),
)


def _apt_error(name: str, text: str, rc: int) -> DesktopError:
    """What stopped apt-get inside the machine, in plain words (its last lines go to the log only)."""
    for pattern, why in APT_SAYS:
        found = pattern.search(text)
        if not found:
            continue
        pkg = found.group(1) if found.groups() else ""
        if why == "space":
            return DesktopError("disk", f"{name} ran out of space while installing.")
        words = {
            "lock": f"Another program is installing software inside {name}. Try again when it has finished.",
            "setup": f"The package {pkg} could not be set up inside {name}.",
            "unpack": f"The package {pkg} could not be unpacked inside {name}.",
            "missing": f"The package servers of {name} don't offer {pkg}.",
            "interrupted": f"An earlier install inside {name} was interrupted. Run dpkg --configure -a in its "
            "terminal, then try again.",
        }[why]
        return DesktopError("failed", words)
    return DesktopError("failed", f"Installing software inside {name} stopped (apt-get exit {rc}).")


def _machine(name: str) -> dict[str, Any]:
    rec = lxc_host.read_record(lxc_rules.check_name(name))
    if not rec:
        raise LookupError(f"There is no light machine named {name}.")
    distro = str((rec.get("spec") or {}).get("distro") or "")
    if distro not in DISTROS:
        raise DesktopError("distro", "Only Debian and Ubuntu light machines can have a desktop.")
    if lxc_host.state_of(name) != "running":
        raise DesktopError("not_running", f"Start {name} first.")
    return rec


def _home(name: str, user: str) -> str:
    rc, text = _attach(name, ["getent", "passwd", user], 30)
    fields = text.splitlines()[0].split(":") if rc == 0 and text else []
    if len(fields) < 7 or fields[0] != user:
        raise DesktopError("user", f"There is no user {user} inside {name}.")
    uid, home = fields[2], fields[5]
    if not uid.isdecimal() or int(uid) < FIRST_PERSON_UID:
        raise DesktopError("user", f"{user} is a system account inside {name}. Name a person's account.")
    if not HOME.fullmatch(home) or ".." in home.split("/"):
        raise DesktopError("user", f"{user}'s home folder inside {name} can't be used.")
    return home


def check_user(user: str) -> str:
    user = str(user or "")
    if not USER.fullmatch(user) or user in SYSTEM_USERS:
        raise Refused("Name a user with small letters, digits, - and _ (not root).")
    return user


def check_password(password: str, *, required: bool) -> str:
    password = str(password or "")
    if required and not password:
        raise Refused("Give the new user a password.")
    if len(password) > PASSWORD_MAX or any(c in password for c in "\n\r\0"):
        raise Refused("That password can't be used.")
    return password


def unit_text(user: str, home: str) -> str:
    """The screen's service inside the machine: TigerVNC's own server for the user, display :1, its sealed password.
    It listens only on SCREEN_SOCKET (in a folder the guest's systemd makes for the user at each start; a socket a
    crash left behind is removed first) and on the machine's own loopback, never on its network."""
    return (
        "[Unit]\n"
        "Description=Screen for Kiboto (TigerVNC, display :1)\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"User={user}\n"
        f"WorkingDirectory={home}\n"
        f"Environment=HOME={home}\n"
        f"StateDirectory={SCREEN_STATE}\n"
        "StateDirectoryMode=0755\n"
        f"ExecStartPre=-/usr/bin/tigervncserver -kill {VNC_DISPLAY}\n"
        f"ExecStartPre=-/usr/bin/rm -f {SCREEN_SOCKET}\n"
        f"ExecStart=/usr/bin/tigervncserver {VNC_DISPLAY} -fg -localhost yes -rfbunixpath {SCREEN_SOCKET} "
        "-rfbunixmode 0666 -SecurityTypes VncAuth "
        f"-PasswordFile {home}/{VNC_DIR}/passwd -geometry 1600x900 -depth 24 -xstartup /usr/bin/startxfce4\n"
        "Restart=on-failure\n"
        "RestartSec=5\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def step_here(name: str, step: str, user: str, secret: str) -> dict[str, Any]:
    """One step of adding or removing the desktop, as root, inside the machine. `secret` is the user's password for
    "user", the screen's for "screen" and "renew", else empty."""
    if step not in STEPS:
        raise Refused("That is not a desktop step.")
    rec = _machine(name)
    user = check_user(user)
    distro = str(rec["spec"]["distro"])
    if step == "check":
        _tidy_acls(name, rec)
        rc, text = _attach(name, ["df", "-Pk", "/"], TIMEOUTS[step])
        rows = text.splitlines()
        free = rows[-1].split()[3] if rc == 0 and len(rows) >= 2 and len(rows[-1].split()) >= 4 else ""
        if free.isdecimal() and int(free) < NEED_KB:
            raise DesktopError("disk", f"{name} has {int(free) // 1024} MB free inside; 1.5 GB is needed.")
        rc, _text = _attach(name, ["getent", "hosts", MIRRORS[distro]], TIMEOUTS[step])
        if rc != 0:
            raise DesktopError("no_network", f"{name} could not reach its package servers.")
    elif step == "lists":
        _must(name, ["apt-get", "update"], step)
    elif step == "install":
        _must(name, ["apt-get", "install", "-y", "--no-install-recommends", *PACKAGES], step)
    elif step == "user":
        _user_here(name, user, check_password(secret, required=False))
    elif step == "screen":
        _screen_here(name, user, secret)
    elif step == "start":
        _must(name, ["systemctl", "daemon-reload"], step)
        _must(name, ["systemctl", "enable", UNIT], step)
        _must(name, ["systemctl", "restart", UNIT], step)  # a service that ran before runs as now written
        _attach(name, ["adduser", "xrdp", "ssl-cert"], 30)  # Debian's advice for xrdp's key; already there is fine
        _must(name, ["systemctl", "enable", "xrdp"], step)
        _must(name, ["systemctl", "restart", "xrdp"], step)
    elif step == "renew":  # the screen's service as now written (on its socket), its password unchanged
        _screen_here(name, user, secret)
        _must(name, ["systemctl", "daemon-reload"], step)
        _must(name, ["systemctl", "restart", UNIT], step)
    elif step == "stop":
        for argv in (["systemctl", "disable", "--now", UNIT], ["systemctl", "disable", "--now", "xrdp"]):
            _attach(name, argv, TIMEOUTS[step])  # one that was never there is fine
        _attach(name, ["rm", "-f", UNIT_PATH], 30)
        _attach(name, ["rm", "-rf", f"/var/lib/{SCREEN_STATE}"], 30)
        _attach(name, ["systemctl", "daemon-reload"], 60)
    else:  # purge
        _must(name, ["apt-get", "purge", "-y", *PACKAGES], step)
        _must(name, ["apt-get", "autoremove", "-y"], step)
        rc, _text = _attach(name, ["id", "-u", "--", user], 30)
        if rc == 0:
            home = _home(name, user)
            _attach(
                name,
                ["runuser", "-u", user, "--", "rm", "-f", f"{home}/{VNC_DIR}/passwd", f"{home}/{OLD_VNC_PASSWD}"],
                30,
            )
    return {"step": step}


def _tidy_acls(name: str, rec: dict[str, Any]) -> None:
    """A disk made before its pool's handed-down access lists were left out loses them first (lxc_disks.tidy_acls):
    with them, package scripts that copy a file with its permissions fail inside the machine."""
    try:
        lxc_disks.tidy_acls(rec)
    except (OSError, ValueError, LookupError) as e:
        logger.warning("[Light machines] %s: access lists not tidied: %s", name, e)


def _user_here(name: str, user: str, password: str) -> None:
    rc, _text = _attach(name, ["id", "-u", "--", user], 30)
    if rc != 0:
        if not password:
            raise DesktopError("user", f"There is no user {user} inside {name}: give a password to make one.")
        _must(name, ["useradd", "-m", "-s", "/bin/bash", "--", user], "user")
    _home(name, user)  # a person's account, never a system one
    if password:
        rc, _text = _attach(name, ["chpasswd"], TIMEOUTS["user"], f"{user}:{password}\n".encode())
        if rc != 0:
            raise DesktopError("user", f"The password of {user} could not be set inside {name}.")


def _screen_here(name: str, user: str, vnc: str) -> None:
    if len(vnc) != VNC_PASSWORD_LEN or not vnc.isalnum():
        raise Refused("That screen password can't be used.")
    home = _home(name, user)
    rc, sealed = _attach_bytes(name, ["vncpasswd", "-f"], f"{vnc}\n".encode())
    if rc != 0 or len(sealed) < 8:
        raise DesktopError("failed", f"The screen's password could not be made inside {name}.")
    as_user = ["runuser", "-u", user, "--"]
    _must(name, [*as_user, "mkdir", "-p", "-m", "700", f"{home}/{VNC_DIR}"], "screen")
    rc, _text = _attach(name, [*as_user, "tee", f"{home}/{VNC_DIR}/passwd"], 60, sealed)
    if rc != 0:
        raise DesktopError("failed", f"The screen's password could not be kept inside {name}.")
    _must(name, [*as_user, "chmod", "600", f"{home}/{VNC_DIR}/passwd"], "screen")
    rc, _text = _attach(name, ["tee", UNIT_PATH], 60, unit_text(user, home).encode())
    if rc != 0:
        raise DesktopError("failed", f"The screen's service could not be written inside {name}.")


def _attach_bytes(name: str, argv: list[str], data: bytes) -> tuple[int, bytes]:
    """As _attach, for a program whose output is bytes (vncpasswd -f): only its standard output."""
    from backend import proc

    cmd = ["lxc-attach", "-P", lxc_host.lxcpath(), "-n", name, "--clear-env", "--set-var", PATH_ENV, "--", *argv]
    done = proc.run_bounded(cmd, timeout=60, input=data, capture_output=True)
    return done.returncode, bytes(done.stdout or b"")


# --- the web side: the job, Kiboto's own note ------------------------------------------------------------


def new_screen_password() -> str:
    chars = string.ascii_letters + string.digits
    return "".join(secrets.choice(chars) for _ in range(VNC_PASSWORD_LEN))


def _step(name: str, step: str, user: str, secret: str) -> None:
    try:
        door.via("lxc.desktop", step_here, name=name, step=step, user=user, secret=secret)
    except door.DoorError as e:
        raise RuntimeError(str(e)) from None


def _busy(name: str) -> None:
    state = str((lxc_machines.desktop_note(name) or {}).get("state") or "")
    if state in ("adding", "removing"):
        raise Refused(f"The desktop of {name} is being changed. Wait for it to finish.")


def _ready(name: str) -> dict[str, Any]:
    row = lxc_machines.one(lxc_rules.check_name(name))
    if row.get("distro") not in DISTROS:
        raise Refused("Only Debian and Ubuntu light machines can have a desktop.")
    if row.get("state") != "running":
        raise Refused(f"Start {name} first.")
    return row


def start_add(name: str, user: str, password: str, owner: str) -> str:
    """Starts adding the desktop (a job); its id."""
    from backend import secret_box

    user = check_user(user)
    password = check_password(password, required=False)
    _ready(name)
    _busy(name)
    screen = new_screen_password()
    lxc_machines.note_desktop(
        name,
        {
            "state": "adding",
            "user": user,
            "vnc": secret_box.seal(screen),
            "screen": SCREEN_FORM,
            "step": 0,
            "code": "",
            "error": "",
        },
    )
    secrets_for = {"user": password, "screen": screen}
    return _run(name, user, ADD_STEPS, secrets_for, owner, adding=True)


def start_remove(name: str, owner: str) -> str:
    _ready(name)
    _busy(name)
    note = lxc_machines.desktop_note(name) or {}
    user = check_user(str(note.get("user") or ""))
    lxc_machines.note_desktop(name, {**note, "state": "removing", "step": 0, "code": "", "error": ""})
    return _run(name, user, REMOVE_STEPS, {}, owner, adding=False)


def _run(name: str, user: str, steps: tuple[str, ...], given: dict[str, str], owner: str, *, adding: bool) -> str:
    from backend.services.jobs import job_manager

    kind = "light_desktop_add" if adding else "light_desktop_remove"
    title = f"Adding a desktop to {name}" if adding else f"Removing the desktop from {name}"
    job = job_manager.register(kind, title, owner=owner, title_id=f"jobs.t.{kind}", title_params={"name": name})

    def work() -> None:
        try:
            for i, step in enumerate(steps):
                note = lxc_machines.desktop_note(name) or {}
                lxc_machines.note_desktop(name, {**note, "step": i + 1})
                job_manager.update(job.id, percent=round(100 * i / len(steps), 1), detail=step)
                _step(name, step, user, given.get(step, ""))
        except (OSError, ValueError, RuntimeError, LookupError) as e:
            note = lxc_machines.desktop_note(name) or {}
            code, words = code_of(e), words_of(e)
            logger.warning("[Light machines] %s: the desktop was not %s: %s", name, "added" if adding else "removed", e)
            lxc_machines.note_desktop(
                name,
                {**note, "state": "failed", "was": "add" if adding else "remove", "code": code, "error": words[:300]},
            )
            job_manager.finish(job.id, "error", error=words[:300])
            return
        if adding:
            note = lxc_machines.desktop_note(name) or {}
            lxc_machines.note_desktop(name, {**note, "state": "on", "step": len(steps), "code": "", "error": ""})
        else:
            lxc_machines.note_desktop(name, None)
        job_manager.finish(job.id, "done")

    threading.Thread(target=work, name=f"LxcDesktop-{name}", daemon=True).start()
    return job.id


def screen_password(name: str) -> str:
    """The screen's password, unsealed for the proxy only ("" when the machine has no desktop)."""
    from backend import secret_box

    note = lxc_machines.desktop_note(name) or {}
    sealed = str(note.get("vnc") or "")
    if note.get("state") != "on" or not sealed:
        return ""
    try:
        return secret_box.unseal(sealed)
    except secret_box.SecretBoxError:
        return ""


# --- renewing a desktop added before the screen moved to its socket ----------------------------------------

_renewing: set[str] = set()
_renew_lock = threading.Lock()


def needs_renew(name: str) -> bool:
    note = lxc_machines.desktop_note(name) or {}
    return note.get("state") == "on" and note.get("screen") != SCREEN_FORM and bool(note.get("vnc"))


def renew(name: str, tries: int = RENEW_TRIES, wait: float = RENEW_WAIT) -> bool:
    """Rewrites an older desktop's screen service so that it listens only where Kiboto reaches it, and restarts it
    (its desktop session starts again, once). Tries again while the machine is still starting. True when done."""
    from backend import secret_box

    with _renew_lock:
        if name in _renewing or not needs_renew(name):
            return False
        _renewing.add(name)
    try:
        for attempt in range(tries):
            note = lxc_machines.desktop_note(name) or {}
            if note.get("state") != "on" or note.get("screen") == SCREEN_FORM:
                return False  # removed, or being changed, meanwhile
            try:
                screen = secret_box.unseal(str(note.get("vnc") or ""))
                _step(name, "renew", check_user(str(note.get("user") or "")), screen)
            except secret_box.SecretBoxError:
                logger.warning("[Light machines] %s: the screen's password could not be read; Screen stays off", name)
                return False
            except (OSError, ValueError, RuntimeError, LookupError) as e:
                logger.info("[Light machines] %s: the screen was not renewed (try %d): %s", name, attempt + 1, e)
                if attempt + 1 < tries:
                    time.sleep(wait)
                continue
            latest = lxc_machines.desktop_note(name) or {}
            if latest.get("state") == "on":
                lxc_machines.note_desktop(name, {**latest, "screen": SCREEN_FORM})
            logger.info("[Light machines] %s: the screen now takes only Kiboto's own connection", name)
            return True
        logger.warning("[Light machines] %s: the screen was not renewed; it is tried again at the next start", name)
        return False
    finally:
        with _renew_lock:
            _renewing.discard(name)


def renew_later(name: str) -> None:
    """renew() in the background when the desktop needs it; nothing otherwise."""
    if needs_renew(name):
        threading.Thread(target=renew, args=(name,), name=f"LxcScreen-{name}", daemon=True).start()


def renew_running() -> None:
    """Every running light machine whose desktop needs renewing, one after another."""
    try:
        rows = lxc_machines.containers()
    except (OSError, ValueError, RuntimeError, LookupError) as e:
        logger.info("[Light machines] Older desktops were not looked at: %s", e)
        return
    for row in rows:
        if row.get("state") == "running" and needs_renew(str(row.get("name") or "")):
            renew(str(row["name"]))


def renew_all() -> None:
    """At Kiboto's start (light machines on): renew_running in the background."""
    try:
        lxc_machines.usable()
    except lxc_machines.Unavailable:
        return
    threading.Thread(target=renew_running, name="LxcScreenRenew", daemon=True).start()
