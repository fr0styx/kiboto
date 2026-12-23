/**
 * The security log's entries as sentences (SET-27), for the Activity timeline (activity-rows.js)
 * and History's Sign-ins chip, which shows that timeline; for people who may read it (audit:read).
 */
import { t } from '../i18n.js';
import { deviceLabel } from '../device-name.js';

/** Whether this account may read the security log. */
export function maySeeSignins(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes('audit:read');
}

const WORDS = {
  'auth.login.success': ['signin.ok', '{user} signed in'],
  'auth.login.new_device': ['signin.new_device', '{user} signed in from a new device: {device}'],
  'auth.login.failure': ['signin.failed', 'A sign-in as {user} failed'],
  'auth.login.blocked': ['signin.blocked', '{ip} was blocked after failed sign-ins'],
  'auth.lockout': ['signin.blocked', '{ip} was blocked after failed sign-ins'],
  'smb.login.failure': [
    'signin.smb_failed',
    'File sharing: {count, plural, one {# failed sign-in} other {# failed sign-ins}} as {user}',
  ],
  'auth.login.outside_hours': ['signin.hours', '{user} tried to sign in outside their hours'],
  'auth.logout': ['signin.out', '{user} signed out'],
  'calendar.invite_mail': ['seclog.cal_mail', '{user} sent calendar invitations by e-mail'],
  'audit.exported': ['signin.exported', '{user} saved the security log as a file'],
  'activity.exported': ['signin.activity_exported', '{user} saved the activity as a file'],
  'auth.mfa.enabled': ['signin.mfa_on', '{user} turned on two-step sign-in'],
  'auth.mfa.disabled': ['signin.mfa_off', 'Two-step sign-in was turned off for {user}'],
  'auth.mfa.failure': ['signin.mfa_failed', 'A two-step code for {user} was wrong'],
  'auth.passkey.failure': ['signin.passkey_failed', 'A passkey sign-in failed'],
  'user.created': ['signin.user_created', '{user} added a person'],
  'user.deleted': ['signin.user_deleted', '{user} removed a person'],
  'user.role.changed': ['signin.role', "{user} changed someone's role"],
  'user.password.changed': ['signin.password', 'A password was changed by {user}'],
  'user.status.changed': ['signin.status', '{user} turned an account on or off'],
  'user.signin_hours.changed': ['signin.hours_set', "{user} changed someone's sign-in hours"],
  'user.avatar.changed': ['seclog.avatar', '{user} changed their picture'],
  'user.avatar.reset': ['seclog.avatar_reset', "{user} removed a kid's picture"],
  'user.profile.changed': ['seclog.profile', '{user} changed their name or e-mail address'],
  // every other kind the security log can hold (OS9-UI-23f)
  'auth.mfa.disable_failed': ['seclog.mfa_off_failed', '{user} tried to turn off two-step sign-in with a wrong code'],
  'auth.passkey.added': ['seclog.passkey_added', '{user} added a passkey'],
  'auth.passkey.removed': ['seclog.passkey_removed', '{user} removed a passkey'],
  'auth.passkey.reset': ['seclog.passkey_reset', "{user} removed someone's passkeys"],
  'auth.console_reset': ['seclog.console_reset', 'The administrator password was reset at the console'],
  'auth.proxy_sso_local_account': ['seclog.proxy_signin', '{user} signed in through the sign-in proxy'],
  'auth.session.locked': ['seclog.locked', '{user} locked the desktop'],
  'auth.session.unlocked': ['seclog.unlocked', '{user} unlocked the desktop'],
  'auth.session.revoked': ['seclog.signed_out_one', '{user} signed out {device}'],
  // written once when a new install sets up its account store: Kiboto's doing, not the person's
  'auth.migration.completed': ['seclog.migration', 'Kiboto set up the accounts'],
  'auth.smb_password': ['seclog.smb_password', '{user} set a file-sharing password'],
  'admin.account.disabled': ['seclog.admin_off', 'The built-in admin account was turned off'],
  'api_token.created': ['seclog.token_made', '{user} made an access token'],
  'api_token.removed': ['seclog.token_removed', '{user} removed an access token'],
  'docker.elevation_allowed': ['seclog.elevation', '{user} typed the admin password to change apps'],
  'docker.admin_password_for': ['seclog.admin_pw_for', "{user} gave an administrator's password for an app change"],
  'lxc.settings.risky': [
    'seclog.lxc_risky',
    "{user} used an administrator's password to give a light machine Privileged or a device",
  ],
  'container.terminal.allowed': [
    'seclog.terminal_allowed',
    "{user} opened a root terminal in an app, with an administrator's password",
  ],
  'files.private_folder.opened': [
    'seclog.private_opened',
    "{user} gave their password to open another person's private folder",
  ],
  'files.private_folder.refused': [
    'seclog.private_refused',
    "{user} gave a wrong password to open another person's private folder",
  ],
  'activity.unlocked': ['seclog.activity_unlocked', "{user} gave their password to see the household's activity"],
  'activity.unlock_refused': [
    'seclog.activity_refused',
    "{user} gave a wrong password to see the household's activity",
  ],
  'machine.ssh_admin_keys': ['seclog.ssh_keys', '{user} changed the SSH keys for the machine'],
  'nfs.exports_made_safe': ['seclog.nfs_safe', 'Kiboto stopped NFS clients acting as root on some shares'],
  'shares.private_fixed': ['seclog.share_private_fixed', "{user} fixed a share that opened people's private folders"],
  'encrypted.recovery_open': ['seclog.ef_recovery_open', '{user} opened an encrypted folder with its recovery key'],
  'encrypted.password_changed': ['seclog.ef_password', "{user} changed an encrypted folder's password"],
  'encrypted.people_changed': ['seclog.ef_people', '{user} changed who may open an encrypted folder'],
  'public_links.close_port': ['seclog.close_port', '{user} closed the router port for public links'],
  'samba.session_disconnect': ['seclog.smb_disconnect', '{user} disconnected a file-sharing session'],
  'scripts.run': ['seclog.script_run', '{user} ran a script'],
  'security.mfa_policy.update': ['seclog.mfa_policy', '{user} changed who must use two-step sign-in'],
  'security.outside_check.changed': ['seclog.outside_check', '{user} changed the check from outside'],
  'sftp.password_cleared': ['seclog.sftp_cleared', 'A damaged SFTP password was removed'],
  'share.activity_recording': ['seclog.share_recording', '{user} changed file activity recording for a shared folder'],
  'storage.btrfs_balance': ['seclog.balance', '{user} started rebalancing a pool'],
  'storage.btrfs_balance_cancel': ['seclog.balance_stop', '{user} stopped rebalancing a pool'],
  'storage.compress_measure': ['seclog.compress_measure', '{user} started measuring what compression saves on a pool'],
  'storage.drive_erase': ['seclog.drive_erase', '{user} erased a drive'],
  'storage.drive_replace': ['seclog.drive_replace', '{user} replaced a drive'],
  'storage.pool_aux_add': ['seclog.aux_add', '{user} added a cache or log drive to a pool'],
  'storage.pool_aux_remove': ['seclog.aux_remove', '{user} removed a cache or log drive from a pool'],
  'storage.pool_grow': ['seclog.pool_grow', '{user} added space to a pool'],
  'storage.zfs_arc_max': ['seclog.zfs_arc', '{user} changed how much memory ZFS may use'],
  'storage.zfs_dataset_quota': ['seclog.zfs_quota', "{user} changed a ZFS folder's limit"],
  'storage.zfs_properties': ['seclog.zfs_settings', '{user} changed ZFS settings'],
  'storage.zfs_snapshot_destroy': ['seclog.snapshot_delete', '{user} deleted a snapshot'],
  'storage.zfs_snapshot_hold': ['seclog.snapshot_keep', '{user} changed whether a snapshot is kept'],
  'storage.zfs_trim': ['seclog.zfs_trim', '{user} started TRIM on a pool'],
  'system.ntp_servers_set': ['seclog.time_servers', '{user} changed the time servers'],
  'system.power_profile_set': ['seclog.power_profile', '{user} changed the power profile'],
  'system.service_restart': ['seclog.service_restart', '{user} restarted a service'],
  'system.nvidia_on': ['seclog.nvidia_on', "{user} had NVIDIA's own graphics driver installed"],
  'system.nvidia_off': ['seclog.nvidia_off', "{user} had NVIDIA's own graphics driver removed"],
  'user.created_by_invite': ['seclog.joined', '{user} joined through an invite'],
  'user.lost_device': ['seclog.lost_device', '{user} reported a lost device'],
  'redfish.enabled': ['seclog.redfish_on', '{user} turned on Redfish management'],
  'redfish.disabled': ['seclog.redfish_off', '{user} turned off Redfish management'],
  'vm_desktop.enable': ['seclog.vm_desktop_on', '{user} turned on virtual machine screens in the browser'],
  'vm_desktop.disable': ['seclog.vm_desktop_off', '{user} turned off virtual machine screens in the browser'],
  'vm.gpu_rom.read': ['seclog.vm_rom_read', '{user} read a graphics card’s vBIOS for a machine'],
  'vm.gpu_rom.uploaded': ['seclog.vm_rom_uploaded', '{user} uploaded a vBIOS file for a machine'],
  'vm.gpu_rom.removed': ['seclog.vm_rom_removed', '{user} removed a machine’s vBIOS file'],
  'ai.tool.call': ['seclog.kib_tool', 'Kib used a tool for {user}'],
  'ai.tool.confirmed': ['seclog.kib_confirmed', '{user} let Kib make a change'],
  'videos.rating_limit.changed': ['seclog.video_age', "{user} changed someone's age limit for videos"],
  'music.phone.connect': ['seclog.music_connect', '{user} connected Navidrome for music on phones'],
  'music.phone.disconnect': ['seclog.music_disconnect', '{user} disconnected Navidrome from Kiboto'],
  'music.phone.password': ['seclog.music_password', '{user} set their Navidrome player password'],
  'music.server.on': ['seclog.music_own_on', '{user} turned on Kiboto’s own music server'],
  'music.server.off': ['seclog.music_own_off', '{user} turned off Kiboto’s own music server'],
  'cameras.picks': ['seclog.cameras_picks', '{user} changed who sees each camera'],
  'cameras.alerts_moved': ['seclog.cameras_moved', 'Camera alerts moved to each administrator’s own notifications'],
  'app_access.change': ['seclog.app_access', '{user} changed who can open an app'],
  'app_access.forgotten': ['seclog.app_forgotten', "{user} removed an app's access rules"],
  'app_access.share': ['seclog.app_share', '{user} shared an app'],
  'family_access.invite': ['seclog.family_invite', '{user} invited a family member from outside'],
  'family_access.key': ['seclog.family_key', '{user} saved the Tailscale key'],
  'family_access.key_removed': ['seclog.family_key_removed', '{user} removed the Tailscale key'],
  'family_access.revoke': ['seclog.family_revoke', '{user} withdrew a family invite'],
  'public_app.pending': ['seclog.app_publish', '{user} asked to make an app public'],
  'public_app.unpublish': ['seclog.app_unpublish', '{user} stopped an app being public'],
  'public_app.withdrawn': ['seclog.app_withdrawn', "An app's public address was withdrawn"],
  'family_portal.on': ['seclog.portal_on', '{user} turned on the family portal'],
  'family_portal.off': ['seclog.portal_off', '{user} turned off the family portal'],
  'family_portal.person': ['seclog.portal_person', '{user} changed who may use the family portal'],
  'family_portal.invite': ['seclog.portal_invite', '{user} invited someone to the family portal'],
  'user.data_exported': ['seclog.data_exported', "{user} saved a person's data as a file"],
  'user.data_erased': ['seclog.data_erased', "{user} erased a person's data"],
  // helper accounts (mkt-g)
  'helper.added': ['seclog.helper_added', '{user} added a helper'],
  'helper.extended': ['seclog.helper_more', '{user} gave a helper more time'],
  'helper.ended': ['seclog.helper_ended', "{user} ended a helper's time early"],
  'helper.refused': ['seclog.helper_refused', '{user} tried something a helper may not do and was stopped'],
  'helper.signin_ended': ['seclog.helper_late', '{user} tried to sign in after their time as a helper was over'],
  // Sync with your computer on Syncthing (mkt-k)
  'desktop_sync.connect': ['seclog.dsync_connect', '{user} connected Kiboto to Syncthing'],
  'desktop_sync.disconnect': ['seclog.dsync_disconnect', '{user} disconnected Kiboto from Syncthing'],
  'desktop_sync.computer_added': ['seclog.dsync_added', '{user} added a computer to sync folders with'],
  'desktop_sync.computer_removed': ['seclog.dsync_removed', '{user} stopped syncing with a computer'],
  'desktop_sync.folders_changed': ['seclog.dsync_changed', '{user} changed which folders a computer syncs'],
  'desktop_sync.folder_unshared': [
    'seclog.dsync_unshared',
    '{user}’s computer stopped syncing a folder they may no longer change',
  ],
  // Sign in on TVs with Kiboto (mkt-u)
  'videos.tv.quick_on': ['seclog.tv_quick_on', '{user} turned on signing in on TVs with Kiboto'],
  'videos.tv.quick_off': ['seclog.tv_quick_off', '{user} turned off signing in on TVs with Kiboto'],
  'videos.tv.quick_ready': ['seclog.tv_quick_ready', '{user} let Kiboto keep their Jellyfin password for TV codes'],
  'videos.tv.quick_code': ['seclog.tv_quick_code', '{user} signed a TV in with a code'],
  'videos.tv.quick_code_wrong': ['seclog.tv_quick_wrong', '{user} typed a TV code that no TV was waiting with'],
  'videos.tv.quick_removed': ['seclog.tv_quick_removed', '{user} removed the Jellyfin accounts kept for TV codes'],
};

