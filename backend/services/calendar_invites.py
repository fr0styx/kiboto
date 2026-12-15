"""Invitations (ADR 0026, step 8; owner 8 Dec answer 12 "Do them all", 14 Dec answers).

People at home are invited by account: the event shows in their Calendar at once, faded and marked
Invited, and they answer Yes, Maybe or No (No takes it out of their view); the organizer (the person
who made the event) sees each answer. Kids can be invited and answer; kids never invite anyone;
guests have no calendar and are never invited. People outside the household are invited by e-mail
(calendar_imip: an iMIP message with the .ics, METHOD:REQUEST) through Kiboto's own outgoing mail,
with Reply-To the organizer's account e-mail; only an adult organizer invites by e-mail, only while
outgoing mail is set up, at most MAX_OUTSIDE addresses an event, and Kiboto tracks no answer from them.
A change sends them an update (a higher SEQUENCE), a cancel or their removal a METHOD:CANCEL.

Each person sends at most MAIL_CAP e-mails an hour and a day (A11-SEC-6): a phone app that loops,
or a phone password copied from a lost phone, would otherwise have the household's own mail account
send at will and get it blocked as a spam source. A save that would send more is refused with plain
words and logged; one that only sends cancels is never refused (cancelling must always work), but
its e-mails count. The count lives in memory: a restart starts it again.

The same rules hold for the Calendar window (api/calendar_app.py) and for phones (CalDAV, RFC 6638:
caldav_write.py), so this module holds them:

    address(uid)                     a person's household-internal calendar address (mailto:)
    resolve(addrs)                   attendee addresses -> people at home and outside addresses
    check(before, ev, who)           whether the person may invite who the event now names
    settle(before, ev, who)          inside the store's transaction: SEQUENCE and the work after it
                                     (refused past the person's MAIL_CAP)
    deliver(work, who)               after it: people at home are told, e-mails go out
"""

from __future__ import annotations

import copy
import sqlite3
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from backend.config import logger
from backend.logging_config import one_line
from backend.services import calendar_imip
from backend.services import calendar_store as cs
from backend.services.calendar_imip import clean_email, reply_to, sender
from backend.services.calendar_store import CalendarError, Who

# RFC 8375's special-use domain for home networks: an address only Kiboto and its phones use
INTERNAL = "kiboto.home.arpa"
MAX_OUTSIDE = 50
# what the people invited by e-mail are told about when it changes (iTIP's "significant" change)
CONTENT = ("title", "date", "time", "end_date", "end_time", "location", "notes", "rrule", "exdates", "overrides")
ANSWER_OF = {"ACCEPTED": "yes", "TENTATIVE": "maybe", "DECLINED": "no", "NEEDS-ACTION": ""}
PARTSTAT_OF = {v: k for k, v in ANSWER_OF.items()}
KIND = "calendar_invite"  # the notification kind (notif_prefs.APPS["calendar"])
MAIL_CAP = ((3600.0, 100), (86400.0, 300))  # (seconds, e-mails) a person may send in that time
MAIL_CAP_SAID = (
    "You have sent a lot of invitations by e-mail today, so Kiboto holds further ones for a while to keep "
    "the household’s mail account from being blocked. Try again in an hour."
)
_SENT: dict[str, list[tuple[float, int]]] = {}  # a person's account id -> (when, e-mails) in the last day
_SENT_LOCK = threading.Lock()


# --- addresses --------------------------------------------------------------------------------------


def address(uid: str) -> str:
    """A person's calendar address at home: what phones see as them (calendar-user-address-set)."""
    return f"mailto:p-{uid}@{INTERNAL}"


