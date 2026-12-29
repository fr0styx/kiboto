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

# the Kind chips (Everything, Sign-ins, Files, Sharing, Settings, Apps, Kib, System) and Storage, which the
# Settings chip includes (CATEGORY_GROUPS): a syslog copy and a filter still name it
CATEGORIES = ("signins", "settings", "files", "sharing", "apps", "kib", "storage", "system")
CATEGORY_GROUPS: dict[str, tuple[str, ...]] = {"settings": ("settings", "storage")}

# area -> (English word, category)
AREAS: dict[str, tuple[str, str]] = {
    "accounts": ("sign-in and accounts", "signins"),
    "people": ("people and groups", "settings"),
    "security": ("security", "settings"),
    "network": ("network", "settings"),
    "notifications": ("notifications", "settings"),
    "connections": ("connections", "settings"),
    "desktop": ("the desktop", "settings"),
    "ai": ("Kib", "kib"),
    "family": ("family access", "settings"),
    "files": ("files", "files"),
    "media": ("photos and videos", "files"),
    "sharing": ("sharing", "sharing"),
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
    "sso-provider": "accounts",
    "invite": "accounts",
    "users": "people",
    "groups": "people",
    "invites": "people",
    "helpers": "people",
    "security": "security",
    "security-hub": "security",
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
    "federation": "connections",  # Friends' Kiboto (ADR 0028)
    "boxes": "connections",  # Manage several boxes (ADR 0030)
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
    "sync-hub": "files",
    "desktop-sync": "sharing",  # computers Syncthing keeps folders the same on (mkt-k)
    "cloud": "files",
    "calendar": "files",
    "contacts": "files",
    "monitor": "system",
    "notes": "files",
    "papers": "files",
    "docs": "files",
    "media": "media",
    "photos": "media",
    "videos": "media",
    "music": "media",
    "cast": "media",
    "watch": "media",
    "dlna": "media",
    "share-links": "sharing",
    "shared": "sharing",
    "samba": "sharing",
    "docker": "apps",
    "apps": "apps",
    "start-order": "apps",
    "cameras": "apps",  # who sees the Cameras window on Frigate (mkt-n)
    "app-widgets": "apps",
    "vms": "vms",
    "vm-desktop": "vms",
    "console-share": "vms",
    "containers": "vms",  # light machines (LXC containers) in Virtual Machines
    "netboot": "vms",  # install on a PC over the network (ADR 0032)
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
    "terminal": "system",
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
    ("POST", "/api/helpers"): ("helper_add", "Added a helper"),
    ("POST", "/api/helpers/{user_id}/more-time"): ("helper_more", "Gave a helper more time"),
    ("POST", "/api/helpers/{user_id}/end"): ("helper_end", "Ended a helper's time early"),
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
    ("POST", "/api/backup/app-restore/{app}"): ("app_restore", "Restored an app from a backup"),
    ("POST", "/api/system/reboot"): ("reboot", "Restarted this Kiboto"),
    ("POST", "/api/system/shutdown"): ("shutdown", "Shut down this Kiboto"),
    ("POST", "/api/system/restart-kiboto"): ("restart_kiboto", "Restarted Kiboto, not the machine"),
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
    ("POST", "/api/docker/updates/apply-all"): ("app_update_all", "Updated every app with an update"),
    ("POST", "/api/docker/system/prune/jobs"): ("app_prune", "Cleared out what apps no longer use"),
    ("POST", "/api/jobs/{job_id}/cancel"): ("job_cancel", "Stopped a task"),
    ("POST", "/api/jobs/{job_id}/start-now"): ("job_start_now", "Started a waiting job and woke its drives"),
    ("POST", "/api/jobs/{job_id}/pause"): ("job_pause", "Paused a job"),
    ("POST", "/api/jobs/{job_id}/resume"): ("job_resume", "Let a paused job go on"),
    ("POST", "/api/jobs/{job_id}/retry-skipped"): ("job_retry", "Ran the left-out part of a job again"),
    ("POST", "/api/watch/sessions"): ("watch_start", "Started watching together"),
    ("PUT", "/api/watch/sessions/{sid}"): ("watch_change", "Changed a watch-together session"),
    ("DELETE", "/api/watch/sessions/{sid}"): ("watch_end", "Ended a watch-together session"),
    ("POST", "/api/vms/{vm_id}/action"): ("vm_action", "Started, stopped or restarted a virtual machine"),
    ("PUT", "/api/vm-desktop"): ("remote_desktop", "Changed remote desktop sharing"),
    ("POST", "/api/fs/share-links"): ("link_add", "Made a share link"),
    ("DELETE", "/api/fs/share-links/{token}"): ("link_remove", "Removed a share link"),
}

