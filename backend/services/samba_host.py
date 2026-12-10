"""Samba as a service of the machine itself.

On Unraid and other hosts the host serves the files; on a Docker host Kiboto drives a Samba
container. On a machine set up for Kiboto (runtime.managed_host) the machine's own smbd serves them
and Kiboto drives it directly: /etc/samba/smb.conf says only "read Kiboto's settings", the accounts
are the machine's own users with the numbers Kiboto gave each person, and a change is applied by
reloading, closing the shared folders that changed and ending blocked addresses' connections.

`run` is the command runner; tests hand in their own."""

import contextlib
import grp
import os
import pwd
import re
import shutil
import stat
import subprocess
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from backend import door, runtime
from backend.config import logger
from backend.settings import test_mode

ETC_CONF = "/etc/samba/smb.conf"
# Kiboto's own folder for the logs smbd writes for it: root's, entered by the web process's group
# (on Kiboto OS the web process runs as the user kiboto, and Samba's own folder is root:adm 0750).
# smbd makes its files there itself, 0644, again each time it starts a new one at "max log size".
LOG_DIR = "/var/log/kiboto"
LOG_GROUP = "kiboto"  # web_user.USER
AUTH_LOG = f"{LOG_DIR}/samba-auth.json"  # failed sign-ins, read by services/smb_signins.py
# changes on the shares whose changes are recorded (full_audit), read by services/smb_audit.py
FILES_LOG = f"{LOG_DIR}/samba-files.log"
# where 2.1.2 and before had smbd write them: Samba's own folder, which the web process can't enter
OLD_LOGS = ("/var/log/samba/kiboto-auth.json", "/var/log/samba/kiboto-files.log")
# "include", not "config file": with the latter Samba's own tools kept the default "private dir"
# while smbd took Kiboto's, so a password was stored where the server did not look.
# The include is root's own copy (samba_trusted), rebuilt from Kiboto's settings at each reload: the
# settings file itself is in the web process's data folder, and smbd runs as root.
POINTER = (
    "# Written by Kiboto. This machine's file server reads Kiboto's settings; change shared folders\n"
    "# in Kiboto. Debian's own file is kept beside this one as smb.conf.debian.\n"
    "[global]\n   include = {conf}\n"
)
Run = Callable[..., tuple[int, str, str]]
# what useradd, userdel and smbpasswd take as an account name. Kiboto's own usernames may start with
# a dash, which these tools read as an option: such a person gets no account of the machine.
ACCOUNT = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")


def _account_ok(name: str) -> bool:
    if ACCOUNT.fullmatch((name or "").lower()):
        return True
    logger.warning("[Samba] %r can't be an account of this machine, so it gets none", name)
    return False


def active() -> bool:
    return runtime.managed_host()


def run(cmd: list[str], feed: str | None = None, timeout: float = 20) -> tuple[int, str, str]:
    try:
        res = subprocess.run(cmd, input=feed, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]} did not answer"
    return res.returncode, res.stdout.strip(), res.stderr.strip()


_REAL_RUN = run


def _refuse(cmd: list[str], feed: str | None = None, timeout: float = 20) -> tuple[int, str, str]:
    return 1, "", "the test suite does not change this machine's accounts"


def _runner(do: "Run | None") -> "Run":
    """The tool runner to use. The test suite, run as root on a machine set up for Kiboto, made real
    system accounts through tests that make the host look managed: in test mode the real runner
    refuses unless a test passed or patched its own."""
    if do is not None:
        return do
    if run is _REAL_RUN and test_mode():
        return _refuse
    return run


def _through_door(op: str, here: Callable[..., Any], **args: Any) -> bool:
    """`op` in the host door where it runs (ADR 0006), else `here` in this process. A refusal there
    is said and answered False, as a failed run of the tool is."""
    try:
        return bool(door.via(op, here, **args))
    except (ValueError, RuntimeError) as e:
        logger.warning("[Samba] %s was refused: %s", op, e)
        return False


# Kiboto OS with the host door: smbd's accounts and secrets in a folder of root's alone, outside the
# data folder, where the web process could rename Samba's folder and put a list of accounts of its own
PRIVATE_DIR = "/var/lib/kiboto-samba/private"
PRIVATE_MAX = 64 * 1024 * 1024  # no file of Samba's private folder is anywhere near this


