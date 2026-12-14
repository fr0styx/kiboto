import { readIndexHtml } from './helpers/read-index-html.js';
import { describe, it, expect, beforeEach, vi } from 'vitest';
import fs from 'fs';
import path from 'path';
import { SUBPANE_MAP, openChannelConfigModal, renderNotificationConfigUI } from '../components/management.js';

describe('Notifications & Multi-Channel Alerting UI Integration', () => {
  let html;

  beforeEach(() => {
    const htmlPath = path.resolve(__dirname, '../../index.html');
    html = readIndexHtml();
  });

  it('Notifications left the sidebar: its pane opens in the Notification Center’s own Settings (notifcv-a)', () => {
    expect(html).not.toContain('data-settings-page="notifications/notifications"');
    expect(html).not.toContain('data-mgmt-pane="mgmt-pane-notifications"');
    expect(html).not.toContain('data-mgmt-pane="mgmt-pane-my-alerts"');
    expect(html).not.toContain('id="mgmt-tab-notifications"');
    expect(html).toContain('id="mgmt-pane-notifications"'); // the Household part takes it in
  });

  it('verifies mgmt-pane-notifications contains all 6 channel cards and master toggle', () => {
    expect(html).toContain('id="mgmt-pane-notifications"');
    expect(html).toContain('id="notif-master-enabled"');
    expect(html).toContain('id="notif-master-status-badge"');
    expect(html).toContain('id="btn-send-test-alert"');
    expect(html).not.toContain('id="btn-save-notifications"'); // the fields save themselves (SET-14)
    expect(html).toContain('id="notif-toggle-container"'); // app alerts (services/app_watch.py)

    // All 6 channels
    expect(html).toContain('data-channel="discord"');
    expect(html).toContain('data-channel="telegram"');
    expect(html).toContain('data-channel="email"');
    expect(html).toContain('data-channel="ntfy"');
    expect(html).toContain('data-channel="webhook"');
    expect(html).toContain('data-channel="apprise_raw"');

    // Channel status badges
    expect(html).toContain('id="notif-badge-discord"');
    expect(html).toContain('id="notif-badge-telegram"');
    expect(html).toContain('id="notif-badge-email"');
    expect(html).toContain('id="notif-badge-ntfy"');
    expect(html).toContain('id="notif-badge-webhook"');
    expect(html).toContain('id="notif-badge-apprise"');
  });

  it('verifies all subsystem event triggers and threshold controls exist in index.html', () => {
    expect(html).toContain('id="notif-toggle-temp"');
    expect(html).toContain('id="notif-toggle-ups"');
    expect(html).toContain('id="notif-toggle-fan"');
    expect(html).toContain('id="notif-toggle-copy"');
    expect(html).toContain('id="notif-toggle-backup"');

    // drive alerts and the drive warning level moved to Drive Health's own Settings
    expect(html).not.toContain('id="notif-toggle-smart"');
    expect(html).not.toContain('id="notif-input-hdd-temp"');
    expect(html).toContain('data-action="open-drive-health-settings"');
    expect(html).toContain('id="notif-input-cpu-temp"');
    expect(html).toContain('id="notif-input-cooldown"');
  });

  it('verifies channel configuration modal and dock settings button exist', () => {
    expect(html).toContain('id="modal-notification-channel"');
    expect(html).toContain('id="notif-modal-title"');
    expect(html).toContain('id="notif-modal-channel-enable"');
    expect(html).toContain('id="notif-modal-body"');
    expect(html).toContain('id="btn-save-channel-modal"');
    // the panel's sliders open the settings (notif-center/center.js draws them)
    expect(fs.readFileSync(path.resolve(__dirname, '../components/notif-center/center.js'), 'utf8')).toContain(
      'data-ncx="settings"'
    );
  });

  it('verifies SUBPANE_MAP correctly routes notifications to System group', () => {
    expect(SUBPANE_MAP['mgmt-pane-notifications']).toEqual({
      section: 'mgmt-sec-system-group',
      pane: 'mgmt-pane-notifications',
    });
    expect(SUBPANE_MAP['mgmt-sec-notifications']).toEqual({
      section: 'mgmt-sec-system-group',
      pane: 'mgmt-pane-notifications',
    });
  });

  it('verifies openChannelConfigModal populates channel specific inputs correctly', () => {
    document.body.innerHTML = `
      <div id="modal-notification-channel" style="display:none;">
        <span id="notif-modal-title"></span>
        <input type="checkbox" id="notif-modal-channel-enable">
        <div id="notif-modal-body"></div>
      </div>
    `;

    openChannelConfigModal('discord');
    expect(document.getElementById('notif-modal-title').textContent).toContain('Discord');
    expect(document.getElementById('cfg-discord-url')).not.toBeNull();

    openChannelConfigModal('telegram');
    expect(document.getElementById('notif-modal-title').textContent).toContain('Telegram');
    expect(document.getElementById('cfg-telegram-token')).not.toBeNull();
    expect(document.getElementById('cfg-telegram-chat')).not.toBeNull();

    openChannelConfigModal('email');
    expect(document.getElementById('notif-modal-title').textContent).toContain('Email');
    expect(document.getElementById('cfg-smtp-host')).not.toBeNull();
    expect(document.getElementById('cfg-smtp-port')).not.toBeNull();

    openChannelConfigModal('ntfy');
    expect(document.getElementById('notif-modal-title').textContent).toContain('Ntfy');
    expect(document.getElementById('cfg-ntfy-topic')).not.toBeNull();
  });
});