def emails() -> dict[str, str]:
    """Each active account's e-mail (lower case) -> its account id. An address two accounts carry
    (set before one address had to name one person, A11-SEC-9) names neither: an invitation to it
    reaches no one at home rather than whoever set it first, and the administrators are told once."""
    from backend.users_db import list_users

    try:
        users = list_users()
    except (sqlite3.Error, OSError, ValueError) as e:
        logger.warning("[Calendar] accounts could not be read: %s", one_line(e))
        return {}
    out: dict[str, str] = {}
    shared: dict[str, list[str]] = {}
    for u in users:
        mail = clean_email(u.get("email"))
        if mail and u.get("status") == "active" and u.get("role_id") != "guest":
            if mail in out or mail in shared:
                shared.setdefault(mail, [out.pop(mail, "")]).append(str(u["id"]))
            else:
                out[mail] = str(u["id"])
    if shared:
        _tell_shared(shared, {str(u["id"]): str(u.get("username") or "") for u in users})
    return out


_TOLD_SHARED: set[frozenset[str]] = set()  # the accounts the administrators were told share an address


def _tell_shared(shared: dict[str, list[str]], names: dict[str, str]) -> None:
    from backend.state import add_event, event_text

    for ids in shared.values():
        key = frozenset(ids)
        if key in _TOLD_SHARED:
            continue
        _TOLD_SHARED.add(key)
        who = ", ".join(sorted(names.get(i, i) for i in ids))
        add_event(
            "warning",
            "Two accounts share an e-mail address",
            f"{who} use the same e-mail address, so invitations sent to it reach none of them. "
            "Give each person an address of their own in Settings › People.",
            event_text("cal_mail_shared", names=who),
        )


def uid_of(addr: str, known: dict[str, str], by_mail: dict[str, str]) -> str:
    """The person at home an attendee address names: their internal address, their principal's path
    or their account e-mail; "" for anyone else."""
    text = str(addr or "").strip()
    path = urllib.parse.urlsplit(text).path if "://" in text else text
    parts = [p for p in path.split("/") if p]
    if len(parts) == 3 and parts[:2] == ["dav", "principals"] and parts[2] in known:
        return parts[2]
    mail = clean_email(text)
    if mail.endswith("@" + INTERNAL) and mail.startswith("p-"):
        uid = mail[2 : -len(INTERNAL) - 1]
        return next((k for k in known if k.lower() == uid), "")
    return by_mail.get(mail, "") if mail else ""


def resolve(addrs: list[str], known: dict[str, str], by_mail: dict[str, str]) -> tuple[list[str], list[str]]:
    """(people at home, outside e-mail addresses) an attendee list names, each once, in order."""
    uids: list[str] = []
    outside: list[str] = []
    for addr in addrs:
        uid = uid_of(addr, known, by_mail)
        mail = "" if uid else clean_email(addr)
        if uid and uid not in uids:
            uids.append(uid)
        elif mail and not mail.endswith("@" + INTERNAL) and mail not in outside:
            outside.append(mail)
    return uids, outside


# --- outgoing mail ------------------------------------------------------------------------------------


def mail_ready() -> bool:
    """Whether outgoing mail is set up (a mail server and an address to send from)."""
    from backend.services import notifications

    cfg = notifications.load_notification_config()
    return bool(str(cfg.get("smtp_host") or "").strip()) and bool(sender(cfg))


def mail_state(who: Who) -> str:
    """What the editor says about inviting by e-mail: ok, kid, no_mail (outgoing mail not set up) or
    no_reply_to (the person has no account e-mail for the answers)."""
    if who.kind == "kid":
        return "kid"
    if not mail_ready():
        return "no_mail"
    return "ok" if reply_to(who.uid) else "no_reply_to"


# --- who may invite whom ------------------------------------------------------------------------------


