"""Invitations by e-mail (iMIP, RFC 6047; ADR 0026 step 8): one message to each person invited from
outside the household, through Kiboto's own outgoing mail (Settings › Notifications), written by
Kiboto itself with Python's own email and smtplib (no outside library).

Each message is a short text in the household's language and the event as an iTIP object (RFC
5546: METHOD:REQUEST for an invitation or its update, METHOD:CANCEL when it is called off or the
person is taken off the list), both inline (text/calendar; method=...) and as invite.ics, so mail
apps show Yes / Maybe / No. The organizer (who made the event) is the ORGANIZER and the Reply-To,
with their account e-mail: answers go to them, and Kiboto tracks none. Each object names only the
organizer and that one person, so nobody invited by e-mail learns the other addresses; reminders
(VALARM) stay at home.

The sends run after the save, in the background (send_later); each one's result is kept with the
event (store["invite_mail"]: when, and whether it went) for the editor, and each batch writes one
line in the security log, which Activity shows: how many went and how many did not, never an
address or what the event says.
"""

from __future__ import annotations

import re
import smtplib
import sqlite3
import ssl
import threading
import time
import urllib.parse
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from typing import Any

from backend.config import logger
from backend.logging_config import one_line
from backend.services import calendar_store as cs
from backend.services import ical_items, ical_tz

EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
TIMEOUT = 20.0
SUBJECTS = {
    "invite": ("alert.cal_mail.subject_invite", "Invitation: {title}"),
    "update": ("alert.cal_mail.subject_update", "Changed: {title}"),
    "cancel": ("alert.cal_mail.subject_cancel", "Cancelled: {title}"),
}
OPENINGS = {
    "invite": ("alert.cal_mail.invite", "{name} invites you: {title}"),
    "update": ("alert.cal_mail.update", "{name} changed this event: {title}"),
    "cancel": ("alert.cal_mail.cancel", "{name} cancelled this event: {title}"),
}


def clean_email(value: Any) -> str:
    """An e-mail address as Kiboto keeps it (lower case), or "" when it is not one."""
    text = str(value or "").strip()
    if text.lower().startswith("mailto:"):
        text = urllib.parse.unquote(text[7:])
    text = text.strip().lower()
    return text if len(text) <= 254 and EMAIL_RE.match(text) else ""


def sender(cfg: dict[str, Any]) -> str:
    """The address Kiboto's own mail comes from: the From of the mail settings, else their user name."""
    for key in ("email_from", "smtp_user"):
        mail = clean_email(cfg.get(key))
        if mail:
            return mail
    return ""


def reply_to(uid: str) -> str:
    """The organizer's own account e-mail, where people invited by e-mail answer ("" when none)."""
    from backend.users_db import get_user_by_id

    try:
        return clean_email((get_user_by_id(uid) or {}).get("email"))
    except (sqlite3.Error, OSError, ValueError):
        return ""


# --- the message -------------------------------------------------------------------------------------


def _one_line(value: Any, limit: int = 200) -> str:
    return " ".join(str(value or "").split())[:limit]


def when_line(ev: dict[str, Any], zone_name: str) -> str:
    """When it is, in numbers every language reads: "2026-12-09 18:00–19:30 (Europe/Berlin)"."""
    day, end_day = str(ev.get("date") or ""), str(ev.get("end_date") or ev.get("date") or "")
    if not ev.get("time"):
        return day if end_day == day else f"{day} – {end_day}"
    end = str(ev.get("end_time") or "")
    span = f"{ev['time']}–{end}" if end_day == day else f"{ev['time']} – {end_day} {end}"
    return f"{day} {span} ({zone_name})"


def ics_text(job: Any, to: str, organizer: tuple[str, str], zone_name: str, now: float) -> str:
    """The iTIP object for one person: the organizer and that person only."""
    attendee = ("", f"mailto:{to}", "NEEDS-ACTION", job.method == "REQUEST")
    people = {"organizer": (organizer[0], f"mailto:{organizer[1]}"), "attendees": [attendee]}
    return ical_items.itip_text(job.event, job.method, people, zone_name, now)


def message(job: Any, to: str, organizer: tuple[str, str], from_addr: str, zone_name: str, now: float) -> EmailMessage:
    """One iMIP message: the text, the event inline (text/calendar; method=...) and as invite.ics."""
    from backend import i18n
    from backend.services import notifications

    lang = notifications.alert_language()
    name, reply = organizer
    ev = job.event
    params = {"name": name or reply, "title": _one_line(ev.get("title"), 120)}
    subject_key, subject = SUBJECTS[job.kind]
    open_key, opening = OPENINGS[job.kind]
    lines = [i18n.t(open_key, opening, params, lang), when_line(ev, zone_name)]
    if ev.get("location"):
        lines.append(i18n.t("alert.cal_mail.where", "Where: {place}", {"place": _one_line(ev["location"])}, lang))
    if job.method == "REQUEST":
        answer = "Answer from your calendar app, or write to {name} at {email}."
        lines += ["", i18n.t("alert.cal_mail.answer", answer, {"name": params["name"], "email": reply}, lang)]
    if ev.get("notes") and job.method == "REQUEST":
        lines += ["", str(ev["notes"])[:4096]]
    ics = ics_text(job, to, organizer, zone_name, now)
    msg = EmailMessage()
    msg["Subject"] = i18n.t(subject_key, subject, params, lang)[:200]
    msg["From"] = formataddr((f"{params['name']} · Kiboto", from_addr))
    msg["To"] = to
    msg["Reply-To"] = formataddr((params["name"], reply))
    msg["Date"] = formatdate(now)
    msg["Message-ID"] = make_msgid(domain=from_addr.rpartition("@")[2] or None)
    msg.set_content("\n".join(lines) + "\n")
    msg.add_alternative(ics, subtype="calendar", params={"method": job.method})
    msg.add_attachment(ics.encode("utf-8"), maintype="application", subtype="ics", filename="invite.ics")
    return msg


