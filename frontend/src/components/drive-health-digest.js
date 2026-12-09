/**
 * Drive Health settings: where the notification settings live (Settings > Notifications, the
 * channels) and their address. The drive parts of them (alerts, the monthly report, the hard drive
 * warning level) are changed in Drive Health's own Settings (drive-health-settings.js).
 */

export const DIGEST_URL = '/api/notifications/config';

/** Opens Settings at Notifications, where the channels are. */
export function openNotifications() {
  /** @type {any} */ (window).openManagementSection?.('mgmt-sec-notifications', 'mgmt-pane-notifications');
}