def checked_outside(values: Any, by_mail: dict[str, str]) -> tuple[list[str], list[str]]:
    """(outside addresses, people at home) from the e-mail addresses the editor sent: an address of an
    account at home invites that person; at most MAX_OUTSIDE outside ones."""
    outside: list[str] = []
    uids: list[str] = []
    for value in values or []:
        mail = clean_email(value)
        if not mail or mail.endswith("@" + INTERNAL):
            raise CalendarError(422, f"{str(value)[:80]!r} is not an e-mail address.", "calendar_bad_email")
        if mail in by_mail:
            uids.append(by_mail[mail])
        elif mail not in outside:
            outside.append(mail)
    if len(outside) > MAX_OUTSIDE:
        raise CalendarError(422, f"At most {MAX_OUTSIDE} people by e-mail for one event.", "calendar_too_many_outside")
    return outside, uids


def check(before: dict[str, Any] | None, ev: dict[str, Any], who: Who) -> None:
    """Refuses (CalendarError) what the person may not do: a kid invites nobody; only the organizer
    invites by e-mail, and only while outgoing mail is set up and they have an account e-mail."""
    was = before or {}
    if who.kind == "kid":
        added = {i.get("user") for i in ev.get("invitees") or []} - {i.get("user") for i in was.get("invitees") or []}
        if added or set(ev.get("outside") or []) - set(was.get("outside") or []):
            raise CalendarError(403, "Kids can't invite people.", "calendar_kid_invite")
    old, new = list(was.get("outside") or []), list(ev.get("outside") or [])
    if old == new:
        return
    if str(ev.get("by") or "") != who.uid:
        raise CalendarError(
            403, "Only the person who made this event invites people by e-mail.", "calendar_mail_organizer"
        )
    if len(new) > MAX_OUTSIDE:
        raise CalendarError(422, f"At most {MAX_OUTSIDE} people by e-mail for one event.", "calendar_too_many_outside")
    if set(new) - set(old):
        if not mail_ready():
            raise CalendarError(
                409,
                "Outgoing mail isn't set up, so Kiboto can't send invitations by e-mail. An administrator sets it up in "
                "Settings › Notifications.",
                "calendar_no_mail",
            )
        if not reply_to(who.uid):
            raise CalendarError(
                409,
                "Add your e-mail address in My account first: answers to an e-mail invitation go there.",
                "calendar_no_reply_to",
            )


# --- the work after a change ----------------------------------------------------------------------


@dataclass
class Mail:
    """One iMIP send: REQUEST (an invitation or its update) or CANCEL, to outside addresses."""

    method: str
    event: dict[str, Any]
    to: list[str]
    organizer: str
    kind: str  # invite, update or cancel (the activity line)


@dataclass
class Work:
    """What happens once the store is saved: people at home told, e-mails sent."""

    event: dict[str, Any] | None = None
    told: list[str] = field(default_factory=list)
    mail: list[Mail] = field(default_factory=list)


def snap(ev: dict[str, Any] | None) -> dict[str, Any] | None:
    return copy.deepcopy(ev) if ev else None


def _content(ev: dict[str, Any]) -> list[Any]:
    return [ev.get(k) for k in CONTENT]


def settle(before: dict[str, Any] | None, ev: dict[str, Any] | None, who: Who, told_since: Any = None) -> Work:
    """Inside the store's transaction, after an event was made, changed or deleted (`ev` None): its
    SEQUENCE goes up when what it says changed and someone is invited by e-mail, and the work after
    the save is planned. `told_since` is the event the people at home are compared with (the one a
    "This and later ones" change split from); by default `before`."""
    was = before or {}
    base = was if told_since is None else (told_since or {})
    work = Work(event=snap(ev))
    if ev is not None and ev.get("invitees"):
        had = {i.get("user") for i in base.get("invitees") or []}
        work.told = [i["user"] for i in ev["invitees"] if i.get("user") not in had and i.get("user") != who.uid]
    old = list(was.get("outside") or [])
    organizer = str((ev or was).get("by") or who.uid)
    if ev is None:
        if old:
            gone = {**was, "seq": int(was.get("seq") or 0) + 1}
            work.mail.append(Mail("CANCEL", gone, old, organizer, "cancel"))
        _count_mail(work, who)  # counted, never refused: only cancels
        return work
    new = list(ev.get("outside") or [])
    changed = bool(before) and _content(was) != _content(ev)
    if (changed and (old or new)) or (set(old) - set(new)):
        ev["seq"] = int(was.get("seq") or 0) + 1
        work.event = snap(ev)
    if set(old) - set(new):
        work.mail.append(Mail("CANCEL", snap(ev) or {}, [m for m in old if m not in new], organizer, "cancel"))
    added = [m for m in new if m not in old]
    if added:
        work.mail.append(Mail("REQUEST", snap(ev) or {}, added, organizer, "invite"))
    kept = [m for m in new if m in old]
    if changed and kept:
        work.mail.append(Mail("REQUEST", snap(ev) or {}, kept, organizer, "update"))
    _count_mail(work, who)
    return work