# --- sending -----------------------------------------------------------------------------------------


def _connect(cfg: dict[str, Any]) -> smtplib.SMTP:
    """A signed-in connection to the household's mail server, as the alert e-mails use it: TLS on
    port 465, STARTTLS on the others when encryption is on. The same check as the alert e-mails
    keeps it off loopback and cloud metadata addresses."""
    from backend.services import ssrf_guard

    host = str(cfg.get("smtp_host") or "").strip()
    ok, why = ssrf_guard.validate_mail_host(host)
    if not ok:
        raise OSError(f"mail server refused: {why}")
    port = int(cfg.get("smtp_port") or 587)
    if cfg.get("smtp_tls", True) and port == 465:
        conn: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=ssl.create_default_context())
    else:
        conn = smtplib.SMTP(host, port, timeout=TIMEOUT)
        if cfg.get("smtp_tls", True):
            conn.starttls(context=ssl.create_default_context())
    user = str(cfg.get("smtp_user") or "").strip()
    if user:
        conn.login(user, str(cfg.get("smtp_pass") or ""))
    return conn


def send(jobs: list[Any], by_uid: str, now: float | None = None) -> dict[str, int]:
    """Sends each job's messages over one connection; keeps each result with its event and writes one
    activity line. Returns {"sent": n, "failed": n}."""
    from backend.services import notifications

    now = time.time() if now is None else now
    cfg = notifications.load_notification_config()
    from_addr = sender(cfg)
    zone_name = ical_tz.household_zone_name()
    names = cs.names()
    results: list[tuple[str, str, str, bool]] = []  # event id, address, method, sent
    conn = None
    try:
        conn = _connect(cfg) if from_addr and any(j.to for j in jobs) else None
    except (OSError, smtplib.SMTPException, ValueError) as e:
        logger.warning("[Calendar] mail server not reached for invitations: %s", one_line(e))
    for job in jobs:
        reply = reply_to(job.organizer)
        organizer = (_one_line(names.get(job.organizer, ""), 80), reply)
        for to in job.to:
            ok = False
            if conn is not None and reply:
                try:
                    conn.send_message(message(job, to, organizer, from_addr, zone_name, now))
                    ok = True
                except (OSError, smtplib.SMTPException, ValueError) as e:
                    logger.warning("[Calendar] an invitation e-mail was not sent: %s", one_line(e))
            results.append((str(job.event.get("id") or ""), to, job.method, ok))
    if conn is not None:
        try:
            conn.quit()
        except (OSError, smtplib.SMTPException):
            logger.debug("[Calendar] the mail server's goodbye failed", exc_info=True)
    record(results, now)
    counts = {"sent": sum(1 for r in results if r[3]), "failed": sum(1 for r in results if not r[3])}
    log(by_uid, counts, sorted({j.kind for j in jobs}))
    return counts


def record(results: list[tuple[str, str, str, bool]], now: float) -> None:
    """Keeps when each invitation went (or that it did not) with its event, for the editor."""
    kept = [r for r in results if r[2] == "REQUEST" and r[0]]

    def change(store: dict[str, Any]) -> None:
        mail = store.setdefault("invite_mail", {})
        for ev_id, to, _method, ok in kept:
            mail.setdefault(ev_id, {})[to] = {"at": now, "ok": ok}
        live = {str(e.get("id")) for e in store.get("events", [])} | {
            str(d.get("id")) for d in store.get("deleted", [])
        }
        for ev_id in [k for k in mail if k not in live]:
            del mail[ev_id]

    try:
        cs.transact(change)
    except (OSError, ValueError) as e:
        logger.warning("[Calendar] invitation results not kept: %s", one_line(e))


def log(by_uid: str, counts: dict[str, int], kinds: list[str]) -> None:
    """One activity line: how many went and how many did not; no address, nothing the event says."""
    from backend.users_db import get_user_by_id, log_security_event

    try:
        username = str((get_user_by_id(by_uid) or {}).get("username") or "") or None
        status = "success" if not counts["failed"] else "failure"
        details = {**counts, "count": counts["sent"], "kinds": kinds}
        log_security_event("calendar.invite_mail", status, actor_id=by_uid, actor_username=username, details=details)
    except (sqlite3.Error, OSError, ValueError):  # the activity line never stops the sends it records
        logger.debug("[Calendar] invitation e-mails not recorded in the security log", exc_info=True)


def _in_background(work: Callable[[], object]) -> None:
    threading.Thread(target=work, name="calendar-imip", daemon=True).start()


RUN: Callable[[Callable[[], object]], None] = _in_background


def send_later(jobs: list[Any], by_uid: str) -> None:
    """Sends the jobs after the answer went back: a slow mail server never holds up the editor."""

    def work() -> None:
        try:
            send(jobs, by_uid)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error, smtplib.SMTPException):
            # a background send never takes the server down; the failure is logged
            logger.warning("[Calendar] invitation e-mails failed", exc_info=True)

    RUN(work)


def status(store: dict[str, Any], ev_id: str) -> dict[str, dict[str, Any]]:
    """Each outside address of an event: when its invitation went ("at") and whether it did ("ok")."""
    return dict((store.get("invite_mail") or {}).get(ev_id) or {})
