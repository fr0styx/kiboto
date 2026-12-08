"""What a change made through the API is called on the Activity screen (backend/services/change_record.py).

A route has a label of its own when it is one people look for ("Changed the firewall"); every other
change says which part of Kiboto it touched ("Changed storage"). The interface translates both by
their key (actlog.l.<key>, actlog.area.<area>); the English here goes into exports and syslog.

The routes Kiboto calls without anyone changing anything (a heartbeat, a search sent as POST, the
point a video stopped at) are left out by SKIP: each one names a real route (a test checks that).
A route that changes something only sometimes (the desktop offering the server its time zone at
sign-in) has a label and says so itself when it changed nothing (change_record.unchanged()).
"""

from __future__ import annotations

CATEGORIES = ("signins", "settings", "files", "apps", "storage", "system")

# area -> (English word, category)
AREAS: dict[str, tuple[str, str]] = {
    "accounts": ("sign-in and accounts", "signins"),
    "people": ("people and groups", "settings"),
    "security": ("security", "settings"),
    "network": ("network", "settings"),
    "notifications": ("notifications", "settings"),
    "connections": ("connections", "settings"),
    "desktop": ("the desktop", "settings"),
    "ai": ("Kib", "settings"),
    "family": ("family access", "settings"),
    "files": ("files", "files"),
    "media": ("photos and videos", "files"),
    "sharing": ("sharing", "files"),
    "apps": ("apps", "apps"),
    "vms": ("virtual machines", "apps"),
    "storage": ("storage", "storage"),
    "drives": ("drives", "storage"),
    "backup": ("backups", "storage"),
    "system": ("system settings", "system"),
    "hardware": ("hardware", "system"),
    "other": ("something", "system"),
}

# the first part of the path after /api/ -> area
SEGMENTS: dict[str, str] = {
    "auth": "accounts",
    "family-signin": "accounts",
    "invite": "accounts",
    "users": "people",
    "groups": "people",
    "invites": "people",
    "security": "security",
    "tokens": "security",
    "network": "network",
    "webdav": "network",
    "sftp": "network",
    "notifications": "notifications",
    "push": "notifications",
    "integrations": "connections",
    "immich": "connections",
    "mcp": "connections",
    "ha": "connections",
    "fleet": "connections",
    "layout": "desktop",
    "state": "desktop",
    "wallpapers": "desktop",
    "start": "desktop",  # the Start menu: default pins per role
    "screen": "desktop",
    "ai": "ai",
    "family-filter": "family",
    "fs": "files",
    "mkdir": "files",
    "copy": "files",
    "kept-copies": "files",
    "sync": "files",
    "cloud": "files",
    "calendar": "files",
    "media": "media",
    "photos": "media",
    "videos": "media",
    "cast": "media",
    "watch": "media",
    "dlna": "media",
    "share-links": "sharing",
    "shared": "sharing",
    "samba": "sharing",
    "docker": "apps",
    "apps": "apps",
    "start-order": "apps",
    "vms": "vms",
    "vm-desktop": "vms",
    "console-share": "vms",
    "storage": "storage",
    "snapshots": "storage",
    "encrypted-folders": "storage",
    "tiering": "storage",
    "protection": "storage",
    "iscsi": "storage",
    "drives": "drives",
    "disk": "drives",
    "disk_wake": "drives",
    "backup": "backup",
    "offsite": "backup",
    "remotes": "backup",
    "system": "system",
    "jobs": "system",
    "events": "system",
    "confirmations": "system",
    "scripts": "system",
    "metrics": "system",
    "activity": "security",
    "ups": "hardware",
    "power": "hardware",
    "fans": "hardware",
    "lcd": "hardware",
    "led": "hardware",
    "buttons": "hardware",
    "chassis": "hardware",
    "hardware": "hardware",
    "usb": "hardware",
    "csp-report": "other",
}

