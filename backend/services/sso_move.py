"""Move an app from Pocket ID to Kiboto's own sign-in, one app at a time (sso-5).

Pocket ID (family sign-in, family_signin) stays: moving is per app and an administrator's choice.
Nothing moves by itself, on upgrade or otherwise.

- **Look first.** `plan` says what a move would change, changing nothing: whether Kiboto writes the
  app's own sign-in settings (an App Center app it can set up, sso_apps) or the administrator pastes
  them (the issuer, a new client ID and secret, and the same return addresses the app had at Pocket
  ID), who may sign in afterwards (the people the app is shared with, ADR 0010, and administrators),
  and for each person whether apps are told a confirmed e-mail address. Accounts carry over only by
  such an address: Kiboto never turns on linking by e-mail or name in an app. The move itself is
  refused when anything in that answer changed since it was shown (`seen`).
- **Move.** Kiboto's client is made (or the app is turned on, as on its Who can open it sheet); the
  Pocket ID client is left as it is, so the app can go back.
- **Move back.** Kiboto's client goes and every sign-in it gave ends; an app Kiboto set up gets its
  sign-in settings back as they were (Pocket ID's). Pocket ID's client stays until the administrator
  removes it there (Disconnect), and moving back needs it.

Every move and move back is written to the security log; never a secret.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

from backend import config, helper_access
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import app_sso, family_signin, sso_apps, sso_clients, sso_store
from backend.services import sso_provider as op

APP, STEPS = "app", "steps"  # Kiboto writes the app's settings / the administrator pastes them


class MoveError(Exception):
    """A move that can't be done: the English sentence, a code the page words, the HTTP status."""

    def __init__(self, code: str, text: str, status: int = 409) -> None:
        super().__init__(text)
        self.code, self.status = code, status


# --- what Kiboto remembers (DATA_DIR/sso/moves.json) ----------------------------------------------


def _path() -> str:
    return os.path.join(config.DATA_DIR, "sso", "moves.json")


def moves() -> dict[str, dict[str, Any]]:
    """The apps moved (by Pocket ID preset key) whose Kiboto client is still there."""
    data = read_json(_path(), {})
    apps = data.get("apps") if isinstance(data, dict) else None
    out = {str(k): v for k, v in (apps or {}).items() if isinstance(v, dict) and k in family_signin.APPS}
    return {k: v for k, v in out.items() if sso_clients.get(str(v.get("client_id") or "")) is not None}


def _put(key: str, rec: dict[str, Any] | None) -> None:
    with locked_json(_path()):
        data = read_json(_path(), {})
        found = data.get("apps") if isinstance(data, dict) else None
        apps: dict[str, Any] = dict(found) if isinstance(found, dict) else {}
        if rec is None:
            apps.pop(key, None)
        else:
            apps[key] = rec
        atomic_write_json(_path(), {"apps": apps})


def status() -> dict[str, dict[str, Any]]:
    """For the family sign-in card: each moved app, how and when (no secret, no client hash)."""
    return {
        k: {"way": str(v.get("way") or ""), "client_id": str(v.get("client_id") or ""), "at": v.get("at")}
        for k, v in moves().items()
    }


# --- look first ----------------------------------------------------------------------------------


def _people(name: str) -> list[dict[str, Any]]:
    """Each active person (never a helper): may they open the app, and are apps told their address."""
    from backend.services import app_use
    from backend.users_db import get_user_by_id, list_users

    out = []
    for row in list_users():
        if row.get("status") != "active" or row.get("role_id") == helper_access.ROLE:
            continue
        user = get_user_by_id(str(row["id"])) or row
        who = app_use.person(str(user["id"]), str(user.get("username") or ""), list(user.get("scopes") or []))
        out.append(
            {
                "id": str(user["id"]),
                "name": str(user.get("display_name") or user.get("username") or ""),
                "may_open": bool(name) and app_use.may(who, name, "open"),
                "email_told": bool(op.email_claims(user, {}).get("email_verified")),
            }
        )
    return out


def _addresses(key: str) -> list[str]:
    """The return addresses the app had at Pocket ID: its presets on the app's HTTPS address."""
    url = family_signin.installed_apps().get(key, "")
    if not url.startswith("https://"):
        return []
    return [c if "://" in c else url + c for c in family_signin.APPS[key]["callbacks"]]


def _seen(p: dict[str, Any]) -> str:
    """A short fingerprint of what the page showed: the move goes ahead only for that."""
    keys = ("way", "issuer", "redirect_uris", "container", "pocket_client_id")
    return hashlib.sha256(json.dumps({k: p[k] for k in keys}, sort_keys=True).encode()).hexdigest()[:16]


def _checked(key: str) -> tuple[str, str, str]:
    """(Pocket ID's client, the app's container, the issuer), or MoveError."""
    if key not in family_signin.APPS:
        raise MoveError("unknown", "Kiboto has no sign-in preset for that app.", 404)
    pocket = str(family_signin.config()["clients"].get(key) or "")
    if not pocket:
        raise MoveError("not_connected", "That app doesn't sign in with Pocket ID.")
    if key in moves():
        raise MoveError("moved", "That app signs in with Kiboto already.")
    if not op.enabled():
        raise MoveError("sso_off", "Turn on sign-in to apps first.")
    issuer = op.issuer_now()
    if not issuer:
        raise MoveError("no_issuer", "There is no HTTPS address for apps to reach yet.")
    name = family_signin.app_name(key)
    if not name:
        raise MoveError("not_here", f"{family_signin.APPS[key]['name']} isn't running here.")
    if (sso_apps.record(name) or {}).get("on"):
        raise MoveError("moved", "That app signs in with Kiboto already.")
    return pocket, name, issuer


