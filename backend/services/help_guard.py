"""Help and repair (help_program.py): the half that has rights. It checks a password typed at the machine and does the
one thing asked for with it, in the same step: there is no "signed in", and nothing to use a second time. One thing
takes more than a step: a one-time password for an administrator, whose names nobody sees without a password. For that
alone it remembers whose password was right (never the password), for one reset and for a minute, which starts once
more with the right code of their authenticator (Allowed).

It is a process of its own, begun before the first key is read, and it answers only the menu it came from, over a
pair of sockets nobody else can open. It keeps no password: what was typed goes to the check and nowhere else, not
into a log, a file, a command line or an environment.

Which passwords count: an administrator's of Kiboto, by root's own copy (admin_verifiers.py, never the accounts
database, which the web process can write), and root's of this machine. Five wrong ones in 15 minutes and it waits;
each is written down before it is checked, so pulling the plug gains nothing."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import secrets
import socket
import stat
import struct
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from typing import Any, NamedTuple

from backend.hardware.net import automatic
from backend.reset_admin import NOT_THAT_ONE
from backend.services import help_checks as checks
from backend.services import help_reset

VERIFIERS = "/etc/kiboto/admin-verifiers.json"  # admin_verifiers.PATH, which needs Kiboto's settings
CHKPWD = "/usr/sbin/unix_chkpwd"  # PAM's own small program: is this root's password?
TRIES_FILE = "help-tries.json"
TRIES_DIRS = ("/var/lib/kiboto-door", "/run/kiboto-help")  # the second in memory, where the disk takes nothing
AUDIT = f"{checks.DATA}/door-audit.log"
TRIES, WAIT_SECS = 5, 900.0
MOST_ADMINS = 8
ALLOWED_SECS = 60.0
RELEASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
# the `kiboto` command as this release has it: an update does not renew the one in /usr/local/sbin
KIBOTO = ("/bin/sh", f"{RELEASE}/packaging/kiboto-cli.sh")
RESET, REVERT = (*KIBOTO, "reset-admin"), (*KIBOTO, "revert")
LONGEST = 1024
FIREWALL, CLEAN = "backend.services.firewall", "backend.services.system_disk_clean"
REVERT_SECS = 140.0  # it may first prepare that version's code for a minute
NOT_BEGUN = 3  # native_update.NOT_BEGUN: refused, nothing was changed
# in machine_key.CHIP_WAITS and LOCKED, which need Kiboto's settings
NO_KEY = {"chip": "After a few power cuts it locks itself", "key": "Type the recovery key"}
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


class Who(NamedTuple):
    """Whose password it was: root's (no id), or an administrator's of Kiboto."""

    id: str
    name: str


def _run(cmd: list[str], given: bytes, limit: float) -> tuple[int, str, str]:
    """A program that gets what is secret on its input, never in its command line."""
    done = subprocess.run(cmd, input=given, capture_output=True, timeout=limit, check=False)
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


def _roots(password: str) -> bool:
    """Whether it is root's, asked of PAM's program with the password on its input. An empty or locked one never is,
    nor one that has expired or has to be changed first: that is its second question."""
    for asked, said in (("nonull", password.encode() + b"\0"), ("chkexpiry", b"")):
        if _run([CHKPWD, "root", asked], said, 20)[0] != 0:
            return False
    return True


def _roots_copy() -> dict[str, Any]:
    """Root's own copy of the administrators as it is now. This unit sees that one file, and a save puts a new file in
    its place: a menu that is open would keep the old one, and take a password that was changed since."""
    with contextlib.suppress(OSError):  # it was made after the menu was opened, or there is none
        if os.stat(VERIFIERS).st_nlink:
            return checks.noted(VERIFIERS)
    try:
        code, out, _ = _outside(["/bin/cat", VERIFIERS], b"", 20)
        found = json.loads(out) if code == 0 else {}
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return {}
    return found if isinstance(found, dict) else {}


def administrators() -> list[tuple[Who, str]]:
    """Root's own copy of them, by name, with the check of each one's password."""
    admins = _roots_copy().get("admins")
    found = [
        (Who(str(k), str(v.get("username") or "an administrator")), str(v.get("hash") or ""))
        for k, v in (admins.items() if isinstance(admins, dict) else ())
        if k and isinstance(v, dict)
    ]
    return sorted(found, key=lambda one: one[0].name.lower())


def whose(password: str) -> Who | None:
    """Whose password it is, None for nobody's."""
    if not password or "\0" in password:
        return None
    from backend.passwords import verify_password

    for who, check in administrators()[:MOST_ADMINS]:
        if verify_password(password, check):
            return who
    try:
        return Who("", "root") if _roots(password) else None
    except (OSError, subprocess.SubprocessError):
        return None


