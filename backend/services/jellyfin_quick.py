"""Sign in on a TV with Kiboto (mkt-u): Jellyfin's own Quick Connect, approved from Kiboto.

The household switch "Sign in on TVs with Kiboto" (Video settings › TV, administrators, off by default)
turns Quick Connect on in Jellyfin through its own API (the server configuration's
QuickConnectAvailable; Jellyfin has it on unless someone turned it off, and turning the switch off puts
back what Kiboto changed). While it is on, Kiboto keeps one Jellyfin account per person who may watch
(jellyfin_tv.wanted: adults, kids once an adult turned it on, never guests or helpers), with the
libraries and age limit mkt-i gives them. An account Kiboto makes gets a long random password that is
kept sealed like the other app secrets (secret_box; a key rotation seals it again) and is never shown,
sent to the page or logged. An account that was there before (made by mkt-i, or Jellyfin's own of the
same name) keeps its password until the person picks "Use codes for TVs" (that sets one only Kiboto
knows, and Jellyfin signs out what used the old one).

The TV shows a code in Jellyfin's sign-in (Quick Connect); the person types it in My account › TV.
Kiboto signs in to Jellyfin as that person with the kept password, calls Jellyfin's own
POST /QuickConnect/Authorize?code=… with that sign-in's token (so Jellyfin itself lets the code in for
that person only), and ends the sign-in. Codes are checked for shape (six digits), wrong codes are
rate-limited per person, and each approval is in Activity. No plugin, no new program, no host-door op.

Turning the switch off leaves the accounts (Kiboto keeps them in line with each person's rights and
turns them off when the person goes); an administrator can remove the ones only the switch made.
"""

from __future__ import annotations

import contextlib
import re
import secrets
import sqlite3
from typing import Any
from urllib.parse import quote

from backend import rate_limit, secret_box
from backend.config import logger
from backend.services import jellyfin_tv

CODE = re.compile(r"^[0-9]{6}$")  # Jellyfin's Quick Connect codes: six digits
FAILS, FAIL_WINDOW = 5, 600.0  # wrong codes a person may type in ten minutes


class WrongCode(ValueError):
    """No TV is waiting with that code (or it has run out); counted towards the limit."""


class TooMany(RuntimeError):
    """Too many wrong codes: `wait` seconds until the next try."""

    def __init__(self, wait: int):
        super().__init__(f"Too many wrong codes. Try again in {wait} seconds.")
        self.wait = wait


class NeedsCodes(RuntimeError):
    """Kiboto keeps no password for the person's account yet: "Use codes for TVs" first."""


def _log(event: str, actor: str, status: str = "success", details: dict[str, Any] | None = None) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, status, actor_username=actor or None, details=details or {})
    except (OSError, ValueError, TypeError, sqlite3.Error):  # the log never stops the change itself
        logger.debug("[TV] could not write the security log", exc_info=True)


# --- the household switch ---------------------------------------------------------------------------


def _quick_connect(client: jellyfin_tv.Client, on: bool) -> bool:
    """Sets Jellyfin's QuickConnectAvailable; True when it changed."""
    conf = client.call("GET", "/System/Configuration")
    if not isinstance(conf, dict):
        raise jellyfin_tv.JellyfinError("Jellyfin's settings could not be read.")
    if bool(conf.get("QuickConnectAvailable")) == on:
        return False
    client.call("POST", "/System/Configuration", body={**conf, "QuickConnectAvailable": on})
    return True