def _count_mail(work: Work, who: Who, now: float | None = None) -> None:
    """Counts the e-mails a save sends against the person's MAIL_CAP; refuses (CalendarError, 429)
    a save that sends an invitation or update past it, and logs the refusal."""
    n = sum(len(m.to) for m in work.mail)
    if not n:
        return
    asks = any(m.method == "REQUEST" for m in work.mail)
    at = time.time() if now is None else now
    with _SENT_LOCK:
        sent = [(t, k) for t, k in _SENT.get(who.uid, []) if at - t < MAIL_CAP[-1][0]]
        over = asks and any(sum(k for t, k in sent if at - t < span) + n > most for span, most in MAIL_CAP)
        if not over:
            sent.append((at, n))
        _SENT[who.uid] = sent
    if over:
        _log_capped(who.uid, n)
        raise CalendarError(429, MAIL_CAP_SAID, "calendar_mail_cap")


def _log_capped(uid: str, n: int) -> None:
    from backend.users_db import get_user_by_id, log_security_event

    logger.warning("[Calendar] invitation e-mails held: a person reached the sending cap (%d more asked)", n)
    try:
        username = str((get_user_by_id(uid) or {}).get("username") or "") or None
        details = {"sent": 0, "failed": n, "count": 0, "kinds": ["held"], "capped": True}
        log_security_event("calendar.invite_mail", "failure", actor_id=uid, actor_username=username, details=details)
    except (sqlite3.Error, OSError, ValueError):  # the activity line never changes the refusal
        logger.debug("[Calendar] a held invitation was not recorded in the security log", exc_info=True)


def deliver(works: list[Work], who: Who) -> None:
    """After the save: the people at home newly invited are told (bell, phone, their own route, by
    their Notification settings), and the e-mails go out in the background."""
    for work in works:
        if work.event is not None and work.told:
            tell(work.event, work.told, who)
    jobs = [m for w in works for m in w.mail]
    if jobs:
        calendar_imip.send_later(jobs, who.uid)


def tell(ev: dict[str, Any], people: list[str], who: Who) -> None:
    """Tells people at home they are invited: an invitation is a Calendar notification kind."""
    from backend import i18n
    from backend.services import calendar_reminders, notifications
    from backend.users_db import get_user_by_id

    inviter = cs.names().get(who.uid, "")
    zone = calendar_reminders.household_zone()
    for uid in people:
        try:
            user = get_user_by_id(uid) or {}
        except (sqlite3.Error, OSError, ValueError):
            continue
        if user.get("status") != "active":
            continue
        username = str(user.get("username") or "")
        lang = notifications.person_language(username)
        params = {"name": inviter, "title": str(ev.get("title") or "")}
        title = i18n.t("alert.cal_invite", "{name} invited you: {title}", params, lang)[:120]
        body = calendar_reminders.when_text(ev, zone, time.time(), lang)
        text = {"title_key": "alert.cal_invite", "params": params}
        try:
            notifications.tell_about_me(username, KIND, title, body, text=text, url=f"/#/calendar/{ev.get('date')}")
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("[Calendar] invitation not told: %s", one_line(e))