def private_dir(samba_dir: str) -> str:
    """Where smbd keeps its accounts: root's own folder once the host door moved them there, else
    beside Kiboto's settings (a machine without the door, or before the move)."""
    if door.inside() and os.path.isdir(PRIVATE_DIR):
        return PRIVATE_DIR
    return os.path.join(samba_dir, "private")


def global_lines(samba_dir: str) -> list[str]:
    """What the machine's smbd must be told that the container was given by its image: where the
    accounts are kept (private_dir)."""
    return [
        f"   private dir = {private_dir(samba_dir)}",
        "   passdb backend = tdbsam",
        # failed sign-ins (level 2: failures only) as JSON lines, read by services/smb_signins.py;
        # full_audit's lines (only shares with the module write any) to their own file, smb_audit.py
        f"   log level = 0 auth_json_audit:2@{AUTH_LOG} full_audit:1@{FILES_LOG}",
    ]


def ensure_log_dir(path: str = LOG_DIR) -> bool:
    """Kiboto's log folder, root's and entered by the web process's group (0750), before smbd is
    told to write there: smbd does not make a log file's folder. Root only (the door, or a machine
    without one); a link or a file in its place is taken away, never followed. True when the
    folder is as it should be."""
    if path == LOG_DIR and test_mode():
        return False  # the test suite does not change this machine's folders
    try:
        with contextlib.suppress(FileNotFoundError):  # nothing there yet: made below
            if not stat.S_ISDIR(os.lstat(path).st_mode):
                os.unlink(path)
        os.makedirs(path, mode=0o750, exist_ok=True)
        try:
            gid = grp.getgrnam(LOG_GROUP).gr_gid
        except KeyError:  # no web user yet: root's alone, which the web process then still is
            gid = 0
        os.lchown(path, 0, gid)
        os.chmod(path, 0o750)
        return True
    except OSError as e:
        logger.warning("[Samba] Kiboto's log folder %s could not be made: %s", path, e)
        return False


def move_logs_once(conf: str, etc_conf: str = ETC_CONF, do: "Run | None" = None, log_dir: str = LOG_DIR) -> bool:
    """The door, at its start: Kiboto's log folder; and where smbd still writes failed sign-ins and
    recorded changes into Samba's own folder (2.1.2 and before), its settings are written again and
    it is told to read them (nobody is disconnected), so the web process can read both files. True
    when the settings were moved."""
    ensure_log_dir(log_dir)
    from backend.services import samba_trusted

    trusted = os.path.join(os.path.dirname(etc_conf), os.path.basename(samba_trusted.TRUSTED_CONF))
    try:
        with open(trusted, encoding="utf-8") as f:
            have = f.read()
    except FileNotFoundError:
        return False
    if not any(old in have for old in OLD_LOGS):
        return False
    point_samba_here(conf, etc_conf, door_ok=False)
    told = _runner(do)(["smbcontrol", "all", "reload-config"])[0] == 0
    logger.warning("[Samba] The file server writes its logs for Kiboto to %s from now on", log_dir)
    return told


def move_private_once(samba_dir: str, do: "Run | None" = None) -> bool:
    """The door, at its start on Kiboto OS: Samba's private folder (its accounts and secrets) moves
    once out of the data folder into PRIVATE_DIR, root's alone. Each plain file is copied from the
    folder opened without following a link (never a link, a pipe or a file with a second name);
    smbd is stopped meanwhile and told the new place. The folder in the data folder stays as it
    was, root's, for a version gone back to. True when the move was made now."""
    from backend.services.dir_fds import open_dir_nofollow

    if os.path.lexists(PRIVATE_DIR):
        return False
    os.makedirs(os.path.dirname(PRIVATE_DIR), mode=0o700, exist_ok=True)
    os.chmod(os.path.dirname(PRIVATE_DIR), 0o700)
    do = _runner(do)
    was = running(do)
    if was:
        do(["systemctl", "stop", "smbd"], timeout=60)
    stage = PRIVATE_DIR + ".new"
    if os.path.lexists(stage):
        shutil.rmtree(stage)  # an earlier start's, in root's own folder
    os.mkdir(stage, 0o700)
    try:
        src = open_dir_nofollow(os.sep, os.path.join(samba_dir, "private"))
    except OSError:
        src = -1  # no file server's accounts yet (or a link in their place): an empty folder
    try:
        copied = _copy_plain_files(src, stage) if src >= 0 else 0
    finally:
        if src >= 0:
            os.close(src)
    os.rename(stage, PRIVATE_DIR)
    logger.warning("[Samba] The file server's accounts (%d files) are kept in %s from now on", copied, PRIVATE_DIR)
    point_samba_here(os.path.join(samba_dir, "smb.conf"), door_ok=False)
    if was:
        do(["systemctl", "start", "smbd"], timeout=60)
    return True


