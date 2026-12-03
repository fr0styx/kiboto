/**
 * Drive Health settings: whether the monthly drive report is sent (each drive's verdict, score and
 * what changed, on the 1st, through the notifications), with a link to where it is switched:
 * Settings > Notifications (`drive_digest` of the notification settings). One switch in one place;
 * this only says how it stands. A server without the setting, or a person who may not read the
 * notification settings, sees no line here.
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';

export const DIGEST_URL = '/api/notifications/config';

/** The line: on or off, and the button to Notifications. */
export const digestHtml = (on) =>
  `<p class="dh-digest">${escapeHtml(
    on
      ? t('dhp.digest_on', 'A drive report is sent on the 1st of each month.')
      : t('dhp.digest_off', 'No monthly drive report is sent.')
  )} <button type="button" class="btn-pill-toggle is-small" data-dh-digest>${escapeHtml(t('dhp.digest_open', 'Change in Notifications'))}</button></p>`;

/** Opens Settings at Notifications, where the switch is. */
export function openNotifications() {
  /** @type {any} */ (window).openManagementSection?.('mgmt-sec-notifications', 'mgmt-pane-notifications');
}

/** Reads the setting into `host`; leaves it empty and hidden when the server has none. */
export async function mountDigest(host) {
  if (!host) return;
  const cfg = await api.get(DIGEST_URL).catch(() => null);
  if (!cfg || typeof cfg.drive_digest !== 'boolean') {
    host.hidden = true;
    return;
  }
  host.hidden = false;
  host.innerHTML = digestHtml(cfg.drive_digest);
  host.querySelector('[data-dh-digest]')?.addEventListener('click', openNotifications);
}
