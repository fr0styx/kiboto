"""Failed SMB sign-ins count against the address, as the web, WebDAV and SFTP ones do.

On a machine set up for Kiboto, its file server writes each failed sign-in as a JSON line
(samba_host.global_lines: auth_json_audit at level 2, failures only). Every EVERY_SECS the new
lines are read: each failure but a refusal for the account's state (NOT_A_GUESS) goes to the
block-list (ip_block: 20 in 15 minutes block the address for an hour) and, a wrong password for a
Kiboto account (GUESSED_WRONG), into that account's one budget of guesses, which the web
sign-in, WebDAV and SFTP count into too (login_lockout, OS10-SEC-13); the round's failures go to
the sign-in history, one entry per address and account with how many. A lock refuses the person's
sign-ins at Kiboto's own doors; Samba isn't asked, so their drives keep working with the right
password. Kiboto starts reading at the end of the file, so failures from before a
restart are not counted twice.

Elsewhere the host's or the container's own Samba writes no such log and nothing is read."""

from __future__ import annotations

import json
import os
import threading
import time
from collections import Counter
from typing import Any

from backend.config import logger
from backend.services.samba_host import AUTH_LOG

EVERY_SECS = 10
# What Samba's audit line says ("status") when the password was wrong: NT_STATUS_WRONG_PASSWORD for a
# known account; NT_STATUS_LOGON_FAILURE where it reports a bad password under the general word. Only
# these count toward an account's budget of guesses.
GUESSED_WRONG = frozenset(
    {
        "NT_STATUS_WRONG_PASSWORD",  # gitleaks:allow (a Samba status name, no secret)
        "NT_STATUS_LOGON_FAILURE",
    }
)
# Refusals for the account's state, not for a guess: turned off (its hours, an administrator), locked,
# expired, a sign-in kind or computer it may not use, a password that must change. A mapped drive that
# reconnects after a person's hours sends their right password again and again; none of these count
# toward the account or the address's block-list. They still show in the sign-in history.
NOT_A_GUESS = frozenset(
    {
        "NT_STATUS_ACCOUNT_DISABLED",
        "NT_STATUS_ACCOUNT_LOCKED_OUT",
        "NT_STATUS_ACCOUNT_EXPIRED",
        "NT_STATUS_ACCOUNT_RESTRICTION",
        "NT_STATUS_INVALID_LOGON_HOURS",
        "NT_STATUS_INVALID_WORKSTATION",
        "NT_STATUS_LOGON_TYPE_NOT_GRANTED",
        "NT_STATUS_PASSWORD_EXPIRED",
        "NT_STATUS_PASSWORD_MUST_CHANGE",
    }
)
_at: dict[str, Any] = {"ino": None, "off": None, "said": ""}  # where reading stopped; off None: not started

RETRY_GRACE_S = 600  # a computer still trying the old password: this long after its last try
RETRY_CAP_S = 86400  # and never longer than a day after the password changed
_retrying: dict[tuple[str, str], list[float]] = {}  # (account, address) -> [until, cap]
_retry_lock = threading.Lock()


def address_of(remote: str) -> str:
    """The address of an open session as smbstatus gives it ("10.0.2.15", "ipv4:10.0.2.15:445")."""
    remote = str(remote or "").strip()
    return ip_of(remote) if remote.startswith(("ipv4:", "ipv6:")) else remote.strip("[]")


def expect_retries(name: str, addresses: list[str], now: float | None = None) -> None:
    """Kiboto itself just replaced or sealed this person's SMB password and ended their open
    sessions (two-factor on, the first passkey): the computers those sessions came from keep trying
    the old password for a while. From those addresses, for that account, the refusals are still
    kept in the sign-in history but are not guesses: they never count toward the account's lockout
    or the address's block-list, which would shut everyone on that computer out for an hour. The
    allowance runs RETRY_GRACE_S after the last such try, RETRY_CAP_S at most, and only for these
    addresses: anyone else guessing that account is counted as before."""
    at = time.time() if now is None else now
    account = account_name(name)
    with _retry_lock:
        for address in {address_of(a) for a in addresses if a}:
            if account and address:
                _retrying[(account, address)] = [at + RETRY_GRACE_S, at + RETRY_CAP_S]


def _an_expected_retry(failure: dict[str, str], now: float) -> bool:
    """A wrong password from a computer still using the password Kiboto just replaced (expect_retries);
    each such try keeps the allowance going a while longer, up to its cap."""
    if failure.get("status") not in GUESSED_WRONG:
        return False
    key = (account_name(failure.get("user") or ""), failure.get("ip") or "")
    with _retry_lock:
        for k in [k for k, (until, cap) in _retrying.items() if now > min(until, cap)]:
            del _retrying[k]
        held = _retrying.get(key)
        if not held:
            return False
        held[0] = min(now + RETRY_GRACE_S, held[1])
        return True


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
    now = time.time()
    for f in failures:
        if f.get("status") in NOT_A_GUESS:  # the account's state refused it: no guess to count
            continue
        if _an_expected_retry(f, now):  # their own computer, still on the password Kiboto replaced
            continue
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
    the address's block-list: it locks nobody. Only a wrong password counts (GUESSED_WRONG)."""
    from backend.services import home_address, login_lockout
    from backend.users_db import get_user_by_username

    if failure.get("status") not in GUESSED_WRONG:
        return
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
    with _retry_lock:
        _retrying.clear()
