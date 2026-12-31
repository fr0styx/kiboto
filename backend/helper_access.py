"""Helper accounts (mkt-g): a sign-in for a trusted person (the family's tech, a repair person) that
stops working at a set time, at most a week ahead.

A helper may look at the machine's state and logs (drive health, activity, jobs, the notifications
they're shown, the settings pages), change a few settings of how the machine runs (fans, front
panel and light, UPS, time, power profile) and start or restart apps. A helper may never do
anything with people, roles, passwords, sign-in rules, API keys or helper accounts; delete
anything; open anyone's files, photos, videos, calendars or chats; use a terminal or a machine's
screen; restore settings or start an update.

The rules are enforced for every request by ``refusal()``, which auth.session_hold asks before a
helper's request reaches a route (the /api middleware, the WebDAV portal and websockets):

1. ``NEVER``: places a helper is refused whatever the method;
2. a change (POST, PUT, PATCH, DELETE, or any other method) only on the small ``ALLOWED_CHANGES``
   list, by route;
3. a read only inside ``READ_AREAS``.

Everything else is refused, so a route added later is closed to helpers until someone puts it on a
list (tests/test_mktg_helper_access.py walks every route of the app). The role's own scopes only
read; on a request that passed these rules, require_scope lends ``LENT`` (the settings pages ask
for system:config), so no other code that reads a person's scopes (who opens which app, who
manages files) ever sees a helper as an administrator.

The end time is checked on every request too (users_db.validate_user_session): a session ends the
moment its helper's time is over, not only at the next sign-in.

This module is in the core layer and imports nothing of Kiboto's.
"""

from __future__ import annotations

import re
import time
from typing import Any

ROLE = "helper"
HOUR = 3600
# how long a helper may stay: the choices the page offers, and the most from now (a week)
LENGTHS = {"1h": HOUR, "24h": 24 * HOUR, "3d": 72 * HOUR, "7d": 168 * HOUR}
DEFAULT_LENGTH = "24h"
LONGEST = LENGTHS["7d"]
REFUSED = "helper_refused"
REFUSED_TEXT = "Helpers can't do this. An administrator can."
ENDED = "helper_ended"
ENDED_TEXT = "This helper's time is over. An administrator can give more time."
KEPT = "helper_role"  # the people routes neither make a helper nor change a helper's role
KEPT_TEXT = "Helpers are added with Add a helper, and keep the helper role."

# The role: reads only. What a helper may change comes from the lists below, never from the role.
SCOPES = ["system:view", "hardware:read", "logs:read", "audit:read", "storage:read", "containers:read"]
ROLE_RECORD = {
    "id": ROLE,
    "name": "Helper",
    "description": "For a limited time: sees status and logs, changes a few settings, restarts apps; "
    "never people, passwords, deletions, files or the terminal",
    "scopes": SCOPES,
    "is_system": 1,
}

# Lent by require_scope on a request these rules let through, and only there.
LENT = frozenset({"system:config", "hardware:fans", "hardware:rgb", "containers:write"})
# what a helper may do with an app through /api/docker/containers/{id}/action (checked in the route)
APP_ACTIONS = ("start", "restart")