# --- what is written down ------------------------------------------------------------------------
def _plain(text: str) -> str:
    return "".join(c for c in text if c.isprintable())


def record(what: str, who: str, outcome: str) -> None:
    """One line in the journal and in the root service's own log: what was asked for, by whom, and what came of it."""
    who, outcome = _plain(who)[:64], _plain(outcome)[:160]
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


# --- a one-time password -------------------------------------------------------------------------
def may_clear(by: Who, who: Who) -> bool:
    """Whether the one whose password it was may take away this account's second sign-in step. Nobody their own: a
    password somebody saw would then be enough to get in without the phone. Root may, and any other administrator."""
    return by.id != who.id


def _outside(cmd: list[str], given: bytes, limit: float, settings: bool = False, ends: int = 0) -> tuple[int, str, str]:
    """Runs it as root outside this unit's limits, as typed at the console: this unit does not see the accounts. What
    goes in and comes out goes through a pipe, not through the journal. `settings`: with Kiboto's, as its services.
    `ends`: stopped after so many seconds; without it, it goes on by itself when `limit` is over."""
    return _run(_unit(cmd, settings, ends), given, limit)


def _unit(cmd: list[str], settings: bool, ends: int = 0) -> list[str]:
    unit = ["systemd-run", "--quiet", "--collect", "--pipe", "--wait", "--description", "Kiboto: asked at the machine"]
    unit.append("--expand-environment=no")  # a name with ${...} in it stays as it is
    unit += [f"--property=EnvironmentFile=-{checks.ENV_FILE}"] if settings else []
    unit += [f"--property=RuntimeMaxSec={ends}"] if ends else []
    return [*unit, f"--working-directory={RELEASE}", f"--setenv=DATA_DIR={checks.DATA}", *cmd]


def ask_accounts(request: dict[str, Any]) -> Any:
    """help_reset's answer; None without one."""
    try:
        code, out, _ = _outside([sys.executable, "-m", help_reset.ME], json.dumps(request).encode(), 60)
        return json.loads(out) if code == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class Made(NamedTuple):
    password: str
    whole: bool  # root's own copy has it too, and lost the second step if that was asked for


def one_time_password(who: Who, lost: bool) -> Made | str:
    """`kiboto reset-admin` for this administrator: this account, not whichever has the name now in the accounts the
    web process can write. "failed" when nothing was changed, "unknown" when it may have stopped halfway."""
    cmd = [*RESET, f"--id={who.id}", f"--user={who.name}", *(["--clear-2fa"] if lost else [])]
    code, out, wrong = _outside(cmd, b"", 150)
    found = re.search(r"^The password of .+ is now: (\S+)$", out, re.M)
    if not found:
        return "failed" if code in (2, NOT_THAT_ONE) else "unknown"  # 2: a version that does not know --id
    return Made(found.group(1), code == 0 and not re.search(r"^The root service", wrong, re.M))


# --- the version before --------------------------------------------------------------------------
def back_a_version(shown: str) -> str:
    """`kiboto revert`, done by the version that runs. It takes the version it finds itself, and only compares that with
    the one the page showed. "" when it began; when nothing was changed "failed", "disk" (it takes nothing more), "chip"
    (the security chip has locked itself for a while) or "key" (it is another chip or disk); "unknown" when it may
    have begun."""
    f = checks.Facts()
    checks.look_at_way_back(f)
    if not f.back or f.cut or f.before != shown:
        return "failed"
    room = checks.aside(f, checks.look_at_disk, checks.DISK_SECS).answer()
    if room is None or room.get("disk", "ok") != "ok":  # it filled up while the password was typed
        return "disk"
    try:
        code, out, _ = _outside([*REVERT, f"--shown={shown}"], b"", REVERT_SECS)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if code:
        print(f"going back did not begin ({code}): {_plain(out)[-200:]}", file=sys.stderr, flush=True)
    if code != NOT_BEGUN:
        return "unknown" if code else ""
    why = out.strip().rpartition("\n")[2]
    return next((k for k, said in NO_KEY.items() if said in why), "failed")


# --- the firewall --------------------------------------------------------------------------------
def let_page_in(network: str) -> str:
    """Kiboto's page alone is let in from the network the page named, which has to be this machine's own, until the
    next restart; "" for `network`: closed again (firewall.let_page_in, close_page_again). "" when it was done."""
    try:
        does = ["let-in", str(ipaddress.IPv4Network(network))] if network else ["close"]
        code, _, wrong = _outside([sys.executable, "-m", FIREWALL, *does], b"", 40, settings=True, ends=35)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "failed"
    if code:
        print(f"the firewall was not changed: {_plain(wrong)[-200:]}", file=sys.stderr, flush=True)
    return "failed" if code else ""


