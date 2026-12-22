"""A lost phone or tablet (Users decision 8, SET-19 stage 2): what an administrator may do for
someone else, and how it is recorded. The routes are in backend/api/auth.py (they need its
password check and lockout); they ask for the administrator's own password first.
"""

import sqlite3
import time
from typing import Any

from backend.config import logger

# what a session row may show an administrator: never its hash, only a short id to name it
SESSION_FIELDS = ("created_at", "last_active_at", "expires_at", "ip_address", "user_agent", "is_remembered")


def sessions_of(user_id: str) -> list[dict[str, Any]]:
    """Where the person is signed in, newest first."""
    from backend.users_db import list_user_sessions

    return [
        {"id": s["session_id_hash"][:12], **{k: s.get(k) for k in SESSION_FIELDS}} for s in list_user_sessions(user_id)
    ]


def carry_out(
    target: dict[str, Any],
    sign_out: bool,
    turn_off_two_step: bool,
    remove_passkeys: bool = False,
    by: tuple[str, str] = ("", ""),
) -> dict[str, Any]:
    """Signs the person out on every device and/or turns off their two-step code and/or removes
    their passkeys (a passkey on the lost phone still signs in). Signing out also removes their
    calendar phone passwords (A11-SEC-4): one on the lost phone would go on reading and changing
    their calendars, and skips two-step sign-in by design. The browsers and phones that get the
    person's alerts always stop getting them: the lost one among them would show alerts on its
    lock screen. The person allows alerts again on the devices they still have. `by`: the
    administrator's (id, user name), for the security log's line per phone password."""
    from backend.services import mfa_policy, passkeys, web_push
    from backend.users_db import disable_user_mfa, get_user_mfa, list_user_sessions, revoke_all_sessions_for_user

    ended = 0  # Kiboto's own sessions and the family portal's that ended with them
    phones: list[str] = []
    if sign_out:
        ended = len(list_user_sessions(target["id"]))
        ended += revoke_all_sessions_for_user(target["id"]) or 0
        phones = _remove_phones(target, by)
    two_step_off = False
    if turn_off_two_step and (get_user_mfa(target["id"]) or {}).get("mfa_enabled"):
        two_step_off = bool(disable_user_mfa(target["id"]))
        mfa_policy.forget(target["id"])
    passkeys_removed = 0
    if remove_passkeys:
        passkeys_removed = len(passkeys.list_for(target["id"]))
        ended += passkeys.forget_user(target["id"]) or 0  # the portal's sessions those passkeys opened
    alerts_removed = web_push.forget_person(str(target.get("username") or ""))
    return {
        "sessions_ended": ended,
        "two_step_off": two_step_off,
        "passkeys_removed": passkeys_removed,
        "alert_devices_removed": alerts_removed,
        "phone_passwords_removed": len(phones),
    }


def _remove_phones(target: dict[str, Any], by: tuple[str, str]) -> list[str]:
    """The person's phone passwords (calendars and music players) and music keys removed; one api_token.removed line
    each, as when the person removes one (api/calendar_phones.py, api/music_own.py)."""
    from backend.services import calendar_devices
    from backend.users_db import log_security_event

    names: list[str] = []
    for scope in (calendar_devices.SCOPE, calendar_devices.MUSIC_SCOPE, calendar_devices.KEY_SCOPE):
        went = calendar_devices.remove_all(target["id"], scope=scope)
        names += went
        for name in went:
            try:
                log_security_event(
                    "api_token.removed",
                    "success",
                    actor_id=by[0] or None,
                    actor_username=by[1] or None,
                    details={"name": name, "scopes": [scope], "target_user_id": target["id"]},
                )
            except (sqlite3.Error, OSError, ValueError):  # the audit log never stops the removal it records
                logger.debug("[Users] a removed phone password was not recorded in the security log", exc_info=True)
    return names


# what was done, one line each in the message to the person (alert.lost_device.<key>)
_CHANGES = (
    ("sessions_ended", "signed_out", "You were signed out on every device."),
    ("two_step_off", "two_step", "Your two-step sign-in was turned off, so you can set it up on a new phone."),
    (
        "passkeys_removed",
        "passkeys",
        "Your passkeys were removed, so you can add them again on the devices you still have.",
    ),
    (
        "alert_devices_removed",
        "alerts",
        "Alerts to your devices were stopped, so allow them again on the ones you still have.",
    ),
    (
        "phone_passwords_removed",
        "phones",
        "Your calendar phone passwords were removed, so set up calendar sync again on the phones you still have.",
    ),
)


def _notice(admin: str, done: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The message to the person in English and its text keys, so it reaches them in their own
    language (OS10-UI-8); ("", {}) when nothing was done."""
    from backend import i18n
    from backend.services.notifications import alert_text

    lines = [(f"alert.lost_device.{key}", english) for field, key, english in _CHANGES if done.get(field)]
    if not lines:
        return "", {}
    when = time.strftime("%Y-%m-%d %H:%M")
    english = "\n".join(f"- {line}" for _key, line in lines)
    message = f"{admin} changed how you sign in on {when}:\n{english}\nIf you did not ask for this, tell {admin}."
    changes = [i18n.ref(key, line) for key, line in lines]
    return message, alert_text("lost_device", admin=admin, when=when, changes=changes)


def record(target: dict[str, Any], admin_id: str, admin: str, ip: str, done: dict[str, Any]) -> bool:
    """The security log, the event log, and a word to the person. True when the person was told."""
    from backend.services.notifications import notify_person
    from backend.state import add_event, event_text
    from backend.users_db import log_security_event

    who = target.get("username", "")
    log_security_event(
        "user.lost_device",
        "success",
        actor_id=admin_id,
        actor_username=admin,
        actor_ip=ip,
        details={"target_user_id": target["id"], **done},
    )
    if done["sessions_ended"]:
        add_event(
            "warning",
            "Signed out everywhere",
            f"{admin} signed {who} out on every device.",
            event_text("lost_device_signed_out", admin=admin, user=who),
        )
    if done["two_step_off"]:
        add_event(
            "warning",
            "Two-step sign-in turned off",
            f"{admin} turned off two-step sign-in for {who}.",
            event_text("lost_device_two_step", admin=admin, user=who),
        )
    if done.get("passkeys_removed"):
        add_event(
            "warning",
            "Passkeys removed",
            f"{admin} removed the passkeys of {who}.",
            event_text("lost_device_passkeys", admin=admin, user=who),
        )
    message, text = _notice(admin, done)
    if not message:
        return False
    # it catches its own sending errors
    return bool(notify_person(who, "Your sign-in was changed", message, text=text))
