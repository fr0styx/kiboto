/**
 * The Security and Notifications tabs hold an administrator's set-up beside each person's own
 * things (SET-03). For anyone but an administrator the set-up is not drawn and not asked for;
 * what is theirs (their data, their devices) loads for everyone.
 */
import { hideAdminOnly } from '../../admin-only.js';
import { KibotoEventBus } from '../../event-bus.js';
import { fetchAndRenderSecurityPosture } from './security.js';
import { fetchAndRenderNotificationConfig } from './notifications.js';

/** @returns {boolean} true when the administrator's part was loaded too */
export function loadSecurityPane() {
  const adminToo = !hideAdminOnly(document.getElementById('mgmt-pane-security'));
  // "turn off the default admin": settings.js wires it only at the desktop, never on a phone
  import('../account-security.js').then((m) => m.installAccountSecurity()).catch(() => {});
  if (adminToo) {
    import('../guard-panel.js').then((m) => m.renderGuardPanel()).catch(() => {});
    fetchAndRenderSecurityPosture();
  }
  // Activity lives only in its own app (with its syslog copy and alerts under its Settings); this card
  // leads there, for everyone who reads the household's activity
  import('../activity-log.js').then((m) => m.maySeeActivity() && m.renderActivityLink()).catch(() => {});
  return adminToo;
}

/** My account (SET-19, decision X4): password, two-step sign-in and passkeys, signed-in devices and
 *  your data for every role; for administrators a way to the API keys on Connections (SET-23).
 *  @returns {boolean} true when the administrator's part was loaded too */
export function loadAccountPane() {
  const adminToo = !hideAdminOnly(document.getElementById('mgmt-pane-account'));
  import('../users.js').then((m) => m.loadAccountParts()).catch(() => {});
  import('../my-profile.js').then((m) => m.renderProfileCard()).catch(() => {}); // the profile card (My account)
  // the password form and Sign out: settings.js wires them only at the desktop, never on a phone
  import('../account-security.js').then((m) => m.installAccountSecurity()).catch(() => {});
  import('./user-data.js').then((m) => m.installMyData()).catch(() => {}); // your data (B8)
  import('../my-activity.js').then((m) => m.renderMyActivityLink()).catch(() => {}); // a way to the Activity app
  const videos = document.getElementById('acc-open-video-settings'); // own TMDb/OpenSubtitles keys live there (setui-b)
  if (videos) videos.onclick = () => KibotoEventBus.emit('app:open', { id: 'videos', view: 'settings' });
  import('./photo-settings-row.js').then((m) => m.installPhotoSettingsRow()).catch(() => {}); // a way to Photo settings
  import('../my-tv.js').then((m) => m.installMyTv()).catch(() => {}); // Jellyfin on the TV (mkt-i)
  import('../music-phone.js').then((m) => m.installMyMusic()).catch(() => {}); // Navidrome for phone players (mkt-l)
  import('../desktop-sync.js').then((m) => m.installMyDesktopSync()).catch(() => {}); // Syncthing, own computers (mkt-r)
  import('../sso-apps.js').then((m) => m.installMySsoApps()).catch(() => {}); // apps signed in to with Kiboto (sso-2)
  import('../headscale-devices.js').then((m) => m.installMyDevices()).catch(() => {}); // own private network (hs-4)
  const open = document.getElementById('acc-open-connections'); // API keys live on Connections (SET-23)
  if (open) open.onclick = () => /** @type {any} */ (window).openManagementSection?.('mgmt-pane-connections');
  return adminToo;
}

/** Security › Keys and company sign-in (SET-23; setui-b): API tokens, single
 *  sign-on and LDAP, for administrators.
 *  @returns {boolean} true when the administrator's part was loaded */
export function loadConnectionsPane() {
  const pane = document.getElementById('mgmt-pane-connections');
  const adminToo = !hideAdminOnly(pane);
  const note = /** @type {HTMLElement | null} */ (pane?.querySelector('.conn-admins') || null);
  if (note) note.hidden = adminToo;
  if (!adminToo) return false;
  import('../settings.js').then((m) => m.renderApiTokens && m.renderApiTokens()).catch(() => {});
  import('../sso.js')
    .then((m) => {
      m.renderSsoPanel();
      m.renderLdapPanel();
    })
    .catch(() => {});
  import('../sso-provider-card.js').then((m) => m.renderSsoProviderCard()).catch(() => {}); // sign-in for apps (sso-1)
  return true; // Redfish and SNMP: Network › Monitoring tools; Home Assistant: Apps (setui-b)
}

/** System › About: "Diagnostics for support" reads what only administrators may read (setui-c), so
 *  it is not drawn for anyone else. @returns {boolean} true when the administrator's part shows */
export function loadAboutPane() {
  return !hideAdminOnly(document.getElementById('mgmt-pane-about'));
}

/** @returns {boolean} true when the administrator's part was loaded too */
export function loadNotificationsPane() {
  const adminToo = !hideAdminOnly(document.getElementById('mgmt-pane-notifications'));
  if (adminToo) fetchAndRenderNotificationConfig();
  return adminToo;
}

/** Backup's extras: your other Kiboto boxes, whose main use is a buddy backup (moved from Network, SET-24). */
export function loadBackupExtras(doc = document) {
  if (!doc.getElementById('backup-fleet-grid')) return false;
  import('./fleet.js').then((m) => m.loadFleetCard()).catch(() => {});
  import('./ha-card.js').then((m) => m.renderHaCard()).catch(() => {}); // a second NAS that can take over
  import('../pool-copy-card.js').then((m) => m.renderPoolCopyCard()).catch(() => {}); // a machine of its own
  import('../backup-verdict.js')
    .then((m) => m.renderVerdict(doc.getElementById('backup-verdict-mount')))
    .catch(() => {}); // SET-21
  import('../backup-folders.js')
    .then((m) => m.renderFolders(doc.getElementById('backup-verdict-mount')))
    .catch(() => {}); // Backup 5
  import('../restore-door.js')
    .then((m) => m.installRestoreDoor(doc.getElementById('backup-restore-mount'))) // SET-21 stage 2
    .then(() => import('../backup-needs.js'))
    .then((m) => m.applyNeeds(doc.getElementById('mgmt-pane-backups'))) // rights (B9): the door and the settings file
    .catch(() => {});
  const add = doc.getElementById('btn-add-copy');
  if (add) add.onclick = () => import('../protect-nas.js').then((m) => m.openProtectGuide()).catch(() => {}); // SET-21 stage 3
  return true;
}