# --- room on the system disk ---------------------------------------------------------------------
class Room:
    """The one clean-up this program may have begun: downloaded update packages and old system logs, nothing else
    (system_disk_clean.make_room). It goes on aside, for a slow disk may take minutes."""

    def __init__(self, start: Callable[..., Any] = subprocess.Popen) -> None:
        self.start, self.run = start, None

    def begin(self) -> str:
        """ "" when it began, "failed" when not."""
        if self.run is None:
            cmd = _unit([sys.executable, "-m", CLEAN, "room"], settings=True)
            try:  # what it says of a file goes to the journal, not to the page
                self.run = self.start(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
            except OSError:
                return "failed"
        return ""

    def answer(self) -> dict[str, Any] | None:
        """None while it is at work; then once what came of it, {} without a word."""
        if self.run is None:
            return {}
        try:
            out, _ = self.run.communicate(timeout=0.5)
        except subprocess.TimeoutExpired:
            return None
        code, self.run = self.run.returncode, None
        try:
            said = json.loads(out) if code == 0 else {}
        except (ValueError, RecursionError):
            return {}
        return said if isinstance(said, dict) else {}


class Allowed(NamedTuple):
    """What is remembered between the pages of a reset."""

    by: Who
    until: float  # by the clock that runs on, whatever the time of day is set to
    steps: dict[str, Any]  # which administrators are turned on, with their second steps (help_reset.steps)
    code: bool  # their authenticator's code is still to come


# --- the questions it answers --------------------------------------------------------------------
class Guard:
    def __init__(
        self,
        whose: Callable[[str], Who | None] = whose,
        network: Network | None = None,
        now: Callable[[], float] = time.time,
        write: Callable[[str, str, str], None] = record,
        accounts: Callable[[dict[str, Any]], Any] = ask_accounts,
        make: Callable[[Who, bool], Made | str] = one_time_password,
        clock: Callable[[], float] = time.monotonic,
        go_back: Callable[[str], str] = back_a_version,
        page_in: Callable[[str], str] = let_page_in,
        room: Room | None = None,
    ) -> None:
        self.room = room or Room()
        self.go_back, self.page_in = go_back, page_in
        self.whose, self.network, self.now, self.write = whose, network or Network(), now, write
        self.accounts, self.make, self.clock = accounts, make, clock
        self.who = Who("", "")
        self.allowed: Allowed | None = None
        self.does: dict[str, Callable[[], str]] = {"network": self.network.begin, "room": self.room.begin}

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
                self.write("network", self.who.name, "kept" if what == "keep" else "put back")
            return done
        typed = str(asked.get("password") or "")
        if what == "forgot":
            return self.forgot(typed)
        if what == "code":
            return self.code(typed)
        if what == "reset":
            return self.reset(str(asked.get("who") or ""), asked.get("lost") is True)
        if what == "version":
            return self.version(typed, str(asked.get("shown") or ""))
        if what in ("let_in", "close"):
            return self.firewall(typed, str(asked.get("network") or "") if what == "let_in" else None)
        if what == "cleaned":
            return self.cleaned()
        if what == "drop":
            self.allowed = None
            return True
        if what in self.does:
            return self.with_password(str(what), typed)
        return None

    def waits(self) -> float:
        """The seconds until the next password may be tried."""
        at, now = tries(self.now()), self.now()
        return max(0.0, WAIT_SECS - (now - at[-TRIES])) if len(at) >= TRIES else 0.0

    def _tried(self, what: str, typed: str, right: Callable[[], bool]) -> dict[str, Any] | None:
        """None when it was right, else {"wait": seconds} or {"left": tries}. It counts before it is checked. A right
        one takes back only itself: it does not free the wrong ones before it, or somebody with a password but not
        the code could go on guessing codes."""
        before = tries(self.now())
        if not typed or len(typed) > LONGEST:
            return {"left": TRIES - len(before)}
        wait = self.waits()
        if wait:
            return {"wait": wait}
        _keep_tries([*before, self.now()])
        if right():
            _keep_tries(before)
            return None
        self.write(what, self.who.name if what == "code" else "", f"wrong {'code' if what == 'code' else 'password'}")
        left = TRIES - len(before) - 1
        return {"left": left} if left > 0 else {"wait": self.waits()}

    def _password(self, what: str, typed: str) -> dict[str, Any] | None:
        def right() -> bool:
            found = self.whose(typed)
            self.who = found or Who("", "")
            return bool(found)

        return self._tried(what, typed, right)

    def with_password(self, what: str, password: str) -> dict[str, Any]:
        """{"wait": seconds}, {"left": tries}, or {"why": what came of it, "" when it began}."""
        no = self._password(what, password)
        if no:
            return no
        why = self.does[what]()
        self.write(what, self.who.name, why or "begun")
        return {"why": why}

    def version(self, password: str, shown: str) -> dict[str, Any]:
        """As with_password; `shown` is the version the page named, which only has to be the same."""
        no = self._password("version", password)
        if no:
            return no
        why = self.go_back(shown)
        said = {"": "begun", "unknown": "no answer"}.get(why, "refused")
        self.write("version", self.who.name, f"{said}: back to {shown}")
        return {"why": why}

    def firewall(self, password: str, network: str | None) -> dict[str, Any]:
        """As with_password; `network` is the one the page named, None to close it again."""
        no = self._password("firewall", password)
        if no:
            return no
        why = "failed" if network == "" else self.page_in(network or "")
        said = f"Kiboto's page let in from {network}" if network else "Kiboto's page closed again"
        self.write("firewall", self.who.name, f"{said}: {why or 'done'}")
        return {"why": why}

    def cleaned(self) -> dict[str, Any] | None:
        """What came of making room (Room.answer). It is written down here, when there is room for it again."""
        said = self.room.answer()
        if said is not None:
            items = said.get("items")
            gone = [f"{i['count']} {i['id']}" for i in items] if isinstance(items, list) else []
            why = f"nothing removed: {said['waits']}" if said.get("waits") else "no answer"
            freed = f"removed {', '.join(gone)}, {int(said.get('bytes') or 0) // 10**6} MB came free"
            self.write("room", self.who.name, freed if gone else why)
        return said

    # --- a one-time password: a password, perhaps a code, then for whom
    def forgot(self, password: str) -> dict[str, Any]:
        """As above, `why`: "" with the names, "code" (theirs is asked for next), "key" (they sign in with a security
        key, which cannot be asked for here), "off" (their account is turned off), "nobody", "failed"."""
        self.allowed = None
        no = self._password("reset", password)
        if no:
            return no
        until = self.clock() + ALLOWED_SECS
        steps = self.accounts({"do": "steps"})
        if not isinstance(steps, dict):
            return {"why": "failed"}
        mine = steps.get(self.who.id) if self.who.id else []
        if mine is None:
            return {"why": "off"}
        if help_reset.CODE in mine:
            self.allowed = Allowed(self.who, until, steps, code=True)
            return {"why": "code"}
        return {"why": "key"} if mine else self._names(until, steps)

    def code(self, typed: str) -> dict[str, Any]:
        at = self._still(code=True)
        if not at:
            return {"why": "late"}

        def right() -> bool:
            said = self.accounts({"do": "code", "who": at.by.id, "code": typed})
            if said is None:
                raise RuntimeError("the code could not be checked")
            return said is True

        no = self._tried("code", typed, right)
        if no:
            return no
        self.allowed = None
        return self._names(self.clock() + ALLOWED_SECS, at.steps)  # once more a minute: that was a second proof

    def _names(self, until: float, steps: dict[str, Any]) -> dict[str, Any]:
        """The administrators of root's own copy who are turned on."""
        found = [who for who, _ in administrators() if who.id in steps]
        if not found:
            return {"why": "nobody"}
        self.allowed = Allowed(self.who, until, {w.id: steps[w.id] for w in found[:MOST_ADMINS]}, code=False)
        people = [[w.id, _plain(w.name)[:40], bool(steps[w.id])] for w in found[:MOST_ADMINS]]
        return {"why": "", "people": people, "more": len(found) > MOST_ADMINS}

    def _still(self, code: bool) -> Allowed | None:
        """What is remembered, while it counts."""
        at = self.allowed
        if at and self.clock() >= at.until:
            at = self.allowed = None
        return at if at and at.code == code else None

    def reset(self, one: str, lost: bool) -> dict[str, Any]:
        """{"password", "whole"}, or `why`: "late", "own" (may_clear), "failed" (nothing changed), "unknown"."""
        at, self.allowed = self._still(code=False), None  # once, whatever comes of it
        if not at:
            return {"why": "late"}
        who = next((w for w, _ in administrators() if w.id == one and w.id in at.steps), None)
        if not who:
            return {"why": "failed"}
        if lost and not may_clear(at.by, who):
            return {"why": "own"}
        what = f"one-time password for {who.name}{', second sign-in step taken away' if lost else ''}"
        self.write("reset", at.by.name, f"begun: {what}")
        try:
            made = self.make(who, lost)
        except (OSError, subprocess.SubprocessError):  # no answer in time: it may still come to its end
            made = "unknown"
        if isinstance(made, str):
            self.write("reset", at.by.name, f"{'refused' if made == 'failed' else 'no answer'}: {what}")
            return {"why": made}
        self.write("reset", at.by.name, f"done: {what}")
        return {"password": made.password, "whole": made.whole}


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

    def ask(self, what: str, limit: float, password: str = "", **more: Any) -> Any:
        """Its answer; None without one in time."""
        end = time.monotonic() + limit
        try:
            _send(self.line, {"do": what, **({"password": password} if password else {}), **more})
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