// kinds made from a name (storage.<what>, iscsi.<what>): one sentence for each family
/** @type {Array<[RegExp, string, string]>} */
const FAMILIES = [
  [/^auth\.passkey\..+_failed$/, 'seclog.passkey_step_failed', 'A passkey step failed for {user}'],
  [/^storage\./, 'seclog.storage', '{user} made a storage change'],
  [/^iscsi\./, 'seclog.iscsi', '{user} changed iSCSI settings'],
  [/^tiering\./, 'seclog.tiering', '{user} changed storage tiering'],
  [/^scripts\./, 'seclog.script', '{user} changed a script'],
  [/^ha\./, 'seclog.ha', '{user} changed the Home Assistant link'],
  [/^videos\./, 'seclog.videos', '{user} changed the online services for Cinema'],
];

/** A confirmed action (confirm.<action>): the confirm dialog's own title says what it was. */
function confirmedSentence(action, params) {
  const key = `confirm.${action.replace(/[^a-z0-9]+/gi, '_')}.title`;
  const what = t(key);
  return what && what !== key
    ? t('seclog.confirmed', '{user} confirmed: {what}', { ...params, what })
    : t('seclog.confirmed_any', '{user} confirmed a change', params);
}

/** The words for a kind: its own, or its family's. */
function wordsFor(kind) {
  if (WORDS[kind]) return WORDS[kind];
  const family = FAMILIES.find(([re]) => re.test(kind));
  return family ? [family[1], family[2]] : null;
}

/** One entry as a sentence; an unknown kind says what the log calls it. */
export function signinSentence(row) {
  const params = {
    user: row.actor_username || t('signin.someone', 'Someone'),
    ip: row.actor_ip || '?',
    device: deviceLabel(row.details?.device) || '?',
    count: Number(row.details?.count) || 1,
  };
  const kind = String(row.event_type || '');
  if (kind.startsWith('confirm.')) return confirmedSentence(kind.slice(8), params);
  const words = wordsFor(kind);
  return words ? t(words[0], words[1], params) : `${kind} (${params.user})`;
}