# What a label says when the server refused the change: the person tried and was stopped. A refused
# change without one keeps its own words with a "Stopped" tag.
REFUSED: dict[str, tuple[str, str]] = {
    "signout_one": ("r_signout_one", "Tried to sign out a device"),
    "signout_others": ("r_signout_others", "Tried to sign out all other devices"),
    "firewall": ("r_firewall", "Tried to change the firewall and was stopped"),
    "user_add": ("r_user_add", "Tried to add a person and was stopped"),
    "user_remove": ("r_user_remove", "Tried to remove a person and was stopped"),
    "app_install": ("r_app_install", "Tried to install an app and was stopped"),
    "app_remove": ("r_app_remove", "Tried to remove an app and was stopped"),
    "share_add": ("r_share_add", "Tried to add a shared folder and was stopped"),
    "share_remove": ("r_share_remove", "Tried to remove a shared folder and was stopped"),
    "block_add": ("r_block_add", "Tried to block an address and was stopped"),
    "file_rename": ("r_file_rename", "Tried to rename a file and was stopped"),
    "file_delete": ("r_file_delete", "Tried to delete files and was stopped"),
    "s_folder_new": ("r_folder_new", "Tried to make a folder and was stopped"),
    "link_add": ("r_link_add", "Tried to share with a link and was stopped"),
}

# The same change with the names recorded at the time (change_record.detail): "Installed Jellyfin".
# {placeholders} are the detail's keys; an older entry, or one without them, keeps its plain words.
DETAILED: dict[str, tuple[str, str]] = {
    "app_install": ("d_app_install", "Installed {app}"),
    "app_remove": ("d_app_remove", "Removed {app}"),
    "app_restore": ("d_app_restore", "Restored {app} from a backup"),
    "share_add": ("d_share_add", "Added the shared folder {name}"),
    "share_remove": ("d_share_remove", "Removed the shared folder {name}"),
    "user_add": ("d_user_add", "Added {name}"),
    "user_remove": ("d_user_remove", "Removed {name}"),
    "helper_add": ("d_helper_add", "Added {name} as a helper"),
    "helper_more": ("d_helper_more", "Gave {name} more time as a helper"),
    "helper_end": ("d_helper_end", "Ended {name}'s access as a helper"),
    "link_add": ("d_link_add", "Shared “{name}” with a link"),
}

