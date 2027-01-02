"""
Kiboto API Package
Aggregates all modular sub-routers into api_router.
"""

from fastapi import APIRouter

from backend.api import fed_folders as fed_folders_api  # shared folders with friends' boxes (ADR 0028 F6)
from backend.api.activity import router as activity_router
from backend.api.ai_apps import router as ai_apps_router
from backend.api.ai_conversations import router as ai_conversations_router
from backend.api.ai_pack import router as ai_pack_router
from backend.api.app_access import router as app_access_router
from backend.api.app_center import router as app_center_router
from backend.api.app_git import router as app_git_router
from backend.api.app_scan import router as app_scan_router
from backend.api.app_scan_fixes import router as app_scan_fixes_router
from backend.api.app_use import router as app_use_router
from backend.api.app_widgets import router as app_widgets_router
from backend.api.auth import router as auth_router
from backend.api.avatars import router as avatars_router
from backend.api.backup import router as backup_router
from backend.api.boxes import router as boxes_router
from backend.api.calendar import router as calendar_router
from backend.api.calendar_app import router as calendar_app_router
from backend.api.calendar_phones import router as calendar_phones_router
from backend.api.cameras import router as cameras_router
from backend.api.cast import router as cast_router
from backend.api.catalog import router as catalog_router
from backend.api.chassis import router as chassis_router
from backend.api.cloud_folders import router as cloud_folders_router
from backend.api.console_share import router as console_share_router
from backend.api.contacts_app import router as contacts_app_router
from backend.api.containers import router as containers_router
from backend.api.damaged_files import router as damaged_files_router
from backend.api.ddns import router as ddns_router
from backend.api.desktop_lock import router as desktop_lock_router
from backend.api.desktop_sync import router as desktop_sync_router
from backend.api.diagnostics import router as diagnostics_router
from backend.api.dlna import router as dlna_router
from backend.api.docker import router as docker_router
from backend.api.docs_app import router as docs_app_router
from backend.api.drive_check import router as drive_check_router
from backend.api.drives import router as drives_router
from backend.api.duplicate_files import router as duplicate_files_router
from backend.api.editor import router as editor_router  # noqa: E402
from backend.api.editor_live import router as editor_live_router  # noqa: E402
from backend.api.encrypted_convert import router as encrypted_convert_router
from backend.api.encrypted_folders import router as encrypted_folders_router
from backend.api.encrypted_share_people import router as encrypted_share_people_router
from backend.api.encrypted_shares import router as encrypted_shares_router
from backend.api.family_access import router as family_access_router
from backend.api.family_filter import router as family_filter_router
from backend.api.family_signin import router as family_signin_router
from backend.api.fans import router as fans_router
from backend.api.fed_albums import router as fed_albums_router
from backend.api.fed_backup import router as fed_backup_router
from backend.api.fed_calendar import router as fed_calendar_router
from backend.api.fed_restore import router as fed_restore_router
from backend.api.federation import router as federation_router
from backend.api.file_versions import router as file_versions_router  # noqa: E402
from backend.api.files.photos import router as photos_router
from backend.api.firewall import router as firewall_router
from backend.api.fleet import router as fleet_router
from backend.api.fs import router as fs_router
from backend.api.ha import router as ha_router
from backend.api.headscale_devices import router as headscale_devices_router
from backend.api.headscale_setup import router as headscale_setup_router
from backend.api.heat_shutdown import router as heat_shutdown_router
from backend.api.helpers import router as helpers_router  # noqa: E402
from backend.api.home_assistant import router as home_assistant_router
from backend.api.host_integration import router as host_integration_router
from backend.api.https import router as https_router
from backend.api.hw_helper import router as hw_helper_router  # noqa: E402
from backend.api.immich import router as immich_router  # noqa: E402
from backend.api.invites import router as invites_router  # noqa: E402
from backend.api.iscsi import router as iscsi_router
from backend.api.jellyfin_tv import router as jellyfin_tv_router
from backend.api.jobs import router as jobs_router  # noqa: E402
from backend.api.kib_paperwork import router as kib_paperwork_router
from backend.api.led import router as led_router
from backend.api.machine import router as machine_router
from backend.api.malware_scan import router as malware_scan_router
from backend.api.mcp import router as mcp_router
from backend.api.media import router as media_router
from backend.api.media_pools import router as media_pools_router
from backend.api.media_progress import router as media_progress_router
from backend.api.metrics import router as metrics_router
from backend.api.monitor import router as monitor_router
from backend.api.music import router as music_router
from backend.api.music_own import router as music_own_router
from backend.api.my_profile import router as my_profile_router
from backend.api.nas_name import router as nas_name_router
from backend.api.navidrome_phone import router as navidrome_phone_router
from backend.api.netboot import router as netboot_router
from backend.api.network import router as network_router
from backend.api.night_restart import router as night_restart_router
from backend.api.notes import router as notes_router
from backend.api.notes_locked import router as notes_locked_router
from backend.api.notification_alerts import router as notification_alerts_router
from backend.api.notifications import router as notifications_router
from backend.api.offsite import router as offsite_router  # noqa: E402
from backend.api.oidc import ldap_router
from backend.api.oidc import router as oidc_router
from backend.api.papers import router as papers_router
from backend.api.papers_mail import router as papers_mail_router
from backend.api.passkeys import router as passkeys_router  # noqa: E402
from backend.api.pc_backup import router as pc_backup_router
from backend.api.photo_import import router as photo_import_router
from backend.api.photos_app import router as photos_app_router
from backend.api.portal_admin import router as portal_admin_router
from backend.api.power_schedule import router as power_schedule_router
from backend.api.protection import router as protection_router
from backend.api.public_links import router as public_links_router
from backend.api.push import router as push_router
from backend.api.remotes import router as remotes_router
from backend.api.replication import router as replication_router
from backend.api.samba import router as samba_router
from backend.api.security import router as security_router
from backend.api.security_hub import router as security_hub_router
from backend.api.services_log import router as services_log_router
from backend.api.setup import router as setup_router  # noqa: E402
from backend.api.sftp import router as sftp_router
from backend.api.snapshots import router as snapshots_router  # noqa: E402
from backend.api.snmp import router as snmp_router
from backend.api.spare_copy import router as spare_copy_router
from backend.api.speedtest import router as speedtest_router
from backend.api.sso_provider import router as sso_provider_router
from backend.api.start_menu import router as start_menu_router
from backend.api.start_order import router as start_order_router
from backend.api.start_page import router as start_page_router
from backend.api.stats import router as stats_router
from backend.api.storage import router as storage_router
from backend.api.sync_hub import router as sync_hub_router
from backend.api.system import router as system_router
from backend.api.system_disk import router as system_disk_router
from backend.api.system_reset import router as system_reset_router
from backend.api.terminal import router as terminal_router
from backend.api.tiering import router as tiering_router
from backend.api.update_watch import router as update_watch_router
from backend.api.ups import router as ups_router
from backend.api.user_data import router as user_data_router
from backend.api.user_scripts import router as user_scripts_router
from backend.api.videos import router as videos_router
from backend.api.videos_gpu import router as videos_gpu_router
from backend.api.videos_intros import router as videos_intros_router
from backend.api.videos_lists import router as videos_lists_router
from backend.api.videos_offline import router as videos_offline_router
from backend.api.videos_online import router as videos_online_router
from backend.api.vm_backup_plans import router as vm_backup_plans_router
from backend.api.vm_compact import router as vm_compact_router
from backend.api.vm_copy_out import router as vm_copy_out_router
from backend.api.vm_desktop import router as vm_desktop_router
from backend.api.vm_household import router as vm_household_router
from backend.api.vm_move import router as vm_move_router
from backend.api.vm_page import router as vm_page_router
from backend.api.vms import router as vms_router
from backend.api.vms_more import router as vms_more_router
from backend.api.wallpapers import router as wallpapers_router
from backend.api.webdav import router as webdav_router

