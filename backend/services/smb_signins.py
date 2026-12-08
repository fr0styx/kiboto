"""Failed SMB sign-ins count against the address, as the web, WebDAV and SFTP ones do.

On a machine set up for Kiboto, its file server writes each failed sign-in as a JSON line
(samba_host.global_lines: auth_json_audit at level 2, failures only). Every EVERY_SECS the new
lines are read: each failure goes to the block-list (ip_block: 20 in 15 minutes block the address
for an hour) and, for a Kiboto account, into that account's one budget of guesses, which the web
sign-in, WebDAV and SFTP count into too (login_lockout, OS10-SEC-13); the round's failures go to
the sign-in history, one entry per address and account with how many. A lock refuses the person's
sign-ins at Kiboto's own doors; Samba isn't asked, so their drives keep working with the right
password. Kiboto starts reading at the end of the file, so failures from before a
restart are not counted twice.

Elsewhere the host's or the container's own Samba writes no such log and nothing is read."""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from typing import Any

from backend.config import logger
from backend.services.samba_host import AUTH_LOG

EVERY_SECS = 10
_at: dict[str, Any] = {"ino": None, "off": None, "said": ""}  # where reading stopped; off None: not started


def ip_of(remote: str) -> str:
    """1.2.3.4 from "ipv4:1.2.3.4:51234", 2001:db8::1 from "ipv6:2001:db8::1:51234" or "ipv6:[...]:p"."""
    kind, _, rest = str(remote or "").partition(":")
    if kind not in ("ipv4", "ipv6") or not rest:
        return ""
    if rest.startswith("["):
        return rest[1:].split("]", 1)[0]
    return rest.rsplit(":", 1)[0]


def _failure(line: str) -> dict[str, str] | None:
    try:
        auth = json.loads(line).get("Authentication") or {}
    except (ValueError, AttributeError):
        return None
    status = str(auth.get("status") or "")
    if not status or status == "NT_STATUS_OK":
        return None
    ip = ip_of(auth.get("remoteAddress") or "")
    if not ip:
        return None
    return {"ip": ip, "user": str(auth.get("clientAccount") or "")[:64], "status": status[:64]}


def _cannot_read(said: str) -> None:
    """A file that is there but can't be read is said once in the server log (2.1.2 and before had
    it in Samba's own folder, which the web process can't enter, and no failure was ever counted)."""
    if said and said != _at["said"]:
        logger.warning("[Samba] Failed sign-ins can't be read, so they are not counted: %s", said)
    _at["said"] = said


def new_failures(path: str = AUTH_LOG) -> list[dict[str, str]]:
    """The failures written since the last call. The first call only notes where the file ends; a
    file that was replaced or became shorter (the server started a new one) is read from its start."""
    try:
        return _read_new(path)
    except FileNotFoundError:  # a file made later holds only new failures: read from its start
        _cannot_read("")
        _at.update(ino=None, off=0)
    except OSError as e:  # once it can be read, from its end: what it held is not news
        _cannot_read(str(e))
        _at.update(ino=None, off=None)
    return []


def _read_new(path: str) -> list[dict[str, str]]:
    st = os.stat(path)
    if _at["off"] is None:
        _at.update(ino=st.st_ino, off=st.st_size)
        return []
    if st.st_ino != _at["ino"] or st.st_size < _at["off"]:
        _at.update(ino=st.st_ino, off=0)
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        f.seek(_at["off"])
        chunk = f.read(4 * 1024 * 1024)
        done = chunk.rfind("\n") + 1  # a line still being written is read next time
        for line in chunk[:done].splitlines():
            found = _failure(line)
            if found:
                out.append(found)
        _at["off"] += len(chunk[:done].encode("utf-8", errors="replace"))
    _cannot_read("")
    return out


NO_SUCH_ACCOUNT = "(no such account)"  # the same words as api/auth.NO_SUCH_ACCOUNT for the web


def check_once(path: str = AUTH_LOG) -> int:
    """Counts the new failures; returns how many there were."""
    from backend.services import ip_block
    from backend.users_db import get_user_by_username, log_security_event

    failures = new_failures(path)
    homes: dict[str, bool] = {}  # each address judged once a round: a burst of guesses asks once
    for f in failures:
        if ip_block.record_auth_failure(f["ip"], "SMB"):
            log_security_event("auth.lockout", "failure", actor_ip=f["ip"], details={"service": "SMB"})
        _count_for_account(f, homes)
    named: Counter[tuple[str, str | None, str | None]] = Counter()
    for f in failures:
        who = get_user_by_username(f["user"]) if f["user"] else None  # the person sees it in My activity
        # a typed name with no account (a password typed in the name field) is never kept (FM-13)
        user = f["user"] if who else NO_SUCH_ACCOUNT if f["user"] else None
        named[(f["ip"], user, who["id"] if who else None)] += 1
    for (ip, user, uid), count in named.items():
        log_security_event(
            "smb.login.failure", "failure", actor_id=uid, actor_username=user, actor_ip=ip, details={"count": count}
        )
    return len(failures)


def account_name(client_account: str) -> str:
    """The account a client signed in as: "sam" from "sam", "DEN\\sam" or "sam@den"."""
    return str(client_account or "").rpartition("\\")[2].partition("@")[0].strip().lower()


def _count_for_account(failure: dict[str, str], homes: dict[str, bool]) -> None:
    """A wrong SMB password for a Kiboto account goes into its one budget (OS10-SEC-13), marked from
    home or not as the other doors mark theirs (OS10-SEC-10). A name with no account is left to
    the address's block-list: it locks nobody."""
    from backend.services import home_address, login_lockout
    from backend.users_db import get_user_by_username

    name = account_name(failure.get("user") or "")
    if not name or not get_user_by_username(name):
        return
    ip = failure["ip"]
    if ip not in homes:
        homes[ip] = home_address.from_home(ip, {}, ip)
    login_lockout.door_failure(name, True, from_home=homes[ip])


def keep_watching(rounds: int | None = None) -> None:
    """Background loop on a managed host. `rounds` ends it (tests)."""
    while rounds is None or rounds > 0:
        try:
            check_once()
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("[Samba] Failed sign-ins could not be read: %s", e)
        time.sleep(EVERY_SECS)
        rounds = None if rounds is None else rounds - 1


def _reset_for_tests() -> None:
    _at.update(ino=None, off=None, said="")