# (method, route) -> (key, English). The route is the template under /api (the /api/v1 alias is the same).
LABELS: dict[tuple[str, str], tuple[str, str]] = {
    ("POST", "/api/users"): ("user_add", "Added a person"),
    ("DELETE", "/api/users/{user_id}"): ("user_remove", "Removed a person"),
    ("PUT", "/api/users/{user_id}"): ("user_change", "Changed a person's account"),
    ("POST", "/api/users/{user_id}/password"): ("user_password", "Set someone's password"),
    ("POST", "/api/users/{user_id}/lost-device"): ("lost_device", "Marked a device as lost"),
    ("POST", "/api/users/{user_id}/erase-data"): ("user_erase", "Erased a person's data"),
    ("POST", "/api/users/admin/disable"): ("admin_off", "Turned off the default administrator"),
    ("PUT", "/api/groups/{name}"): ("group_change", "Changed a group"),
    ("DELETE", "/api/groups/{name}"): ("group_remove", "Removed a group"),
    ("POST", "/api/invites"): ("invite_add", "Made an invite link"),
    ("DELETE", "/api/invites/{invite_id}"): ("invite_remove", "Removed an invite link"),
    ("PUT", "/api/auth/me/profile"): ("profile_change", "Changed their name or e-mail address"),
    ("POST", "/api/auth/me/avatar"): ("avatar_set", "Changed their picture"),
    ("DELETE", "/api/auth/me/avatar"): ("avatar_remove", "Removed their picture"),
    ("DELETE", "/api/users/{user_id}/avatar"): ("avatar_reset", "Removed a kid's picture"),
    ("POST", "/api/auth/mfa/enable"): ("mfa_on", "Turned on two-step sign-in"),
    ("POST", "/api/auth/mfa/disable"): ("mfa_off", "Turned off two-step sign-in"),
    ("POST", "/api/auth/passkeys"): ("passkey_add", "Added a passkey"),
    ("DELETE", "/api/auth/passkeys/{pk_id}"): ("passkey_remove", "Removed a passkey"),
    ("DELETE", "/api/auth/sessions"): ("signout_others", "Signed out all other devices"),
    ("DELETE", "/api/auth/sessions/{session_id_hash}"): ("signout_one", "Signed out a device"),
    ("POST", "/api/tokens"): ("token_add", "Made an API token"),
    ("DELETE", "/api/tokens/{token_id}"): ("token_remove", "Removed an API token"),
    ("PUT", "/api/security/firewall"): ("firewall", "Changed the firewall"),
    ("POST", "/api/security/ip-blocks"): ("block_add", "Blocked an address"),
    ("DELETE", "/api/security/ip-blocks/{ip}"): ("block_remove", "Unblocked an address"),
    ("PUT", "/api/security/mfa-policy"): ("mfa_policy", "Changed who must use two-step sign-in"),
    ("PUT", "/api/security/ransomware"): ("guard", "Changed the ransomware guard"),
    ("POST", "/api/security/ransomware/unfreeze"): ("unfreeze", "Lifted the write freeze"),
    ("POST", "/api/security/rotate-secret-key"): ("rotate_key", "Replaced the secret key"),
    ("PUT", "/api/activity/syslog"): ("syslog", "Changed syslog forwarding"),
    ("POST", "/api/activity/syslog/test"): ("syslog_test", "Sent a test entry to the syslog server"),
    ("PUT", "/api/activity/alerts"): ("activity_alerts", "Changed the activity alerts"),
    ("POST", "/api/storage/shares"): ("share_add", "Added a shared folder"),
    ("DELETE", "/api/storage/shares/{name}"): ("share_remove", "Removed a shared folder"),
    ("POST", "/api/storage/pools"): ("pool_add", "Made a storage pool"),
    ("DELETE", "/api/storage/pools/{pool_id}"): ("pool_remove", "Disconnected a storage pool"),
    ("POST", "/api/storage/pools/{pool_id}/erase"): ("pool_erase", "Erased a storage pool"),
    ("POST", "/api/storage/pools/{pool_id}/replace"): ("drive_replace", "Replaced a drive"),
    ("POST", "/api/snapshots/{name}/restore"): ("snapshot_restore", "Restored from a snapshot"),
    ("POST", "/api/snapshots/{name}/rollback"): ("snapshot_rollback", "Rolled a folder back to a snapshot"),
    ("POST", "/api/backup/schedule"): ("backup_add", "Added a backup"),
    ("DELETE", "/api/backup/schedule/{job_id}"): ("backup_remove", "Removed a backup"),
    ("POST", "/api/backup/schedule/{job_id}/run"): ("backup_run", "Started a backup"),
    ("POST", "/api/system/reboot"): ("reboot", "Restarted the NAS"),
    ("POST", "/api/system/shutdown"): ("shutdown", "Shut down the NAS"),
    ("POST", "/api/system/updates/apply"): ("update", "Updated Kiboto"),
    ("POST", "/api/system/updates/revert"): ("update_revert", "Went back to the previous Kiboto"),
    ("POST", "/api/system/restore/apply"): ("restore_settings", "Restored settings from a backup"),
    # sent by an administrator's desktop at sign-in; recorded only the once it sets the zone
    # (the route says change_record.unchanged() otherwise): a server with none takes the browser's
    ("POST", "/api/system/identity/detected-timezone"): ("tz_detected", "Set the time zone from the browser"),
    ("POST", "/api/notifications/config"): ("notifications", "Changed notifications"),
    ("POST", "/api/docker/catalog/{app_id}/deploy"): ("app_install", "Installed an app"),
    ("DELETE", "/api/docker/containers/{container_id}"): ("app_remove", "Removed an app"),
    ("POST", "/api/docker/containers/{container_id}/action"): ("app_action", "Started, stopped or restarted an app"),
    ("POST", "/api/docker/containers/{container_id}/update-image"): ("app_update", "Updated an app"),
    ("POST", "/api/vms"): ("vm_add", "Made a virtual machine"),
    ("DELETE", "/api/vms/{vm_id}"): ("vm_remove", "Removed a virtual machine"),
    ("POST", "/api/vms/{vm_id}/start"): ("vm_start", "Started a virtual machine"),
    ("POST", "/api/vms/{vm_id}/stop"): ("vm_stop", "Stopped a virtual machine"),
    ("POST", "/api/fs/delete"): ("file_delete", "Deleted files"),
    ("POST", "/api/fs/rename"): ("file_rename", "Renamed a file"),
    ("POST", "/api/fs/upload/complete"): ("file_upload", "Uploaded a file"),
}