def set_household(on: bool, actor: str = "") -> None:
    """Turns "Sign in on TVs with Kiboto" on (Quick Connect on in Jellyfin, accounts made) or off
    (the accounts stay; Quick Connect goes back to how Kiboto found it)."""
    if on:
        client, _c = jellyfin_tv.signed_in()
        changed = _quick_connect(client, True)
        jellyfin_tv._update({"quick": True, **({"quick_was_off": True} if changed else {})})
        _log("videos.tv.quick_on", actor)
        try:
            jellyfin_tv.keep_everyone()
        except jellyfin_tv.JellyfinError as e:
            logger.info("[TV] the accounts for TV codes wait for the next round: %s", e)
        return
    if jellyfin_tv.settings().get("quick_was_off"):
        try:
            client, _c = jellyfin_tv.signed_in()
            _quick_connect(client, False)
        except jellyfin_tv.JellyfinError as e:
            logger.info("[TV] Quick Connect left on in Jellyfin: %s", e)
    jellyfin_tv._update({"quick": False, "quick_was_off": False})
    _log("videos.tv.quick_off", actor)


def _removable() -> list[str]:
    """People whose account only the switch keeps: never turned on by themselves or by an adult."""
    people = jellyfin_tv.settings()["people"]
    return sorted(n for n, r in people.items() if isinstance(r, dict) and r.get("qc") and r.get("on") is not True)


def household() -> dict[str, Any]:
    """The switch, and (when off) how many accounts only it kept, for Video settings › TV."""
    on = jellyfin_tv.quick_on()
    return {"quick": on, "quick_left": 0 if on else len(_removable())}


def remove_left(actor: str = "") -> int:
    """With the switch off: deletes the Jellyfin accounts Kiboto made only for it, and forgets the
    ones it linked (those stay in Jellyfin as they are). Never a Jellyfin administrator's account."""
    if jellyfin_tv.quick_on():
        raise PermissionError("Turn off Sign in on TVs with Kiboto first.")
    names = _removable()
    if not names:
        return 0
    client, _c = jellyfin_tv.signed_in()
    removed = 0
    for name in names:
        rec = jellyfin_tv.person(name)
        jf = str(rec.get("jf_id") or "")
        if rec.get("made") and jf:
            try:
                account = client.call("GET", f"/Users/{quote(jf, safe='')}") or {}
            except jellyfin_tv.Refused:
                raise
            except jellyfin_tv.JellyfinError:
                account = {}  # already gone in Jellyfin
            if account and not (account.get("Policy") or {}).get("IsAdministrator"):
                client.call("DELETE", f"/Users/{quote(jf, safe='')}")
                removed += 1
        jellyfin_tv._set_person(name, {"jf_id": "", "made": False, "qc": False, "qc_pw": ""})
    _log("videos.tv.quick_removed", actor, "success", {"accounts": removed})
    logger.info("[TV] Removed %d Jellyfin accounts kept for TV codes", removed)
    return removed


# --- one person -------------------------------------------------------------------------------------


def _kept_password(username: str) -> str:
    value = jellyfin_tv.person(username).get("qc_pw")
    if not isinstance(value, str) or not value:
        return ""
    try:
        return secret_box.unseal(value)
    except secret_box.SecretBoxError:
        logger.warning("[TV] a kept Jellyfin password could not be opened (was the secret key changed?)")
        return ""


def mine(username: str) -> dict[str, Any]:
    """My account › TV: whether the person can sign TVs in with a code, and whether Kiboto is ready to."""
    name = (username or "").lower()
    user = jellyfin_tv._users().get(name)
    rec = jellyfin_tv.person(name)
    linked = jellyfin_tv.wanted(name, user) and bool(rec.get("jf_id"))
    return {
        "quick": jellyfin_tv.quick_on() and jellyfin_tv.connected() and linked,
        "quick_ready": bool(rec.get("qc_pw")),
    }


def _own_account(client: jellyfin_tv.Client, username: str) -> dict[str, Any]:
    """The person's Jellyfin account, when they may sign TVs in with a code."""
    if not jellyfin_tv.quick_on():
        raise PermissionError("An administrator turns on Sign in on TVs with Kiboto in Video settings first.")
    rec = jellyfin_tv.person(username)
    if not rec.get("jf_id") or not jellyfin_tv.wanted(username, jellyfin_tv._users().get(username)):
        raise PermissionError("Turn on Use on the TV first.")
    account = client.call("GET", f"/Users/{quote(str(rec['jf_id']), safe='')}") or {}
    policy = account.get("Policy") or {}
    if policy.get("IsAdministrator"):
        raise PermissionError("This is a Jellyfin administrator's account: approve TV codes in Jellyfin itself.")
    if policy.get("IsDisabled") or not account.get("Name"):
        raise PermissionError("Your Jellyfin account is turned off.")
    return account


