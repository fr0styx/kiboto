"""Help and repair (help_program.py): the half that has rights. It checks a password typed at the machine and does the
one thing asked for with it, in the same step: there is no "signed in", and nothing to use a second time.

It is a process of its own, begun before the first key is read, and it answers only the menu it came from, over a
pair of sockets nobody else can open. It keeps no password: what was typed goes to the check and nowhere else, not
into a log, a file, a command line or an environment.

Which passwords count: an administrator's of Kiboto, by root's own copy (admin_verifiers.py, never the accounts
database, which the web process can write), and root's of this machine. Five wrong ones in 15 minutes and it waits;
each is written down before it is checked, so pulling the plug gains nothing."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import socket
import stat
import struct
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

from backend.hardware.net import automatic
from backend.services import help_checks as checks

VERIFIERS = "/etc/kiboto/admin-verifiers.json"  # admin_verifiers.PATH, which needs Kiboto's settings
CHKPWD = "/usr/sbin/unix_chkpwd"  # PAM's own small program: is this root's password?
TRIES_FILE = "help-tries.json"
TRIES_DIRS = ("/var/lib/kiboto-door", "/run/kiboto-help")  # the second in memory, where the disk takes nothing
AUDIT = f"{checks.DATA}/door-audit.log"
TRIES, WAIT_SECS = 5, 900.0
MOST_ADMINS = 8
LONGEST = 1024
RIGHTS = checks.CAP_DAC_READ_SEARCH | checks.CAP_NET_ADMIN


# --- the password --------------------------------------------------------------------------------
def tries(now: float) -> list[float]:
    """When a password was tried that was not right, in the last 15 minutes. One that lies ahead of the clock, which
    was set back, counts as tried now: that frees none, and holds none for longer than 15 minutes."""
    kept: Counter[float] = Counter()
    for folder in TRIES_DIRS:
        said = checks.noted(os.path.join(folder, TRIES_FILE)).get("at")
        kept |= Counter(float(t) for t in said if isinstance(t, (int, float))) if isinstance(said, list) else Counter()
    at = sorted(t for t in kept.elements() if now - t < WAIT_SECS)
    if at and at[-1] > now:
        at = [min(t, now) for t in at]
        with contextlib.suppress(OSError):  # then the next question counts them from then
            _keep_tries(at)
    return at


def _keep_tries(at: list[float]) -> None:
    """In both places, so that a disk that takes nothing more does not lose them; one of them has to work."""
    kept = 0
    for folder in TRIES_DIRS:
        path = os.path.join(folder, TRIES_FILE)
        try:
            with open(os.open(f"{path}.new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump({"at": at}, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f"{path}.new", path)
            kept += 1
        except OSError:
            continue
    if not kept:
        raise OSError("the tries could not be written down")


def _roots(password: str) -> bool:
    """Whether it is root's, asked of PAM's program with the password on its input. An empty or locked one never is,
    nor one that has expired or has to be changed first: that is its second question."""
    for asked, said in (("nonull", password.encode() + b"\0"), ("chkexpiry", b"")):
        done = subprocess.run(
            [CHKPWD, "root", asked],
            input=said,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
        )
        if done.returncode != 0:
            return False
    return True


def whose(password: str) -> str:
    """Whose password it is: an administrator's name, "root", or "" for nobody's."""
    if not password or "\0" in password:
        return ""
    from backend.passwords import verify_password

    admins = checks.noted(VERIFIERS).get("admins")
    for one in list(admins.values())[:MOST_ADMINS] if isinstance(admins, dict) else []:
        if isinstance(one, dict) and verify_password(password, str(one.get("hash") or "")):
            return str(one.get("username") or "an administrator")
    try:
        return "root" if _roots(password) else ""
    except (OSError, subprocess.SubprocessError):
        return ""


# --- what is written down ------------------------------------------------------------------------
def record(what: str, who: str, outcome: str) -> None:
    """One line in the journal and in the root service's own log: what was asked for, by whom, and what came of it."""
    who = "".join(c for c in who if c.isprintable())[:64]
    print(f"{what}: {outcome}" + (f", with the password of {who}" if who else ""), file=sys.stderr, flush=True)
    line = {"at": round(time.time()), "uid": 0, "op": f"help.{what}", "outcome": outcome, "why": who}
    try:
        fd = os.open(AUDIT, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return  # the journal has it
    try:
        found = os.fstat(fd)
        if stat.S_ISREG(found.st_mode) and found.st_uid == os.geteuid() and found.st_nlink == 1:
            os.write(fd, json.dumps(line).encode() + b"\n")
    except OSError:
        return
    finally:
        os.close(fd)


# --- the network ---------------------------------------------------------------------------------
def _managed() -> Any:
    """managed.py. It loads Kiboto's settings, which want the key: here they get one made up for this process, for
    the key may be what cannot be read. What is started gets it neither: it leaves the environment again."""
    os.environ["SECRET_KEY"] = secrets.token_hex(32)
    try:
        from backend.hardware.net import managed
    finally:
        os.environ.pop("SECRET_KEY", None)
    return managed


class Network:
    """The one trial this program may have begun."""

    def __init__(self, load: Callable[[], Any] = _managed) -> None:
        self.load, self.key = load, ""

    def plan(self) -> dict[str, Any]:
        """What would go, or why it can't begin (automatic.plan). Only reads."""
        managed = self.load()
        before = managed.cut_off()
        return automatic.plan(managed.networkd_runs(), not before and managed.trial_status() is not None, before)

    def begin(self) -> str:
        """ "" when it began, else why it did not, or "failed" with everything as before."""
        managed = self.load()
        why = str(self.plan()["why"])
        if why:
            return why
        try:
            self.key = automatic.begin(managed)
        except managed.Busy:  # somebody else's change began in between, and it is not to be undone here
            return "trial"
        except (OSError, RuntimeError, ValueError) as e:
            print(f"the network was not changed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            return "failed"
        return ""

    def end(self, keep: bool) -> bool:
        if not self.key:
            return False
        managed, key, self.key = self.load(), self.key, ""
        said = (managed.keep if keep else managed.go_back)(key)
        if not keep:
            automatic.forget()
        return bool(said.get("kept" if keep else "reverted"))


# --- the questions it answers --------------------------------------------------------------------
class Guard:
    def __init__(
        self,
        whose: Callable[[str], str] = whose,
        network: Network | None = None,
        now: Callable[[], float] = time.time,
        write: Callable[[str, str, str], None] = record,
    ) -> None:
        self.whose, self.network, self.now, self.write = whose, network or Network(), now, write
        self.who = ""
        self.does: dict[str, Callable[[], str]] = {"network": self.network.begin}

    def answer(self, asked: dict[str, Any]) -> Any:
        what = asked.get("do")
        if what == "wall":
            return checks.run(list(checks.NFT_LIST), checks.WALL_SECS)
        if what == "waits":
            return self.waits()
        if what == "plan":
            return self.network.plan()
        if what in ("keep", "back"):
            done = self.network.end(what == "keep")
            if done:
                self.write("network", self.who, "kept" if what == "keep" else "put back")
            return done
        if what in self.does:
            return self.with_password(str(what), str(asked.get("password") or ""))
        return None

    def waits(self) -> float:
        """The seconds until the next password may be tried."""
        at, now = tries(self.now()), self.now()
        return max(0.0, WAIT_SECS - (now - at[-TRIES])) if len(at) >= TRIES else 0.0

    def with_password(self, what: str, password: str) -> dict[str, Any]:
        """{"wait": seconds}, {"left": tries}, or {"why": what came of it, "" when it began}."""
        if not password or len(password) > LONGEST:
            return {"left": TRIES - len(tries(self.now()))}
        wait = self.waits()
        if wait:
            return {"wait": wait}
        at = [*tries(self.now()), self.now()]
        _keep_tries(at)
        self.who = self.whose(password)
        if not self.who:
            self.write(what, "", "wrong password")
            return {"left": TRIES - len(at)} if len(at) < TRIES else {"wait": self.waits()}
        _keep_tries([])
        why = self.does[what]()
        self.write(what, self.who, why or "begun")
        return {"why": why}


class Line:
    """The menu's side: starts the other half and asks it. After this the menu itself cannot change the network."""

    def __init__(self, guard: Guard | None = None, limit: Callable[[int], None] = checks.only) -> None:
        mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.pid = os.fork()
        if self.pid:
            theirs.close()
            self.line, self.owed = mine, 0
            limit(checks.CAP_DAC_READ_SEARCH)
            return
        code = 1
        try:
            mine.close()
            away = os.open(os.devnull, os.O_RDWR)
            os.dup2(away, 0)
            os.dup2(away, 1)
            limit(RIGHTS)
            serve(theirs, guard or Guard())
            code = 0
        finally:  # a child must end here, whatever happened
            os._exit(code)

    def ask(self, what: str, limit: float, password: str = "") -> Any:
        """Its answer; None without one in time."""
        end = time.monotonic() + limit
        try:
            _send(self.line, {"do": what, **({"password": password} if password else {})})
            self.owed += 1
            said = None
            while self.owed:  # an answer that came too late last time stands before this one
                said = _read(self.line, end)
                self.owed -= 1
            return said
        except (OSError, ValueError, struct.error):
            return None

    def read(self) -> tuple[int, str]:
        """The firewall's rules (help_checks.look_at_wall)."""
        said = self.ask("wall", checks.WALL_SECS + 1)
        return (int(said[0]), str(said[1])) if isinstance(said, list) and len(said) == 2 else (127, "")


def _send(line: socket.socket, said: Any) -> None:
    raw = json.dumps(said).encode()
    line.settimeout(5)
    line.sendall(struct.pack("!I", len(raw)) + raw)


def _read(line: socket.socket, end: float | None = None) -> Any:
    """One message, whole; EOFError when the other half is gone."""

    def part(size: int) -> bytes:
        got = b""
        while len(got) < size:
            line.settimeout(None if end is None else max(0.01, end - time.monotonic()))
            more = line.recv(size - len(got))
            if not more:
                raise ConnectionResetError("the other half is gone")
            got += more
        return got

    return json.loads(part(struct.unpack("!I", part(4))[0]))


def serve(line: socket.socket, guard: Guard) -> None:
    while True:
        try:
            asked = _read(line)
        except OSError:
            return  # the menu ended
        try:
            said = guard.answer(asked if isinstance(asked, dict) else {})
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
            print(f"{asked.get('do')}: {type(e).__name__}", file=sys.stderr, flush=True)
            said = None
        asked = None  # what was typed does not wait here for the next question
        _send(line, said)