# 1. Refused whatever the method: people and sign-in, everyone's files and media, terminals and
# screens, restoring and updating, keys. "{x}" stands for one part of the address.
NEVER = (
    # people, roles, passwords, sign-in rules, API keys, helper accounts
    "/api/users",
    "/api/roles",
    "/api/groups",
    "/api/invites",
    "/api/invite",
    "/api/tokens",
    "/api/helpers",
    "/api/auth/users-list",
    "/api/auth/mfa",
    "/api/auth/passkeys",
    "/api/auth/me/smb-password",
    "/api/auth/me/profile",
    "/api/auth/me/avatar",
    "/api/auth/private-folder-pass",
    "/api/auth/oidc",
    "/api/auth/ldap",
    "/api/security",
    "/api/security-hub",
    "/api/family-signin",
    "/api/family-filter",
    "/api/encrypted-folders",
    "/api/push",
    "/api/sftp/users",
    "/api/system/machine/ssh-admin",
    "/api/system/security-posture",
    "/api/network/remote-access",
    "/api/network/mesh-vpn",
    "/api/network/zero-vpn",
    "/api/network/family-portal",
    "/api/network/family-access",
    "/api/network/public-links",
    "/api/network/public-apps",
    # files, photos, videos, music, calendars, chats: anyone's content
    "/api/fs",
    "/api/browse",
    "/api/mkdir",
    "/api/shared",
    "/api/share-links",
    "/api/photos",
    "/api/videos",
    "/api/media",
    "/api/ai",
    "/api/mcp",
    "/api/calendar",
    "/api/contacts",
    "/api/notes",
    "/api/papers",
    "/api/sync-hub",
    "/api/docs",
    "/api/immich",
    "/api/cast",
    "/api/watch",
    "/api/snapshots",
    "/api/kept-copies",
    "/api/copy",
    "/api/cloud",
    "/api/remotes",
    "/api/sync",
    "/api/storage/analysis",
    "/api/storage/damaged-files",
    "/api/storage/share-access",
    "/api/storage/disks/{x}/detach",
    "/api/storage/disks/rescan",
    "/api/backup/apps",
    "/api/offsite/repos",
    # terminals and screens
    "/api/docker/containers/{x}/exec",
    "/api/docker/containers/{x}/terminal",
    "/api/terminal",
    "/api/vms/{x}/console",
    "/api/vms/{x}/serial",
    "/api/vms/{x}/desktop",
    "/api/vms/{x}/spice",
    "/api/vms/{x}/screenshot",
    "/api/vms/{x}/agent",
    "/api/vms/{x}/connection-info",
    "/api/vms/{x}/console-shares",
    "/api/vm-desktop",
    "/api/console-share",
    # what apps keep secret (their settings, passwords in their set-up)
    "/api/docker/containers/{x}/compose",
    "/api/docker/containers/{x}/details",
    "/api/docker/apps/{x}/git",
    "/api/docker/apps/{x}/access",
    "/api/docker/app-center/access",
    # restoring settings, updates and releases, the machine's keys and start-up
    "/api/system/restore",
    "/api/system/backup",
    "/api/system/settings-copy",
    "/api/system/updates",
    "/api/system/update-watch",
    "/api/system/machine/key",
    "/api/system/machine/boot-environments",
    "/api/system/machine/services",
    "/api/system/machine/log",
    "/api/system/machine/logins",
    "/api/system/disk",
    "/api/system/machine/restored-settings",
    "/api/system/host-set",
    "/api/system/diagnostics-bundle",
    "/api/system/reboot",
    "/api/system/shutdown",
    "/api/system/restart-kiboto",
    "/api/storage/replication/key",
    "/api/network/https",
    "/api/network/ddns",
    "/api/network/snmp",
    # pages that show a stored password on purpose (the UPS server's monitor password for a PC)
    "/api/ups/nut-server/client",
    # other doors in: the file portal and the hardware management API
    "/webdav",
    "/redfish",
)

# 2. The changes a helper may make, by route (method, address). Kept small on purpose.
ALLOWED_CHANGES = (
    # their own sign-in, page and bell
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/lock"),
    ("POST", "/api/auth/unlock"),
    ("POST", "/api/auth/ticket"),
    ("POST", "/api/confirmations"),
    ("PUT", "/api/auth/me/preferences"),
    ("POST", "/api/notifications/notifications/me/news/read"),
    ("POST", "/api/activity/unlock"),
    ("POST", "/api/screen/seen"),
    # start or restart an app (other actions refused in the route: APP_ACTIONS)
    ("POST", "/api/docker/containers/{container_id}/action"),
    # settings of how the machine runs
    ("PUT", "/api/system/machine/ntp"),
    ("POST", "/api/system/identity/detected-timezone"),
    ("PUT", "/api/system/machine/power-profile"),
    ("POST", "/api/power/comes-back"),
    ("POST", "/api/fans"),
    ("PUT", "/api/fans/quiet-night"),
    ("PUT", "/api/fans/board"),
    ("POST", "/api/fans/presets/{preset_name}/apply"),
    ("POST", "/api/led"),
    ("POST", "/api/lcd/page"),
    ("POST", "/api/lcd/cycle"),
    ("PUT", "/api/lcd/splash"),
    ("POST", "/api/screen"),
    ("POST", "/api/buttons"),
    ("POST", "/api/ups/config"),
    ("POST", "/api/ups/discover"),
    ("POST", "/api/ups/test-connection"),
    ("PUT", "/api/ups/energy/rated-power"),
    ("PUT", "/api/ups/energy/price"),
    ("POST", "/api/notifications/test"),
)

