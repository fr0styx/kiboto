"""An administrator locked out gets back in from the console (E4).

    Kiboto OS:      sudo kiboto reset-admin [--user NAME] [--clear-2fa]
    The container:  docker exec -it kiboto python -m backend.reset_admin [--user NAME] [--clear-2fa]

Only someone at the machine itself can run it: root, or Kiboto's own account (the `kiboto` command
checks for root and then runs this as the account that owns the data folder, so no file of the
service ends up root's). The administrator gets a new one-time password, printed here, which Kiboto
asks them to change at the next sign-in; their sessions and API tokens end. A disabled account is
switched on again, and with --clear-2fa two-factor sign-in is turned off (a lost phone). The
security log records it.
"""

import argparse
import os
import secrets
import sys
import time
from typing import Any, TextIO

ADMIN_ROLES = ("superadmin", "admin")


def new_password() -> str:
    """A password the policy takes, easy to type from a screen: letters, digits and dashes."""
    from backend.password_policy import password_problem

    while True:
        candidate = f"Kb-{secrets.token_urlsafe(12)}-7a"
        if not password_problem(candidate):
            return candidate


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kiboto reset-admin",
        description="Gives an administrator a new one-time password, from the console.",
    )
    p.add_argument("--user", default="", help="the administrator's sign-in name (needed when there are several)")
    p.add_argument("--clear-2fa", action="store_true", help="also turn off their two-factor sign-in")
    p.add_argument("--note-for-root", default="", help=argparse.SUPPRESS)  # set by packaging/kiboto-cli.sh
    p.add_argument("--password-stdin", action="store_true", help=argparse.SUPPRESS)  # root made it (kiboto-cli.sh)
    return p


def allowed(euid: int, data_owner: int) -> str | None:
    """Why this process may not reset a password, or None. Root, or the account that owns the data."""
    if euid not in (0, data_owner):
        return (
            "Run this as root: on Kiboto OS `sudo kiboto reset-admin`, in the container "
            "`docker exec -it kiboto python -m backend.reset_admin`."
        )
    if euid == 0 and data_owner != 0:
        return (
            "Kiboto's data belongs to its own account, and root writing it could leave files the service "
            "cannot open. Use `sudo kiboto reset-admin`, which runs this as that account."
        )
    return None


def pick(admins: list[dict[str, Any]], name: str) -> tuple[dict[str, Any] | None, str]:
    """The administrator to reset, or None and why."""
    if name:
        for u in admins:
            if u["username"].lower() == name.lower():
                return u, ""
        return None, f"{name} is not an administrator here. Administrators: {', '.join(u['username'] for u in admins)}."
    if len(admins) == 1:
        return admins[0], ""
    if not admins:
        return None, "There is no administrator account."
    names = ", ".join(u["username"] for u in admins)
    return None, f"There are several administrators; say which with --user: {names}."


def _note_for_root(note: str, user_id: str) -> None:
    """Kiboto OS: `kiboto reset-admin` then copies this one password to the root service's own
    copy of the administrators' passwords (console_reset, as root), which
    checks the account against the one-time password it made."""
    if not note:
        return
    try:
        with open(note, "w", encoding="utf-8") as f:
            f.write(user_id)
    except OSError as e:
        sys.stderr.write(f"The root service was not told about the new password: {e}\n")


def _given_password(err: TextIO) -> str:
    """The one-time password root made (packaging/kiboto-cli.sh), so root keeps its own hash of it."""
    from backend.password_policy import password_problem

    given = sys.stdin.readline(256).strip()
    if not given or password_problem(given):
        err.write("The one-time password handed over is not one Kiboto takes.\n")
        return ""
    return given


def run(argv: list[str], out: TextIO = sys.stdout, err: TextIO = sys.stderr, euid: int | None = None) -> int:
    args = _parser().parse_args(argv)
    from backend import config
    from backend.users_db import (
        disable_user_mfa,
        list_users,
        log_security_event,
        note_sessions_ended,
        update_user_password,
        users_db_session,
    )

    why = allowed(os.geteuid() if euid is None else euid, os.stat(config.DATA_DIR).st_uid)
    if why:
        err.write(why + "\n")
        return 1
    admins = [u for u in list_users() if u.get("role_id") in ADMIN_ROLES]
    user, why = pick(admins, args.user.strip())
    if user is None:
        err.write(why + "\n")
        return 1
    password = _given_password(err) if args.password_stdin else new_password()
    if not password:
        return 1
    update_user_password(user["id"], password, revoke_tokens=True)
    with users_db_session() as conn:
        conn.execute(
            "UPDATE users SET must_change_password = 1, status = 'active', updated_at = ? WHERE id = ?",
            (time.time(), user["id"]),
        )
    note_sessions_ended()  # the running service still held their sessions in memory
    _note_for_root(args.note_for_root, user["id"])
    cleared = bool(args.clear_2fa and user.get("mfa_enabled") and disable_user_mfa(user["id"]))
    was_off = user.get("status", "active") != "active"
    log_security_event(
        "auth.console_reset",
        "warning",
        actor_username="console",
        details={"user": user["username"], "two_factor_cleared": cleared, "switched_on": was_off},
    )
    name = user["username"]
    out.write(f"The password of {name} is now: {password}\n")
    out.write("Sign in with it; Kiboto then asks for a new one. Their sessions and API tokens have ended.\n")
    if was_off:
        out.write(f"{name} was switched off and is on again.\n")
    if cleared:
        out.write(f"Two-factor sign-in is off for {name}; turn it on again in Security.\n")
    elif user.get("mfa_enabled"):
        out.write(f"{name} still has two-factor sign-in (add --clear-2fa if the phone is lost).\n")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