# Called without anyone changing anything: never recorded. (method, route) -> why.
SKIP: dict[tuple[str, str], str] = {
    ("POST", "/api/auth/login"): "a sign-in: the security log has it",
    ("POST", "/api/auth/logout"): "a sign-out: the security log has it",
    ("POST", "/api/auth/passkey/login"): "a sign-in: the security log has it",
    ("POST", "/api/auth/passkey/login/options"): "the first half of a passkey sign-in",
    ("POST", "/api/auth/passkeys/options"): "the first half of adding a passkey",
    ("POST", "/api/auth/mfa/challenge"): "a sign-in step: the security log has it",
    ("POST", "/api/auth/ticket"): "a short ticket for a stream or download",
    ("POST", "/api/auth/lock"): "the desktop locking itself",
    ("POST", "/api/auth/unlock"): "unlocking the desktop: the security log has failures",
    ("PUT", "/api/auth/me/preferences"): "what a person has seen and how their windows sit",
    ("POST", "/api/system/client-preferences"): "how a person's windows sit",
    ("POST", "/api/layout"): "where the windows sit",
    ("POST", "/api/state"): "the desktop saving its own state",
    ("PUT", "/api/docker/apps/layout"): "where the app icons sit",
    ("PUT", "/api/media/progress"): "where a video stopped",
    ("POST", "/api/media/online/lookup"): "a search sent as POST",
    ("POST", "/api/media/search"): "a search sent as POST",
    ("POST", "/api/media/ask"): "a question to Kib",
    ("POST", "/api/media/chat"): "a question to Kib",
    ("POST", "/api/media/chat/stream"): "a question to Kib",
    ("POST", "/api/media/organize/preview"): "a preview: nothing changes",
    ("POST", "/api/ai/ask"): "a question to Kib",
    ("POST", "/api/ai/chat"): "a question to Kib",
    ("POST", "/api/ai/chat/stream"): "a question to Kib",
    ("POST", "/api/ai/search"): "a search sent as POST",
    ("POST", "/api/ai/openai/chat/completions"): "an app asking Kib",
    ("POST", "/api/fs/checksum"): "reads a file",
    ("POST", "/api/fs/conflict-check"): "a look before a copy",
    ("POST", "/api/fs/subtitles/search"): "a search sent as POST",
    ("POST", "/api/fs/thumbs/prefetch"): "makes thumbnails ahead",
    ("POST", "/api/fs/upload/init"): "an upload starting: its end is recorded",
    ("POST", "/api/fs/upload/chunk"): "a piece of an upload: its end is recorded",
    ("POST", "/api/fs/upload/find"): "an upload looking for its earlier pieces",
    ("POST", "/api/fs/live/watch"): "a window following a folder",
    ("POST", "/api/fs/live/unwatch"): "a window following a folder",
    ("POST", "/api/fs/hls"): "a video stream starting",
    ("DELETE", "/api/fs/hls/{session}"): "a video stream ending",
    ("POST", "/api/family-filter/check"): "a look at an address",
    ("POST", "/api/docker/stacks/{stack_name}/preview"): "a preview: nothing changes",
    ("POST", "/api/docker/catalog/{app_id}/precheck"): "a look before an install",
    ("POST", "/api/sync/pairs/{pair_id}/preview"): "a preview: nothing changes",
    ("POST", "/api/network/diagnostics/ping"): "a network test",
    ("POST", "/api/network/diagnostics/dns"): "a network test",
    ("POST", "/api/vms/{vm_id}/desktop/ticket"): "a short ticket for a remote desktop",
    ("POST", "/api/vms/{vm_id}/console/token"): "a short ticket for a console",
    ("POST", "/api/watch/sessions/{sid}/chat"): "a chat line while watching together",
    ("POST", "/api/watch/sessions/{sid}/control"): "play and pause while watching together",
    ("POST", "/api/cast/sessions/{sid}/control"): "play and pause on a TV",
    ("POST", "/api/system/settings-copy/look"): "a look at a settings copy",
    ("POST", "/api/csp-report"): "a browser's report about the page",
}


def route_key(route: str) -> str:
    """The template under /api: the /api/v1 alias names the same route."""
    if route.startswith("/api/v1/"):
        return "/api/" + route[len("/api/v1/") :]
    if route.startswith("/redfish/v1/"):
        return "/redfish/" + route[len("/redfish/v1/") :]
    return route


def area_of(route: str) -> str:
    parts = route_key(route).split("/")
    if len(parts) > 1 and parts[1] == "redfish":
        return "hardware"
    seg = parts[2] if len(parts) > 2 and parts[1] == "api" else ""
    return SEGMENTS.get(seg, "other")


def describe(method: str, route: str) -> tuple[str, str, str]:
    """(label key, area, category) of a change; the key is "" when the area's own words say it."""
    key = route_key(route)
    area = area_of(key)
    label = LABELS.get((method, key))
    category = AREAS[area][1]
    return (label[0] if label else ""), area, category


_TEXT = {key: text for key, text in LABELS.values()}


def english(label: str, area: str) -> str:
    """The plain words of a change, in English (exports and syslog)."""
    return _TEXT.get(label) or f"Changed {AREAS.get(area, AREAS['other'])[0]}"


def skipped(method: str, route: str) -> bool:
    return (method, route_key(route)) in SKIP