def use_codes(username: str) -> None:
    """Use codes for TVs: gives the person's account a password only Kiboto knows, kept sealed.
    Jellyfin signs out what used the old password; the person's own choice, on their click."""
    name = (username or "").lower()
    client, _c = jellyfin_tv.signed_in()
    account = _own_account(client, name)
    jf = str(account.get("Id") or jellyfin_tv.person(name)["jf_id"])
    password = secrets.token_urlsafe(32)
    body = {"NewPw": password, "ResetPassword": False}
    client.first("POST", ["/Users/Password", f"/Users/{quote(jf, safe='')}/Password"], params={"userId": jf}, body=body)
    jellyfin_tv._set_person(name, {"qc_pw": secret_box.seal(password), "qc": True})
    _log("videos.tv.quick_ready", name)


def _code(text: str) -> str:
    code = re.sub(r"[\s-]", "", str(text or ""))
    if not CODE.match(code):
        raise ValueError("Type the 6 digits the TV shows.")
    return code


def approve(username: str, text: str) -> None:
    """Lets the TV showing `text` in, signed in as this person and only as them (Jellyfin's own
    Quick Connect authorize, called with the person's own sign-in)."""
    name = (username or "").lower()
    code = _code(text)
    limit = f"jtv-code-fail:{name}"
    wait = rate_limit.waiting(limit, FAILS, FAIL_WINDOW)
    if wait:
        raise TooMany(wait)
    client, _c = jellyfin_tv.signed_in()
    account = _own_account(client, name)
    password = _kept_password(name)
    if not password:
        raise NeedsCodes("Choose Use codes for TVs first.")
    try:
        auth = jellyfin_tv.Client(client.base).call(
            "POST", "/Users/AuthenticateByName", body={"Username": account["Name"], "Pw": password}
        )
    except jellyfin_tv.Refused as e:
        jellyfin_tv._set_person(name, {"qc_pw": ""})  # changed in Jellyfin: no longer Kiboto's to use
        raise NeedsCodes("Your Jellyfin password was changed in Jellyfin. Choose Use codes for TVs again.") from e
    me = jellyfin_tv.Client(client.base, str((auth or {}).get("AccessToken") or ""))
    if not me.token or str(((auth or {}).get("User") or {}).get("Id") or "") != str(account.get("Id") or ""):
        _sign_out(me)
        raise jellyfin_tv.JellyfinError("Jellyfin did not sign in to your account.")
    _authorize(me, code, name, limit)
    _log("videos.tv.quick_code", name)
    logger.info("[TV] %s signed a TV in with a Quick Connect code", name)


def _sign_out(me: jellyfin_tv.Client) -> None:
    """Ends Kiboto's sign-in as the person: it is not kept."""
    if me.token:
        with contextlib.suppress(jellyfin_tv.JellyfinError):
            me.call("POST", "/Sessions/Logout")


def _authorize(me: jellyfin_tv.Client, code: str, name: str, limit: str) -> None:
    try:
        ok = me.call("POST", "/QuickConnect/Authorize", params={"code": code})
    except jellyfin_tv.Refused as e:
        raise jellyfin_tv.JellyfinError("Quick Connect is off in Jellyfin. An administrator turns it on.") from e
    except jellyfin_tv.JellyfinError as e:
        if not str(e).endswith("404."):
            raise
        ok = False
    finally:
        _sign_out(me)
    if ok is not True:
        rate_limit.hit(limit, FAILS, FAIL_WINDOW)
        _log("videos.tv.quick_code_wrong", name, "failure")
        raise WrongCode("No TV is waiting with that code. Check it, or start again on the TV.")