api_router = APIRouter()
api_router.include_router(jobs_router)
api_router.include_router(setup_router)
api_router.include_router(snapshots_router)
api_router.include_router(file_versions_router)
api_router.include_router(editor_router)
api_router.include_router(editor_live_router)
api_router.include_router(damaged_files_router)
api_router.include_router(offsite_router)
api_router.include_router(passkeys_router)
api_router.include_router(invites_router)
api_router.include_router(helpers_router)  # helper accounts (mkt-g)
api_router.include_router(immich_router)
api_router.include_router(auth_router)
api_router.include_router(avatars_router)
api_router.include_router(my_profile_router)
api_router.include_router(desktop_lock_router)  # the lock screen, held by the server
api_router.include_router(user_data_router)
api_router.include_router(protection_router)
api_router.include_router(oidc_router)
api_router.include_router(ldap_router)
api_router.include_router(mcp_router)
api_router.include_router(push_router)
api_router.include_router(stats_router)
api_router.include_router(fans_router)
api_router.include_router(led_router)
api_router.include_router(drives_router)
api_router.include_router(wallpapers_router)
api_router.include_router(system_router)
api_router.include_router(terminal_router)
api_router.include_router(contacts_app_router)
api_router.include_router(notes_locked_router)  # before /notes/{note_id}/...: locked notebooks (later-notes)
api_router.include_router(notes_router)
api_router.include_router(papers_mail_router)  # before /papers/{paper_id}: From e-mail (later-papers)
api_router.include_router(papers_router)
api_router.include_router(sync_hub_router)
api_router.include_router(docs_app_router)
api_router.include_router(docker_router)
api_router.include_router(app_access_router)  # per-app access: home, private network, public link
api_router.include_router(app_center_router)  # App Center's settings and Ask to install
api_router.include_router(app_git_router)  # apps that follow a Git repository (ADR 0011)
api_router.include_router(start_order_router)  # one start order for apps and machines (ADR 0012)
api_router.include_router(app_use_router)  # each person's own apps (ADR 0010)
api_router.include_router(app_widgets_router)  # desktop widgets that apps offer, sandboxed (mkt-o)
api_router.include_router(start_menu_router)  # the household's Start menu settings: default pins per role
api_router.include_router(catalog_router)
api_router.include_router(fs_router)
api_router.include_router(duplicate_files_router)  # File Explorer's Free up space (D3)
api_router.include_router(photos_router)  # the picture viewer
api_router.include_router(diagnostics_router)
api_router.include_router(notifications_router)
api_router.include_router(notification_alerts_router)
api_router.include_router(metrics_router)
api_router.include_router(monitor_router)
api_router.include_router(backup_router)
api_router.include_router(pc_backup_router)  # Backup › Computers on the catalog's UrBackup (mkt-f)
api_router.include_router(chassis_router)
api_router.include_router(storage_router)
api_router.include_router(webdav_router)
api_router.include_router(remotes_router)
api_router.include_router(cloud_folders_router)  # ADR 0021: cloud folders and other servers in Files
api_router.include_router(samba_router)
api_router.include_router(security_router)
api_router.include_router(security_hub_router)
api_router.include_router(activity_router)  # the Activity screen, My activity, syslog and alerts
api_router.include_router(ups_router)
api_router.include_router(network_router)
api_router.include_router(headscale_setup_router)  # own Headscale: router checks, phone test (hs-2)
api_router.include_router(headscale_devices_router)  # own Headscale: people's devices (hs-4)
api_router.include_router(replication_router)
api_router.include_router(family_filter_router)
api_router.include_router(encrypted_folders_router)
api_router.include_router(encrypted_shares_router)
api_router.include_router(encrypted_share_people_router)  # who opens one, own passwords
api_router.include_router(encrypted_convert_router)  # a shared folder encrypted by copying (fconv-1)
api_router.include_router(media_router)
api_router.include_router(media_progress_router)  # the video player's progress, next episode, outside services
api_router.include_router(jellyfin_tv_router)  # Videos › TV and My account › TV on Jellyfin (mkt-i)
api_router.include_router(desktop_sync_router)  # Sync with your computer on Syncthing (mkt-k)
api_router.include_router(navidrome_phone_router)  # Music on your phone on Navidrome (mkt-l)
api_router.include_router(music_router)  # First-party Music web app API
api_router.include_router(music_own_router)  # Kiboto's own music server: switch and phone passwords (mkt-s)
api_router.include_router(cameras_router)  # the Cameras window on Frigate (mkt-n)
api_router.include_router(videos_router)  # the Videos app's home, posters and captions by Kib
api_router.include_router(videos_lists_router)  # the Videos app's marks and lists
api_router.include_router(videos_online_router)  # Videos online details, age limits, subtitles
api_router.include_router(videos_offline_router)  # Videos: copies to watch offline
api_router.include_router(videos_gpu_router)  # Videos: converting on the graphics chip
api_router.include_router(videos_intros_router)  # Videos: Skip intro marks and finding intros
api_router.include_router(photo_import_router)  # NFEAT-3
api_router.include_router(photos_app_router)  # the Photos app
api_router.include_router(fed_albums_router)  # albums shared with friends' boxes (ADR 0028 F9)
api_router.include_router(nas_name_router)  # NFEAT-8
api_router.include_router(services_log_router)  # Kiboto OS: its services and the log
api_router.include_router(machine_router)  # a machine of its own: clock and SSH
api_router.include_router(system_reset_router)  # Kiboto OS: settings to new
api_router.include_router(system_disk_router)  # Kiboto OS: what is on its disk, and the clean-up
api_router.include_router(public_links_router)  # NFEAT-2
api_router.include_router(portal_admin_router)  # the family portal, owner side (ADR 0007)
api_router.include_router(family_access_router)  # NFEAT-1
api_router.include_router(fleet_router)  # RES-9
api_router.include_router(federation_router)  # Friends' Kiboto (ADR 0028)
api_router.include_router(fed_folders_api.router)  # Friends' Kiboto: shared folders (F6)
api_router.include_router(boxes_router)  # Manage several boxes (ADR 0030)
api_router.include_router(ha_router)  # high availability: the link between two boxes
api_router.include_router(family_signin_router)  # NFEAT-6
api_router.include_router(sso_provider_router)  # Kiboto's own sign-in for apps (OpenID Connect provider, sso-1)
api_router.include_router(malware_scan_router)  # NFEAT-11
api_router.include_router(app_scan_router)  # ADR 0009: known weaknesses in app images
api_router.include_router(app_scan_fixes_router)  # later-security: suggested fixes from the scan
api_router.include_router(home_assistant_router)  # RES-5
api_router.include_router(host_integration_router)
api_router.include_router(hw_helper_router)
api_router.include_router(sftp_router)
api_router.include_router(vms_more_router)  # before vms: /vms/networks ahead of /vms/{vm_id}
api_router.include_router(vm_backup_plans_router)  # before vms: /vms/backup-plans ahead of /vms/{vm_id}
api_router.include_router(vm_household_router)  # before vms: /vms/household ahead of /vms/{vm_id}
api_router.include_router(containers_router)  # light machines (LXC containers), administrators only
api_router.include_router(netboot_router)  # install on a PC over the network (ADR 0032), administrators only
api_router.include_router(vm_page_router)  # a machine page's usage ranges and Undo changes
api_router.include_router(vm_move_router)  # Where machines live › Change, and the save note
api_router.include_router(vm_compact_router)  # Free N GB on a machine's Disk fact
api_router.include_router(vm_copy_out_router)  # Copy files out of a running machine
api_router.include_router(vms_router)
api_router.include_router(console_share_router)  # console share links (ADR 0016)
api_router.include_router(vm_desktop_router)  # remote desktop and the SPICE file (ADR 0017)
api_router.include_router(ai_conversations_router)
api_router.include_router(ai_apps_router)  # COMP-07
api_router.include_router(ai_pack_router)  # AI-40
api_router.include_router(kib_paperwork_router)  # Kib's Paperwork view
api_router.include_router(start_page_router)  # the start page kept by the browser
api_router.include_router(calendar_router)
api_router.include_router(calendar_app_router)  # Calendar's own calendars, events, tasks (calcv-a)
api_router.include_router(fed_calendar_router)  # calendars shared with friends' boxes (ADR 0028 F8)
api_router.include_router(fed_backup_router)  # friends' backups: space given, backups on friends' boxes (ADR 0028 F4)
api_router.include_router(fed_restore_router)  # the friend backup code and restoring from a friend (ADR 0028 F5)
api_router.include_router(calendar_phones_router)  # phone passwords and the household switch (ADR 0026)
api_router.include_router(cast_router)  # casting to TVs and speakers on the home network (off by default)
api_router.include_router(dlna_router)  # the DLNA media server for TVs at home (off by default)