# A change without a label of its own says what it touched through the longest of these route starts
# that fits (the first parts of the path, by area), else "Changed <area> settings". (route start) ->
# (key, English); the interface translates the key as actlog.l.<key> like a label's.
SUBJECTS: dict[str, tuple[str, str]] = {
    "/api/auth/ldap": ("s_ldap", "Changed sign-in through a directory (LDAP)"),
    "/api/auth/oidc": ("s_sso", "Changed single sign-on"),
    "/api/auth/me": ("s_own_account", "Changed their own account"),
    "/api/auth/private-folder-pass": ("s_private_pass", "Changed their private folder password"),
    "/api/auth": ("s_signin", "Changed sign-in settings"),
    "/api/family-signin": ("s_family_signin", "Changed family sign-in"),
    "/api/users": ("s_person", "Changed a person's account"),
    "/api/groups": ("s_group", "Changed a group"),
    "/api/security/firewall": ("s_firewall", "Changed the firewall"),
    "/api/security/malware-scan": ("s_malware", "Changed the malware scan"),
    "/api/security": ("s_security", "Changed security settings"),
    "/api/tokens": ("s_token", "Changed an API token"),
    "/api/activity": ("s_activity", "Changed History settings"),
    "/api/network/remote-access": ("s_remote", "Changed access from away from home"),
    "/api/network/https": ("s_https", "Changed the HTTPS certificate"),
    "/api/network/mesh-vpn": ("s_vpn", "Changed the private network (VPN)"),
    "/api/network/family-access": ("s_family_outside", "Changed family access from outside"),
    "/api/network/family-portal": ("s_family_outside", "Changed family access from outside"),
    "/api/network/public-apps": ("s_public", "Changed what can be reached from outside"),
    "/api/network/public-links": ("s_public", "Changed what can be reached from outside"),
    "/api/network/ddns": ("s_ddns", "Changed the web address (DDNS)"),
    "/api/network/nas-name": ("s_nas_name", "Changed this Kiboto's name on the network"),
    "/api/network/short-address": ("s_short_address", "Changed the short address"),
    "/api/network/snmp": ("s_snmp", "Changed SNMP monitoring"),
    "/api/network/speedtest": ("s_speedtest", "Ran a speed test"),
    "/api/network": ("s_network", "Changed the network connection"),
    "/api/webdav": ("s_webdav", "Changed WebDAV"),
    "/api/sftp": ("s_sftp", "Changed SFTP"),
    "/api/notifications": ("s_notifications", "Changed notifications"),
    "/api/push": ("s_push", "Changed phone notifications"),
    "/api/integrations": ("s_integration", "Changed a connection to another service"),
    "/api/immich": ("s_immich", "Changed the Immich connection"),
    "/api/mcp": ("s_mcp", "Changed which apps may use Kib (MCP)"),
    "/api/ha": ("s_standby", "Changed the standby NAS"),
    "/api/fleet": ("s_fleet", "Changed the linked NAS devices"),
    "/api/wallpapers": ("s_wallpaper", "Changed the wallpaper"),
    "/api/start": ("s_start", "Changed the Start menu"),
    "/api/screen": ("s_screen", "Changed the screen settings"),
    "/api/ai/models": ("s_kib_models", "Changed Kib's models"),
    "/api/ai/conversations": ("s_kib_chat", "Changed a chat with Kib"),
    "/api/ai/index": ("s_kib_reads", "Changed what Kib can read"),
    "/api/ai/reindex": ("s_kib_reads", "Changed what Kib can read"),
    "/api/ai/folders": ("s_kib_reads", "Changed what Kib can read"),
    "/api/ai/folder": ("s_kib_reads", "Changed what Kib can read"),
    "/api/ai": ("s_kib", "Changed Kib settings"),
    "/api/family-filter": ("s_web_filter", "Changed the kids' web filter"),
    "/api/fs/trash": ("s_bin", "Changed the bin"),
    "/api/fs/share-links": ("s_share_link", "Changed a share link"),
    "/api/share-links": ("s_share_link", "Changed a share link"),
    "/api/fs/permissions": ("s_folder_rights", "Changed who can open a folder"),
    "/api/fs/transfers": ("s_copy_move", "Copied or moved files"),
    "/api/fs/transfer": ("s_copy_move", "Copied or moved files"),
    "/api/fs/archive": ("s_zip", "Made or opened a zip file"),
    "/api/fs/versions": ("s_version", "Restored an earlier version of a file"),
    "/api/fs": ("s_files", "Changed files"),
    "/api/mkdir": ("s_folder_new", "Made a folder"),
    "/api/copy": ("s_import", "Copied files from a drive or card"),
    "/api/sync": ("s_sync", "Changed a folder sync"),
    "/api/cloud": ("s_cloud", "Changed a cloud drive connection"),
    "/api/calendar": ("s_calendar", "Changed a calendar"),
    "/api/kept-copies": ("s_kept", "Changed kept copies"),
    "/api/photos/shared-albums": ("s_album", "Changed a shared album"),
    "/api/photos/faces": ("s_faces", "Changed people in Photos"),
    "/api/photos/people": ("s_faces", "Changed people in Photos"),
    "/api/photos": ("s_photos", "Changed Photos"),
    "/api/videos": ("s_videos", "Changed Cinema"),
    "/api/media": ("s_media", "Changed photo and video settings"),
    "/api/cast": ("s_cast", "Changed casting to a TV"),
    "/api/watch": ("s_watch", "Changed a watch-together session"),
    "/api/dlna": ("s_dlna", "Changed sharing with TVs (DLNA)"),
    "/api/storage/shares": ("s_share", "Changed a shared folder"),
    "/api/storage/share-access": ("s_share_rights", "Changed who can open shared folders"),
    "/api/samba": ("s_smb", "Changed the network share (SMB)"),
    "/api/docker/catalog": ("s_app_center", "Changed an app in Apps"),
    "/api/docker/stacks": ("s_stack", "Changed an app stack"),
    "/api/docker/updates": ("s_app_updates", "Changed app updates"),
    "/api/docker": ("s_app", "Changed an app"),
    "/api/apps": ("s_app", "Changed an app"),
    "/api/start-order": ("s_start_order", "Changed the order apps start in"),
    "/api/vms/backup-plans": ("s_vm_backup", "Changed a virtual machine backup"),
    "/api/vms/backups": ("s_vm_backup", "Changed a virtual machine backup"),
    "/api/vms/isos": ("s_isos", "Changed the ISO library"),
    "/api/vms": ("s_vm", "Changed a virtual machine"),
    "/api/vm-desktop": ("s_remote_desktop", "Changed remote desktop sharing"),
    "/api/console-share": ("s_remote_desktop", "Changed remote desktop sharing"),
    "/api/storage/pools": ("s_pool", "Changed a storage pool"),
    "/api/storage/replication": ("s_replica", "Changed a copy of folders to another NAS"),
    "/api/storage/scrub": ("s_scrub", "Changed the storage check (scrub)"),
    "/api/protection/scrub": ("s_scrub", "Changed the storage check (scrub)"),
    "/api/protection/scrub-schedule": ("s_scrub", "Changed the storage check (scrub)"),
    "/api/storage/system-disk": ("s_system_disk", "Changed the system disk"),
    "/api/snapshots": ("s_snapshots", "Changed snapshots"),
    "/api/encrypted-folders": ("s_encrypted", "Changed an encrypted folder"),
    "/api/tiering": ("s_tiering", "Changed fast and slow storage"),
    "/api/iscsi": ("s_iscsi", "Changed iSCSI disks"),
    "/api/drives/acks": ("s_drive_ack", "Marked a drive warning as known"),
    "/api/drives/burn-in": ("s_burn_in", "Started a check of a new drive"),
    "/api/drives/copy-to-spare": ("s_spare", "Changed copying to a spare drive"),
    "/api/drives/spare-copy": ("s_spare", "Changed copying to a spare drive"),
    "/api/drives": ("s_drive_health", "Changed drive health settings"),
    "/api/disk/smart_test": ("s_drive_test", "Started a drive test"),
    "/api/disk/locate": ("s_drive_light", "Lit up a drive bay"),
    "/api/disk_wake": ("s_drive_wake", "Woke a sleeping drive"),
    "/api/offsite": ("s_offsite", "Changed an off-site backup"),
    "/api/remotes": ("s_remote_dest", "Changed a backup destination"),
    "/api/backup": ("s_backup", "Changed backups"),
    "/api/system/machine/boot-environments": ("s_boot_copies", "Changed the copies from before updates"),
    "/api/system/disk/clean": ("s_disk_clean", "Cleaned up the system disk"),
    "/api/system/disk/pair/add": ("s_disk_add", "Added a second system disk"),
    "/api/system/disk/pair/remove": ("s_disk_remove", "Took one of two system disks away"),
    "/api/system/disk/pair/move": ("s_disk_move", "Moved Kiboto to another disk"),
    "/api/system/disk/pair/stop": ("s_disk_stop", "Stopped moving Kiboto to another disk"),
    "/api/system/reset": ("s_reset", "Set the settings to new"),
    "/api/system/reset/copy": ("s_reset_copy", "Copied the settings to the pools"),
    "/api/system/reset/cancel": ("s_reset_cancel", "Took back setting the settings to new"),
    "/api/system/disk/pair/leave": ("s_disk_leave", "Went on with one system disk"),
    "/api/system/disk": ("s_disk", "Changed the system disk's clean-up"),
    "/api/system/machine": ("s_machine", "Changed the machine's system settings"),
    "/api/system/host-set": ("s_os_updates", "Changed system updates"),
    "/api/system/updates": ("s_updates", "Changed Kiboto updates"),
    "/api/system/power-schedule": ("s_power", "Changed the power schedule"),
    "/api/power": ("s_power", "Changed the power schedule"),
    "/api/system/drive-sleep": ("s_drive_sleep", "Changed when drives sleep"),
    "/api/system/identity": ("s_identity", "Changed this Kiboto's name, time or language"),
    "/api/system/settings-copy": ("s_settings_copy", "Changed the settings copy"),
    "/api/scripts": ("s_scripts", "Changed a script"),
    "/api/events/clear": ("s_history_clear", "Cleared the history"),
    "/api/ups": ("s_ups", "Changed the UPS"),
    "/api/fans": ("s_fans", "Changed the fans"),
    "/api/lcd": ("s_display", "Changed the front display"),
    "/api/led": ("s_lights", "Changed the lights"),
    "/api/usb": ("s_usb", "Changed a USB device"),
    "/api/chassis": ("s_bays", "Changed the drive bay map"),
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
    ("POST", "/api/jobs/{job_id}/dismiss"): "a finished job taken off a person's list",
    ("POST", "/api/notifications/notifications/me/news/read"): "what a person has read in their bell",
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
    ("POST", "/api/fs/folder-sizes"): "reads folder sizes for the rows in view",
    ("POST", "/api/fs/recent"): "the person's own Recent list",
    ("POST", "/api/confirmations"): "asks for a confirmation: the change itself is recorded",
    ("POST", "/api/activity/unlock"): "a password to see the household's activity: the security log has it",
    ("POST", "/api/docker/stacks/{stack_name}/shown"): "an app's hidden passwords shown: the security log has it",
    (
        "POST",
        "/api/docker/containers/{container_id}/compose/shown",
    ): "an app's hidden passwords shown: the security log has it",
    (
        "POST",
        "/api/docker/containers/{container_id}/details/shown",
    ): "an app's hidden passwords shown: the security log has it",
    ("POST", "/api/docker/updates/check"): "a look for new app versions",
    ("POST", "/api/fs/duplicates/scan"): "a look for identical files",
    ("POST", "/api/screen/seen"): "someone looked at a warning the front screen held",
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


def subject_of(route: str) -> str:
    """The key of the longest SUBJECTS route start that fits the route; "" when none does."""
    parts = route_key(route).split("/")
    for n in range(len(parts), 2, -1):
        hit = SUBJECTS.get("/".join(parts[:n]))
        if hit:
            return hit[0]
    return ""


def category_of(area: str) -> str:
    """The Kind an area's changes show under, read when they are shown: older entries follow too."""
    return AREAS.get(area, AREAS["other"])[1]


def areas_in(category: str) -> list[str]:
    """The areas whose changes show under a Kind (Settings includes Storage)."""
    wanted = CATEGORY_GROUPS.get(category, (category,))
    return [a for a, (_w, c) in AREAS.items() if c in wanted]


def describe(method: str, route: str) -> tuple[str, str, str]:
    """(label key, area, category) of a change; the key is "" when the area's own words say it."""
    key = route_key(route)
    area = area_of(key)
    label = LABELS.get((method, key))
    category = AREAS[area][1]
    return (label[0] if label else ""), area, category


_TEXT = (
    {key: text for key, text in LABELS.values()}
    | {key: text for key, text in SUBJECTS.values()}
    | {key: text for key, text in REFUSED.values()}
)


def refused_key(label: str) -> str:
    """The key of what a refused change says ("Tried to sign out a device"), or ""."""
    hit = REFUSED.get(label)
    return hit[0] if hit else ""


def detailed(label: str, details: dict[str, object]) -> tuple[str, str]:
    """(key, English) of the change with its recorded names, or ("", "") when it has none."""
    hit = DETAILED.get(label)
    if not hit or not details:
        return "", ""
    try:
        return hit[0], hit[1].format(**{k: str(v) for k, v in details.items()})
    except (KeyError, IndexError, ValueError):
        return "", ""


def english(label: str, area: str) -> str:
    """The plain words of a change, in English (exports and syslog)."""
    if label in _TEXT:
        return _TEXT[label]
    if area not in AREAS or area == "other":
        return "Changed something"
    return f"Changed {AREAS[area][0]} settings" if area != "system" else "Changed a system setting"


def matching_starts(q: str) -> list[str]:
    """The SUBJECTS route starts whose English holds the words searched for."""
    q = q.lower()
    return [start for start, (_key, text) in SUBJECTS.items() if q in text.lower()]


def skipped(method: str, route: str) -> bool:
    return (method, route_key(route)) in SKIP