# 3. Where a helper may read (GET, HEAD, OPTIONS): status, logs and the settings pages.
READ_AREAS = (
    "/api/auth/me",
    "/api/auth/avatar",
    "/api/auth/avatar-presets",
    "/api/auth/sessions",
    "/api/auth/audit",
    "/api/stats",
    "/api/history",
    "/api/health",
    "/api/metrics",
    "/api/monitor",
    "/api/setup/checklist",
    "/api/system",
    "/api/storage",
    "/api/drives",
    "/api/disk_detail",
    "/api/disk",
    "/api/chassis",
    "/api/hardware",
    "/api/usb",
    "/api/fans",
    "/api/led",
    "/api/lcd",
    "/api/lcd_status",
    "/api/screen",
    "/api/buttons",
    "/api/ups",
    "/api/power",
    "/api/activity",
    "/api/jobs",
    "/api/notifications",
    "/api/docker",
    "/api/apps",
    "/api/start-order",
    "/api/start",
    "/api/layout",
    "/api/wallpaper_url",
    "/api/wallpapers",
    "/api/network",
    "/api/samba",
    "/api/webdav",
    "/api/sftp",
    "/api/dlna",
    "/api/tiering",
    "/api/protection",
    "/api/backup",
    "/api/offsite",
    "/api/vms",
    "/api/ha",
    "/api/unraid",
)
READS = frozenset({"GET", "HEAD", "OPTIONS"})


def _pattern(template: str, whole: bool) -> re.Pattern[str]:
    body = "/".join("[^/]+" if part.startswith("{") else re.escape(part) for part in template.split("/"))
    return re.compile(f"^{body}$" if whole else f"^{body}(?:/.*)?$")


_NEVER = tuple(_pattern(p, whole=False) for p in NEVER)
_CHANGES = tuple((m, _pattern(p, whole=True)) for m, p in ALLOWED_CHANGES)
_READS = tuple(_pattern(p, whole=False) for p in READ_AREAS)


def normal(path: str) -> str:
    """The address as the rules read it: /api/v1/... as /api/..., without a trailing slash."""
    p = str(path or "")
    if p == "/api/v1" or p.startswith("/api/v1/"):
        p = "/api" + p[len("/api/v1") :]
    return p.rstrip("/") or "/"


def is_helper(sess: Any) -> bool:
    """A session, principal or account of a helper."""
    if isinstance(sess, dict):
        return sess.get("role_id") == ROLE
    return getattr(sess, "role_id", None) == ROLE


def never(path: str) -> bool:
    p = normal(path)
    return any(r.match(p) for r in _NEVER)


def refusal(method: str, path: str) -> str | None:
    """None when a helper may make this request, else why not ("never", "change" or "read")."""
    p, m = normal(path), str(method or "").upper()
    if any(r.match(p) for r in _NEVER):
        return "never"
    if m in READS:
        return None if any(r.match(p) for r in _READS) else "read"
    return None if any(m == cm and r.match(p) for cm, r in _CHANGES) else "change"


def lends(sess: Any, required: tuple[str, ...] | list[str], method: str, path: str) -> bool:
    """Whether require_scope lets a helper's request through on a scope it does not hold: only one
    of LENT, and only on a request refusal() allows."""
    return is_helper(sess) and any(s in LENT for s in required) and refusal(method, path) is None


def area(path: str) -> str:
    """The first two parts of an address, for the security log: never a file name or an id."""
    return "/".join(normal(path).split("/")[:3])[:60]


def time_over(ends_at: Any, now: float | None = None) -> bool:
    """A helper's end time has come (or there is none: a helper without one never signs in)."""
    try:
        ends = float(ends_at or 0)
    except (TypeError, ValueError):
        return True
    return ends <= (time.time() if now is None else now)


def length_secs(choice: str) -> int:
    """Seconds of a length the page offers ("1h", "24h", "3d", "7d"); ValueError for anything else."""
    if choice not in LENGTHS:
        raise ValueError(f"A helper stays 1 hour, 24 hours, 3 days or 7 days, not '{choice}'.")
    return LENGTHS[choice]