def plan(key: str, host: str = "") -> dict[str, Any]:
    """What moving this app would change; changes nothing."""
    pocket, name, issuer = _checked(key)
    ours = sso_apps.preview(name, host)
    way = APP if ours["writes"] else STEPS
    uris = list(ours["redirect_uris"]) if way == APP else _addresses(key)
    if not uris:
        raise MoveError("no_https", f"{family_signin.APPS[key]['name']} needs its HTTPS address first.")
    lets_in = (family_signin.config().get("modes") or {}).get(key, family_signin.FAMILY)
    out = {
        "app": key,
        "name": family_signin.APPS[key]["name"],
        "container": name,
        "way": way,
        "why_steps": "" if way == APP else str(ours["why"]),
        "issuer": issuer,
        "issuer_kind": app_sso.issuer_kind(issuer, op.available()),
        "discovery": f"{issuer}/.well-known/openid-configuration",
        "redirect_uris": uris,
        "pocket_client_id": pocket,
        "lets_in_before": lets_in,
        "people": _people(name),
    }
    out["seen"] = _seen(out)
    return out


# --- move, and back ------------------------------------------------------------------------------


def _extra(key: str) -> dict[str, Any]:
    """The catalog block's e-mail placeholder, refresh and role claim, when Kiboto has one for the app."""
    block = app_sso.catalog_block(key) or {}
    return {k: block[k] for k in sso_clients.MOVED_EXTRA if k in block}


def move(key: str, host: str, seen: str, by: str = "") -> dict[str, Any]:
    """Moves the app to Kiboto's sign-in (only as `seen` showed it). For an app the administrator sets
    up by hand the answer has the client secret, this once."""
    p = plan(key, host)
    if not seen or seen != p["seen"]:
        raise MoveError("changed", "Something changed since you looked: look at the move again.")
    rec: dict[str, Any] = {"way": p["way"], "container": p["container"], "pocket_client_id": p["pocket_client_id"], "at": time.time(), "by": by}  # fmt: skip
    answer = {k: p[k] for k in ("app", "name", "way", "issuer", "discovery")}
    if p["way"] == APP:
        try:
            st = sso_apps.turn_on(p["container"], host, by)
        except sso_apps.AppSsoError as e:
            raise MoveError(e.code, str(e), e.status) from e
        rec["client_id"] = st["client_id"]
        answer.update(client_id=st["client_id"], redirect_uris=st["redirect_uris"], unfinished=st["unfinished"])
    else:
        try:
            client, secret = sso_clients.add_moved(p["name"], p["container"], key, p["redirect_uris"], p["issuer"], extra=_extra(key), by=by)  # fmt: skip
        except sso_clients.ClientError as e:
            raise MoveError("bad_client", str(e)) from e
        rec["client_id"] = client["client_id"]
        where = family_signin.APPS[key]["where"]
        answer.update(client_id=client["client_id"], client_secret=secret, redirect_uris=client["redirect_uris"], where=where)  # fmt: skip
    _put(key, rec)
    op.log("sso.app.moved", "success", {"username": by} if by else None, app=p["container"], client_id=rec["client_id"], way=p["way"])  # fmt: skip
    return answer


def move_back(key: str, by: str = "") -> dict[str, Any]:
    """Back to Pocket ID: Kiboto's client and its sign-ins end; an app Kiboto set up gets its own
    sign-in settings back as they were. Needs Pocket ID's client, which the move left in place."""
    rec = moves().get(key)
    if rec is None:
        raise MoveError("not_moved", "That app wasn't moved to Kiboto's sign-in.", 404)
    pocket = str(family_signin.config()["clients"].get(key) or "")
    if not pocket:
        raise MoveError("pocket_gone", "Pocket ID's client for that app was removed: connect it to Pocket ID again first.")  # fmt: skip
    client_id = str(rec.get("client_id") or "")
    if rec.get("way") == APP:
        try:
            sso_apps.turn_off(str(rec.get("container") or ""), by)
        except sso_apps.AppSsoError as e:
            raise MoveError(e.code, str(e), e.status) from e
    if sso_clients.remove(client_id) is not None:
        sso_store.revoke_client(client_id)
    _put(key, None)
    op.log("sso.app.moved_back", "success", {"username": by} if by else None, app=rec.get("container"), client_id=client_id)  # fmt: skip
    issuer = str(family_signin.config().get("app_url") or "")
    logger.info("[SSO move] %s signs in with Pocket ID again", key)
    return {
        "app": key,
        "name": family_signin.APPS[key]["name"],
        "way": str(rec.get("way") or ""),
        "issuer": issuer,
        "client_id": pocket,
        "where": family_signin.APPS[key]["where"],
    }