__all__ = [
    "api_router",
    "auth_router",
    "avatars_router",
    "my_profile_router",
    "stats_router",
    "fans_router",
    "led_router",
    "drives_router",
    "notification_alerts_router",
    "notifications_router",
    "wallpapers_router",
    "system_router",
    "docker_router",
    "app_access_router",
    "app_center_router",
    "app_git_router",
    "app_use_router",
    "app_widgets_router",
    "catalog_router",
    "fs_router",
    "diagnostics_router",
    "metrics_router",
    "monitor_router",
    "backup_router",
    "chassis_router",
    "storage_router",
    "webdav_router",
    "remotes_router",
    "cloud_folders_router",
    "samba_router",
    "ups_router",
    "network_router",
    "headscale_setup_router",
    "headscale_devices_router",
    "replication_router",
    "family_filter_router",
    "encrypted_folders_router",
    "encrypted_shares_router",
    "encrypted_share_people_router",
    "encrypted_convert_router",
    "media_router",
    "media_progress_router",
    "videos_router",
    "videos_lists_router",
    "videos_gpu_router",
    "videos_offline_router",
    "videos_intros_router",
    "videos_online_router",
    "photo_import_router",
    "photos_app_router",
    "machine_router",
    "services_log_router",
    "system_disk_router",
    "system_reset_router",
    "nas_name_router",
    "public_links_router",
    "portal_admin_router",
    "family_access_router",
    "fleet_router",
    "federation_router",
    "boxes_router",
    "family_signin_router",
    "sso_provider_router",
    "malware_scan_router",
    "app_scan_router",
    "app_scan_fixes_router",
    "home_assistant_router",
    "host_integration_router",
    "sftp_router",
    "vms_router",
    "console_share_router",
    "vm_desktop_router",
    "vms_more_router",
    "vm_backup_plans_router",
    "vm_household_router",
    "containers_router",
    "netboot_router",
    "vm_move_router",
    "vm_compact_router",
    "vm_copy_out_router",
    "vm_page_router",
    "ai_apps_router",
    "ai_pack_router",
    "ai_conversations_router",
]
api_router.include_router(update_watch_router)  # the daily update check (Settings decision 5)
api_router.include_router(ddns_router)  # Dynamic DNS, off by default (audit A8)
api_router.include_router(firewall_router)  # host firewall, off by default (audit A13)
api_router.include_router(power_schedule_router)  # scheduled power off and wake-up, off by default (audit A10)
api_router.include_router(night_restart_router)  # a restart at 03:00 when an update needs one (Kiboto OS)
api_router.include_router(heat_shutdown_router)  # switch off when too hot, off by default (hardware extra)
api_router.include_router(https_router)  # HTTPS at home via ACME over DNS, off by default (audit A9)
api_router.include_router(speedtest_router)  # speed between a device and the NAS (re-audit R2)
api_router.include_router(snmp_router)  # SNMP v3 agent, off by default
api_router.include_router(user_scripts_router)  # an administrator's own scripts on a timer, off by default
api_router.include_router(drive_check_router)  # the check for a new drive, started by hand
api_router.include_router(spare_copy_router)  # a failing drive copied to a spare (ADR 0018), never by itself unless set
api_router.include_router(iscsi_router)  # disks for other computers over iSCSI, off by default
api_router.include_router(tiering_router)  # old files move to the slow pool at night, off for every folder
api_router.include_router(media_pools_router)  # media pools: SnapRAID + mergerfs, Kiboto OS only (mkt-v)
from backend.api.app_care import router as app_care_router  # noqa: E402

api_router.include_router(app_care_router)  # the Apps page: dismissals, update jobs, notes, wiring, run -> Compose
from backend.api.app_secrets import router as app_secrets_router  # noqa: E402

api_router.include_router(app_secrets_router)  # an app's passwords, after an administrator's password
from backend.api.vms_devices import router as vms_devices_router  # noqa: E402

api_router.include_router(vms_devices_router)  # VMs: PCI and graphics cards, USB devices while running
from backend.api.watch_together import router as watch_together_router  # noqa: E402

api_router.include_router(watch_together_router)  # watch a film together from the player
from backend.api.share_activity import router as share_activity_router  # noqa: E402

api_router.include_router(share_activity_router)  # a shared folder's changes over SMB and WebDAV, off for each
