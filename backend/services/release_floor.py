"""The release floor of Kiboto OS (security review finding 9, OS10-DOOR-7).

An older release, signed as it is, may carry a known bug in the root service, and a taken-over web
process could ask for it: installing it, going back to it where it is kept, or starting a copy of
the system that holds it. So:

- an image older than the floor is never installed (native_update.prepare);
- an image older than the running version is installed only with an administrator's password,
  checked by the root service against its own copy (admin_verifiers);
- going back to a kept release, or starting or making permanent a copy of the system, that holds a
  Kiboto older than the floor needs that password too.

The floor is LOWEST_VERSION, raised by a release that fixes the root service (docs/RELEASING.md). It
may be one release ahead of the code (the release that ships the fix raises the version to it); until
then the version running counts as the floor, so a build of the next release's code installs itself.
What root runs at the console (`kiboto revert`) and the update's own way back are not limited.

This module sits below native_update and boot_environments, which both use it."""

from __future__ import annotations

import os
import re
import stat
from typing import Any

LOWEST_VERSION = "2.1.4"
# the root service's refusal, read by the web side to ask for the password (one sentence, as it crosses)
NEEDS_PASSWORD = "an older Kiboto is installed or started only with an administrator's password"
_VERSION_LINE = re.compile(r'^__version__ = "([0-9]+)\.([0-9]+)\.([0-9]+)[^"]*"$', re.M)
Version = tuple[int, int, int]


def version_from_text(text: str) -> Version | None:
    """The version a backend/__init__.py says it is."""
    m = _VERSION_LINE.search(text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _parsed(text: str) -> Version:
    parts = [int(p) for p in re.findall(r"\d+", text.split("-")[0])[:3]]
    parts += [0] * (3 - len(parts))
    return parts[0], parts[1], parts[2]


def running() -> Version:
    """The version of this code."""
    from backend import __version__

    return _parsed(__version__)


def floor() -> Version:
    """The lowest version this machine installs or starts without a password."""
    return min(_parsed(LOWEST_VERSION), running())


def shown(version: Version | None = None) -> str:
    return ".".join(str(x) for x in (floor() if version is None else version))


def below_floor(found: Version | None) -> bool:
    """A version older than the floor; one that can't be read counts as older."""
    return found is None or found < floor()


class WrongPassword(PermissionError):
    """The administrator's password for something older is not right (or the account is not one)."""


def admin_said_yes(user_id: str, password: str) -> bool:
    """Root: True when an administrator's password came with the request and is right (checked against
    root's own copy, counted like any wrong password); False when none came. PermissionError when it
    is wrong: nothing older is then done."""
    if not password:
        return False
    from backend.services import admin_verifiers

    try:
        admin_verifiers.check_admin_here(str(user_id or ""), str(password))
    except PermissionError as e:
        raise WrongPassword(str(e)) from e
    return True


class AdminWord:
    """An administrator's password that came with a request to root, checked only when something
    older needs it (allowed): a request for a newer version never fails on it, and a person who is
    not an administrator still goes back to a release above the floor."""

    def __init__(self, user_id: str, password: str):
        self.user_id, self.password = str(user_id or ""), str(password or "")
        self._said: bool | None = None

    def yes(self) -> bool:
        if self._said is None:
            self._said = admin_said_yes(self.user_id, self.password)
        return self._said


def allowed(older_ok: bool | AdminWord) -> bool:
    """Whether something older may go ahead: a yes given already, or an administrator's password
    that is right (PermissionError when it is wrong)."""
    return older_ok.yes() if isinstance(older_ok, AdminWord) else bool(older_ok)


_DIR = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
_FILE = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


def kiboto_in_copy(copy_root: str) -> tuple[bool, Version | None]:
    """Whether a copy of the system holds Kiboto (its /opt/kiboto/current), and that release's version
    (None when it can't be read). Read inside the copy only, one folder at a time without following a
    link: an absolute link in the copy points into the running system."""
    current = os.path.join(copy_root, "opt", "kiboto", "current")
    if not os.path.lexists(current):
        return False, None
    try:
        release = os.path.basename(os.readlink(current).rstrip("/"))
    except OSError:
        return True, None
    if release in ("", ".", "..") or "\x00" in release:
        return True, None
    fd = -1
    try:
        fd = os.open(copy_root, _DIR)
        for part in ("opt", "kiboto", "releases", release, "backend"):
            nxt = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = nxt
        ffd = os.open("__init__.py", _FILE, dir_fd=fd)
        try:
            if not stat.S_ISREG(os.fstat(ffd).st_mode):
                return True, None
            text = os.read(ffd, 1 << 16).decode("utf-8", errors="replace")
        finally:
            os.close(ffd)
    except OSError:
        return True, None
    finally:
        if fd >= 0:
            os.close(fd)
    return True, version_from_text(text)


# --- the web side: asking for the password ---------------------------------------------------------
NEEDED = "admin_password_needed"  # the error the page answers with the password dialog (admin-password.js)
SAID = "This goes back to an older Kiboto, with security holes fixed since. Confirm with your password."


def password_needed() -> Any:
    """409 admin_password_needed: the page asks for the person's password and sends the request again."""
    from backend.errors import error_response, said

    return error_response(409, SAID, error=NEEDED, text=said("older_needs_password"))


def refused_by_root(e: Exception) -> Any:
    """The answer for what the root service said of an administrator's password: a wrong one (403, as
    admin_copy says it) or too many (429), or, for an older version, the password asked for (its
    refusal for want of one); None for anything else, the root service being down included."""
    from backend.door import RootServiceDown
    from backend.errors import error_response, said

    if isinstance(e, RootServiceDown):
        return None  # the root service is down: said as such by the caller, never as a wrong password
    if isinstance(e, PermissionError):
        if "Too many" in str(e):  # the root service counts wrong passwords too
            return error_response(429, str(e), error="rate_limited", text=said("elevation_wait"))
        wrong = "not right" in str(e)
        return error_response(
            403, str(e), error="reauth_failed", text=said("admin_copy_wrong") if wrong else said("admin_copy_not_admin")
        )
    text = getattr(e, "text", None)
    if NEEDS_PASSWORD in str(e) or (isinstance(text, dict) and text.get("msg_key") == "srv.older_needs_password"):
        return password_needed()
    return None