def _copy_plain_files(src: int, dest: str) -> int:
    count = 0
    for name in os.listdir(src):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=src)
        except OSError:
            continue  # a link, a socket: smbd makes its own again
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > PRIVATE_MAX:
                continue
            out = os.open(os.path.join(dest, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(out, "wb") as f:
                while chunk := os.read(fd, 1 << 20):
                    f.write(chunk)
            count += 1
        finally:
            os.close(fd)
    return count


def _private_of(path: str) -> str:
    """The "private dir" the settings file at `path` names ("" when none, or no file)."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:  # none yet (or not readable): nothing to compare with
        return ""
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip().lower() == "private dir":
            return value.strip()
    return ""


SMBD_PID_FILE = "/run/samba/smbd.pid"


def _smbd_wrong_passdb(want_dir: str, pid_file: str = SMBD_PID_FILE, proc_root: str = "/proc") -> bool:
    """True when the running smbd holds a passdb.tdb open outside `want_dir` (for example Debian's
    stock /var/lib/samba/private/passdb.tdb after smb.conf switched to Kiboto's config): a reload
    never reopens passdb, so smbd must restart."""
    want = os.path.join(os.path.normpath(want_dir), "passdb.tdb")
    try:
        with open(pid_file, encoding="utf-8") as f:
            raw = f.read(32).strip()
        if not raw.isdigit():
            return False
        fd_dir = os.path.join(proc_root, str(int(raw)), "fd")
        names = os.listdir(fd_dir)
    except OSError:
        return False
    for name in names:
        try:
            target = os.readlink(os.path.join(fd_dir, name))
        except OSError:
            continue
        if (target.endswith("/passdb.tdb") or target.endswith("/passdb.tdb (deleted)")) and target != want:
            logger.warning("[Samba] smbd still holds %s open instead of %s; restarting", target, want)
            return True
    return False


def write_trusted(conf: str, trusted: str, lines: list[str]) -> bool:
    """Root's checked copy of the settings (samba_trusted.write). True when the private folder it
    names changed: smbd keeps the list of accounts it opened (its passdb) until it starts again, and
    a reload does not reopen it, so everyone's sign-in failed as an unknown user until a restart."""
    from backend.services import samba_trusted

    before = _private_of(trusted)
    samba_trusted.write(conf, trusted, lines)
    after = _private_of(trusted)
    if before and after != before:
        logger.warning("[Samba] The file server keeps its accounts in %s now (was %s)", after, before)
        return True
    return False


def point_samba_here(conf: str, etc_conf: str = ETC_CONF, door_ok: bool = True, do: "Run | None" = None) -> bool:
    """Makes /etc/samba/smb.conf read Kiboto's settings. True when the file was written. Through
    the host door where it runs; the door points it at its own copy of Kiboto's settings path.
    A running smbd starts again when the place of its accounts changed (write_trusted)."""
    if door_ok and etc_conf == ETC_CONF and door.available():
        return _through_door("samba.point_here", lambda: point_samba_here(conf, etc_conf, door_ok=False))
    from backend.services import samba_trusted

    trusted = os.path.join(os.path.dirname(etc_conf), os.path.basename(samba_trusted.TRUSTED_CONF))
    if etc_conf == ETC_CONF:
        ensure_log_dir()
    need_restart = write_trusted(conf, trusted, global_lines(os.path.dirname(conf)))
    if etc_conf == ETC_CONF and not need_restart and _smbd_wrong_passdb(private_dir(os.path.dirname(conf))):
        need_restart = True
    want = POINTER.format(conf=trusted)
    try:
        with open(etc_conf, encoding="utf-8") as f:
            have = f.read()
    except FileNotFoundError:
        have = None
    if have == want:
        if need_restart and running(do):
            _restart(_runner(do))
        return False
    os.makedirs(os.path.dirname(etc_conf), exist_ok=True)
    kept = etc_conf + ".debian"
    if have is not None and not os.path.exists(kept):
        os.replace(etc_conf, kept)
    with open(etc_conf, "w", encoding="utf-8") as f:
        f.write(want)
    if (need_restart or etc_conf == ETC_CONF) and running(do):
        _restart(_runner(do))
    return True


def _getent(key: str | int, do: Run) -> list[str]:
    """The machine's account `key` (a name or a number) as getent's seven fields; all empty for none."""
    code, line, _ = do(["getent", "passwd", str(key)])
    return (line.split(":") + [""] * 7)[:7] if code == 0 and ":" in line else [""] * 7


def _kibotos_account(key: str | int, uid: int, do: Run) -> bool:
    """Whether the machine's account `key` (a name or a number) is one Kiboto made with number `uid`,
    read from getent's line: in the record with that number and still with Kiboto's marker. False
    when it can't be told (the record can't be read): never a guess that removes an account."""
    from backend.services import machine_accounts

    fields = _getent(key, do)
    name = fields[0].strip().lower()
    entry = SimpleNamespace(pw_uid=int(fields[2]) if fields[2].isdigit() else -1, pw_gecos=fields[4])
    try:
        return bool(name) and _account_ok(name) and machine_accounts.kibotos(name, uid, lambda _n: entry)
    except RuntimeError as e:
        logger.warning("[Samba] %s", e)
        return False


_TOLD: set[tuple[str, str, int]] = set()  # (person, holder, number) already said, once per run


def _not_kibotos(name: str, want: int, holder: str) -> None:
    if (name, holder, want) in _TOLD:  # an add asks twice (the password, then the reload)
        return
    _TOLD.add((name, holder, want))
    logger.warning(
        "[Samba] %s gets no account on this machine: the account %s holds what their account needs (the "
        "name, or the number %d their files carry) and Kiboto did not make it. Remove or rename that "
        "account, and Kiboto makes theirs at the next change.",
        name,
        holder,
        want,
    )


def _clear_uid_holder(want: int, name: str, wanted_by_name: dict[str, int], do: Run) -> bool:
    """Whether the number `want` is free for `name`'s account: an account Kiboto made for someone
    else (in its record, with that number and its marker; one left from before a settings restore)
    is removed first. One made by hand is never removed, and the person then gets no account: their
    private folder's files carry this number (smb_accounts never gives one again), so another number
    would leave their files to the account that holds it and not to them. Said in plain words."""
    from backend.services.smb_accounts import FIRST_UID

    if not FIRST_UID <= want < 60000:
        return True
    code, line, _ = do(["getent", "passwd", str(want)])
    if code != 0 or ":" not in line:
        return True
    holder = line.split(":", 1)[0].strip().lower()
    if not holder or holder == name or wanted_by_name.get(holder) == want:
        return True
    if not _kibotos_account(want, want, do):
        _not_kibotos(name, want, holder)
        return False
    logger.info("[Samba] Removing stale Kiboto account %s holding UID %d before creating %s", holder, want, name)
    do(["smbpasswd", "-x", holder])
    return _userdel(holder, do)


def ensure_accounts(numbers: dict[str, int], do: Run | None = None) -> None:
    """Each person as a user of the machine, with the number Kiboto gave them and no sign-in of
    their own: made, or made again when an older one had another number. Frees colliding Kiboto-range
    UIDs (e.g. an account created before restoring a settings backup) before running useradd."""
    do = _runner(do)
    wanted = {name.lower(): want for name, want in numbers.items() if _account_ok(name)}
    to_create: list[tuple[str, int]] = []
    # First pass: remove any wanted account whose existing UID differs, freeing swapped/shifted UIDs.
    from backend.services.smb_accounts import FIRST_UID

    for name, want in wanted.items():
        code, have, _ = do(["id", "-u", name])
        if code == 0 and have.strip() == str(want):
            continue
        if code == 0:
            uid = int(have.strip()) if have.strip().isdigit() else None
            if (uid is not None and not FIRST_UID <= uid < 60000) or name in ("kibadmin", "kiboto", "root"):
                # one of the machine's own accounts (sshd, backup, kibadmin): never deleted for a
                # person of the same name (A10); that person has no account of the machine
                logger.warning("[Samba] %s is one of the machine's own accounts; the person keeps none", name)
                continue
            if uid is None or not _kibotos_account(name, uid, do):  # one made by hand with that name
                _not_kibotos(name, want, name)
                continue
            _userdel(name, do)
        to_create.append((name, want))
    from backend.services import machine_accounts

    for name, want in to_create:
        if not _clear_uid_holder(want, name, wanted, do):
            continue
        made = ["useradd", "-M", "-N", "-u", str(want), "-g", "users", "-s", "/usr/sbin/nologin"]
        code, _, err = do([*made, "-c", machine_accounts.MARK, name])
        if code != 0:
            logger.warning("[Samba] The account of %s could not be made: %s", name, err)
        else:
            machine_accounts.made(name, want)


def _userdel(name: str, do: Run) -> bool:
    """userdel, and out of the record of the accounts Kiboto made when it went."""
    if do(["userdel", name])[0] != 0:
        return False
    from backend.services import machine_accounts

    machine_accounts.removed(name)
    return True


def running(do: Run | None = None) -> bool:
    do = _runner(do)
    return do(["systemctl", "is-active", "--quiet", "smbd"])[0] == 0


def reload(changed: dict[str, Any] | None, numbers: dict[str, int], do: Run | None = None) -> bool:
    """Applies new settings. Samba gives reloaded settings to new connections only, so the shared
    folders whose section changed are closed and blocked addresses' connections ended; everyone
    else stays connected. A change it cannot tell apart (`changed` is None), a change to the private
    folders, or a server that is not running: the server starts again."""
    if do is None and door.available():
        return _through_door(
            "samba.reload", lambda changed, numbers: reload(changed, numbers, run), changed=changed, numbers=numbers
        )
    # in the door (do is None there: the operation passes only the change) or where the door sent it
    # back here: smbd reads root's checked copy, never the file itself, so the copy is written anew
    # from the settings now, through the same checks as point_here (samba_trusted), before smbd reads
    if do is run or (do is None and door.inside()):
        from backend.config import DATA_DIR
        from backend.services import samba_trusted

        samba_dir = os.path.join(DATA_DIR, "samba")  # samba_engine.SAMBA_DIR, which imports this module
        ensure_log_dir()
        conf = os.path.join(samba_dir, "smb.conf")
        if write_trusted(conf, samba_trusted.TRUSTED_CONF, global_lines(samba_dir)) or _smbd_wrong_passdb(
            private_dir(samba_dir)
        ):
            changed = None  # a reload keeps the old list of accounts open: the server starts again
    do = _runner(do)
    ensure_accounts(numbers, do)
    if changed is None or changed.get("homes") or not running(do):
        return _restart(do)
    if do(["smbcontrol", "all", "reload-config"])[0] != 0:
        return do(["systemctl", "restart", "smbd"], timeout=60)[0] == 0
    for share in changed.get("shares") or []:
        if not str(share).startswith("-"):
            do(["smbcontrol", "all", "close-share", share])
    for ip in changed.get("ips") or []:
        if not str(ip).startswith("-"):
            do(["smbcontrol", "all", "kill-client-ip", ip])
    return True


def _restart(do: Run) -> bool:
    code, _, err = do(["systemctl", "restart", "smbd"], timeout=60)
    if code != 0:
        logger.error("[Samba] The file server did not start: %s", err)
    return code == 0


def set_password(name: str, number: int, password: str, do: Run | None = None) -> bool:
    if do is None and door.available():
        here = lambda name, number, password: set_password(name, number, password, run)  # noqa: E731
        return _through_door("samba.set_password", here, name=name, number=int(number), password=password)
    do = _runner(do)
    if not _account_ok(name.lower()):
        return False
    ensure_accounts({name.lower(): number}, do)
    if not _kibotos_account(name.lower(), int(number), do):  # none, or one made by hand: no password on it
        logger.info("[Samba] No network password for %s: they have no account of Kiboto's on this machine", name)
        return False
    code, _, err = do(["smbpasswd", "-s", "-a", name], feed=f"{password}\n{password}\n")
    if code != 0:
        logger.warning("[Samba] The network password of %s was not set: %s", name, err)
    return code == 0


def remove(name: str, do: Run | None = None) -> bool:
    if do is None and door.available():
        return _through_door("samba.remove", lambda name: remove(name, run), name=name)
    do = _runner(do)
    if not _account_ok(name):
        return False
    account = name.lower()
    uid = _getent(account, do)[2]
    if not uid.isdigit():
        return True  # no account of the machine by that name: nothing of Kiboto's to remove
    if not _kibotos_account(account, int(uid), do):  # made by hand: never Kiboto's to remove
        logger.warning("[Samba] The account %s was not made by Kiboto, so it stays on the machine", account)
        return True
    ok = do(["smbpasswd", "-x", account])[0] == 0
    _userdel(account, do)
    return ok


MACHINES_OWN = ("root", "kiboto", "kibadmin")  # web_user.USER, ssh_admin.USER: never a person's account


def _a_persons_number(uid: int) -> bool:
    from backend.services.smb_accounts import FIRST_UID, LAST_UID

    return FIRST_UID <= uid < LAST_UID


def account_left(name: str, lookup: Callable[[str], Any] | None = None) -> bool:
    """Whether the machine still has the account Kiboto made for a person who was deleted: one by
    that name with a number in Kiboto's range and Kiboto's marker (read only, so the web process,
    which can't read root's record, can ask; an account made by hand is never "left")."""
    from backend.services import machine_accounts

    name = (name or "").lower()
    if not ACCOUNT.fullmatch(name) or name in MACHINES_OWN:
        return False
    try:
        entry = (lookup or pwd.getpwnam)(name)
    except KeyError:
        return False
    return _a_persons_number(entry.pw_uid) and str(entry.pw_gecos or "").split(",", 1)[0] == machine_accounts.MARK


def tidy_accounts_here(people: set[str], accounts: list[Any] | None = None, do: Run | None = None) -> list[str]:
    """Root, at the host door's start: an account Kiboto made for a person who is no longer in the
    accounts database (a deletion the root service missed: it was down, or stopped half-way) goes
    out of Samba and off the machine. Only an account in Kiboto's own record (machine_accounts)
    that still has that number and Kiboto's marker: one made by hand is never removed, even in the
    same range; one in the range that no person has and the record does not name is only logged.
    `people`: every username there is now; an empty set is refused. Returns the names removed."""
    from backend.services import machine_accounts

    if not people:
        raise ValueError("the list of people is empty")
    do = _runner(do)
    keep = {str(p).lower() for p in people}
    entries = pwd.getpwall() if accounts is None else accounts
    by_name = {str(e.pw_name): e for e in entries}
    machine_accounts.adopt_once_here(keep, do, entries)
    record = machine_accounts.listed()
    gone = []
    for name, uid in sorted(record.items()):
        if name in keep or name in MACHINES_OWN or not ACCOUNT.fullmatch(name):
            continue
        if name not in by_name:  # removed already (by hand, or before the record was told)
            machine_accounts.removed(name)
            continue
        if not machine_accounts.kibotos(name, uid, by_name.__getitem__):
            logger.warning("[Samba] %s is no longer the account Kiboto made; it is left as it is", name)
            machine_accounts.removed(name)
            continue
        do(["smbpasswd", "-x", name])  # their Samba entry, when there still is one
        if not _userdel(name, do):
            logger.warning("[Samba] The account of deleted person %s was not removed", name)
            continue
        gone.append(name)
    for name, e in by_name.items():
        if _a_persons_number(e.pw_uid) and name.lower() not in keep and name not in record and name not in gone:
            if name.lower() not in MACHINES_OWN:
                logger.warning(
                    "[Samba] %s has a number in Kiboto's range, no person and is not in Kiboto's record: left as it is",
                    name,
                )
    if gone:
        logger.warning("[Samba] %d deleted person(s)' machine accounts were removed: %s", len(gone), ", ".join(gone))
    return gone


def set_enabled(name: str, enabled: bool, do: Run | None = None) -> bool:
    if do is None and door.available():
        here = lambda name, enabled: set_enabled(name, enabled, run)  # noqa: E731
        return _through_door("samba.set_enabled", here, name=name, enabled=bool(enabled))
    do = _runner(do)
    if not _account_ok(name):
        return False
    uid = _getent(name.lower(), do)[2]
    if not uid.isdigit() or not _kibotos_account(name.lower(), int(uid), do):  # never one made by hand
        return False
    return do(["smbpasswd", "-e" if enabled else "-d", name])[0] == 0
