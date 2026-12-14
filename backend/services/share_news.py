"""Someone shares a folder with me (notifcv-b): who is newly given a shared folder hears of it.

When an administrator gives a person a shared folder (Files' sharing of a folder, or the people chosen
when a folder is made), that person gets a push on their phones by their own choices for "Someone
shares a folder with me" (notif_prefs, kind files_shared), and their ntfy topic and e-mail when they
ticked those. A kid's phone that an adult added gets these too. Nobody is told of their own change.
"""

from typing import Any

LEVELS = ("read", "write")


def newly_given(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[str]]:
    """{username: [shared folders]} each person may open in `after` and could not by name in `before`
    (share_access configs; only the people named on a folder, never a household default)."""
    out: dict[str, list[str]] = {}
    old_shares = before.get("shares") or {}
    for share, entry in (after.get("shares") or {}).items():
        old = ((old_shares.get(share) or {}).get("users") or {}) if isinstance(old_shares.get(share), dict) else {}
        for user, level in ((entry or {}).get("users") or {}).items():
            if level in LEVELS and old.get(user) not in LEVELS:
                out.setdefault(str(user), []).append(str(share))
    return out


def name_of(username: str) -> str:
    """The name people know someone by (their display name, else their user name)."""
    from backend.services.notif_prefs import user_of

    return str((user_of(username) or {}).get("display_name") or username)


def tell(given: dict[str, list[str]], by_username: str) -> list[str]:
    """Tells each person of the folders now shared with them; who was told."""
    from backend.services.notifications import alert_text, tell_about_me

    by_name = name_of(by_username)
    told = []
    for user, shares in given.items():
        if not user or user == by_username.lower():
            continue
        for share in shares[:5]:
            tell_about_me(
                user,
                "files_shared",
                "A folder was shared with you",
                f"{by_name} shared “{share}” with you.",
                "info",
                text=alert_text("folder_shared", by=by_name, folder=share),
                url="/#/files",
            )
        told.append(user)
    return told
