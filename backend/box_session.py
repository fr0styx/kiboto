"""A session opened from another box of the household (ADR 0030, batch M4: "Open Box B").

The console box asks this box for a single-use pass (`manage.pass`) for the person's linked account here
and opens this box's page with it in the fragment; the page posts it to /api/auth/box-pass and this box
makes a session for that account: not remembered, at most SECS (8 hours), and marked with the console
box's id (sessions.from_box). The pass counts as this box's second sign-in step only when the person
finished one on the console box in the last STEPPED_SECS (12 hours); otherwise an account with a second
step here signs in here the normal way.

In such a session the sensitive pages ask this box's own password first: every request that `refused()`
names is answered 403 CONFIRM (auth.session_hold) until the person confirms with their password here
(POST /api/auth/box-session/confirm), which ends the mark: from then on the session is as one signed in
here with the password, and still ends within its 8 hours. A console box that was taken over can open a
session for the people linked from it, but cannot reach people, passwords, keys, remote access, storage
that can be erased, terminals or screens here without a password it does not know.

This module is in the core layer and imports nothing of Kiboto's.
"""

from __future__ import annotations

import re
from typing import Any

SECS = 8 * 3600  # a session opened from another box ends after this, whatever it is used for
STEPPED_SECS = 12 * 3600  # a second step finished on the console box this recently counts here
CONFIRM = "box_session_confirm"  # the answer's error: the page asks the password and sends it again
CONFIRM_TEXT = "This session was opened from another box. Confirm with your password on this box first."
# how a session was signed in, as auth's sign-in names it: a second step was finished
SECOND_STEPS = frozenset({"totp", "recovery_code", "passkey"})

# Refused whatever the method: keys shown, terminals and screens. "{x}" stands for one part of the address.
ANY = (
    "/api/system/machine/key",
    "/api/storage/replication/key",
    "/api/offsite/repos/{x}/key",
    "/api/terminal",
    "/api/docker/containers/{x}/exec",
    "/api/docker/containers/{x}/terminal",
    "/api/containers/{x}/screen",
    "/api/containers/{x}/desktop",
    "/api/vms/{x}/console",
    "/api/vms/{x}/console-shares",
    "/api/vms/{x}/serial",
    "/api/vms/{x}/desktop",
    "/api/vms/{x}/spice",
    "/api/vm-desktop",
    "/api/console-share",
)

# Refused for a change (anything but a read): what ADR 0030 keeps on this box's own pages.
CHANGES = (
    # people, roles, passwords, second steps, passkeys, sign-in, keys for programs
    "/api/users",
    "/api/roles",
    "/api/groups",
    "/api/invites",
    "/api/helpers",
    "/api/tokens",
    "/api/ai/apps/keys",
    "/api/auth/mfa",
    "/api/auth/passkeys",
    "/api/auth/ldap",
    "/api/auth/me/smb-password",
    "/api/auth/private-folder-pass",
    "/api/family-signin",
    "/api/sftp/users",
    # passwords and links that let a phone, a TV or another program in without this box's password
    "/api/music/own/passwords",
    "/api/music/phone/me/password",
    "/api/videos/tv/me/password",
    "/api/calendar/phones",
    # encryption keys, unlocking and locking
    "/api/encrypted-folders",
    "/api/storage/encrypted-shares",
    "/api/notes/locked",
    # light machines (containers)
    "/api/containers",
    # firewall, remote access, Headscale, sign-in for apps, what apps may do on the machine
    "/api/security",
    "/api/network/remote-access",
    "/api/network/mesh-vpn",
    "/api/network/zero-vpn",
    "/api/network/headscale",
    "/api/network/family-portal",
    "/api/network/family-access",
    "/api/network/public-links",
    "/api/network/public-apps",
    "/api/network/https",
    "/api/network/ddns",
    "/api/sso-provider",
    "/api/system/machine/ssh-admin",
    "/api/docker/apps/{x}/access",
    "/api/docker/app-center/access",
    # other boxes: giving watch or manage, linking, opening another box from here, updating them all
    "/api/federation",
    "/api/boxes/switch",
    "/api/boxes/managers",
    "/api/boxes/link-accept",
    "/api/boxes/{x}/open",
    "/api/boxes/{x}/link",
    "/api/boxes/all/update",
    "/api/boxes/pairing",
    # storage that can be erased, snapshots, shared folders, restores and resets
    "/api/storage/pools",
    "/api/storage/media-pools",
    "/api/storage/drives/erase",
    "/api/storage/shares",
    "/api/drives/{x}/burn-in/erase",
    "/api/snapshots",
    "/api/system/restore",
    "/api/system/settings-copy",
    "/api/system/machine/restored-settings",
    "/api/offsite/repos",
    "/api/storage/replication",
    "/api/backup/app-restore",
    "/api/users/{x}/erase-data",
)
READS = frozenset({"GET", "HEAD", "OPTIONS"})


def _pattern(template: str) -> re.Pattern[str]:
    body = "/".join("[^/]+" if part.startswith("{") else re.escape(part) for part in template.split("/"))
    return re.compile(f"^{body}(?:/.*)?$")


_ANY = tuple(_pattern(p) for p in ANY)
_CHANGES = tuple(_pattern(p) for p in CHANGES)


def normal(path: str) -> str:
    """The address as the rules read it: /api/v1/... as /api/..., without a trailing slash."""
    p = str(path or "")
    if p == "/api/v1" or p.startswith("/api/v1/"):
        p = "/api" + p[len("/api/v1") :]
    return p.rstrip("/") or "/"


def opened_from(sess: Any) -> str:
    """The id of the box a session was opened from and not yet confirmed here; "" for any other."""
    return str(sess.get("from_box") or "") if isinstance(sess, dict) else ""


def sensitive(method: str, path: str) -> bool:
    """Whether a request is one that a session opened from another box may make only after the
    password here."""
    p, m = normal(path), str(method or "").upper()
    if any(r.match(p) for r in _ANY):
        return True
    return m not in READS and any(r.match(p) for r in _CHANGES)


def refused(method: str, path: str, sess: Any) -> bool:
    """A request of a session opened from another box, not yet confirmed here, to a sensitive page."""
    return bool(opened_from(sess)) and str(method or "").upper() != "OPTIONS" and sensitive(method, path)


def stepped(sess: Any, now: float) -> bool:
    """Whether a session here finished a second sign-in step in the last STEPPED_SECS: a session signed
    in with a code, a recovery code or a passkey, and never one opened from another box."""
    if not isinstance(sess, dict) or sess.get("from_box"):
        return False
    try:
        at = float(sess.get("stepped_at") or 0)
    except (TypeError, ValueError):
        return False
    return at > 0 and 0 <= now - at <= STEPPED_SECS
