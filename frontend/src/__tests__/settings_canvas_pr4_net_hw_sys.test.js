// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api.js';

const ROOT = resolve(import.meta.dirname, '..');
const readHtml = (rel) => readFileSync(resolve(ROOT, rel), 'utf8');

describe('Settings Canvas PR 4 — Network, Away, Security, Notifications, Hardware & System', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('rebuilds #modal-notification-channel as full-ARIA .kb-dialog with .sth-switch, Escape, focus restore, and save', async () => {
    const mgmtHtml = readHtml('windows/management-window.html');
    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    const modal = doc.getElementById('modal-notification-channel');
    expect(modal).not.toBeNull();
    expect(modal.tagName).toBe('DIALOG');
    expect(modal.classList.contains('kb-dialog')).toBe(true);
    expect(modal.classList.contains('kb-dialog--sm')).toBe(true);
    expect(modal.getAttribute('aria-labelledby')).toBe('notif-modal-title');
    expect(modal.querySelector('use[href="#i-bell"]')).not.toBeNull();
    const enableSw = modal.querySelector('#notif-modal-channel-enable');
    expect(enableSw?.classList.contains('sth-switch')).toBe(true);
    expect(enableSw?.getAttribute('role')).toBe('switch');

    // Mount and exercise open, Escape dismissal, focus restore, and save
    const opener = document.createElement('button');
    opener.id = 'notif-opener';
    document.body.append(opener, document.importNode(modal, true));
    opener.focus();

    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ ok: true });
    const { openChannelConfigModal, closeChannelConfigModal, saveCurrentChannelModal } =
      await import('../components/management/notifications.js');

    openChannelConfigModal('email');
    const mounted = /** @type {HTMLDialogElement} */ (document.getElementById('modal-notification-channel'));
    expect(mounted.hasAttribute('open')).toBe(true);
    const tls = mounted.querySelector('#cfg-smtp-tls');
    expect(tls?.classList.contains('sth-switch')).toBe(true);
    expect(tls?.getAttribute('role')).toBe('switch');

    // Escape cancel event closes dialog cleanly
    mounted.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(mounted.hasAttribute('open')).toBe(false);
    await Promise.resolve();
    expect(document.activeElement).toBe(opener);

    // Re-open webhook, fill URL, save closes dialog
    openChannelConfigModal('webhook');
    /** @type {HTMLInputElement} */ (document.getElementById('cfg-webhook-url')).value = 'https://hooks.example.test/a';
    saveCurrentChannelModal();
    expect(mounted.hasAttribute('open')).toBe(false);
    expect(postSpy).toHaveBeenCalled();

    // closeChannelConfigModal handles already-closed dialog safely
    closeChannelConfigModal();
    expect(mounted.hasAttribute('open')).toBe(false);

    // #mgmt-pane-notifications uses .sth-switch and SVG icons (no raw emojis)
    const pane = doc.getElementById('mgmt-pane-notifications');
    expect(pane.querySelector('#notif-master-enabled')?.classList.contains('sth-switch')).toBe(true);
    expect(pane.querySelector('#notif-master-enabled')?.getAttribute('role')).toBe('switch');
    expect(pane.querySelector('#notif-weekly-report')?.classList.contains('sth-switch')).toBe(true);
    expect(pane.querySelector('#notif-unraid-notify')?.classList.contains('sth-switch')).toBe(true);
    expect(pane.querySelector('.slider-round')).toBeNull();
    expect(pane.querySelectorAll('.nt-icon svg').length).toBe(6);
  });

  it('fixes fan-presets.html duplicate data-i18n labels and migrates onto compact .kb-dialog--sm', () => {
    const html = readHtml('windows/fan-presets.html');
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const saveDlg = doc.getElementById('fan-preset-modal-overlay');
    const delDlg = doc.getElementById('fan-preset-delete-overlay');
    expect(saveDlg?.tagName).toBe('DIALOG');
    expect(delDlg?.tagName).toBe('DIALOG');
    expect(saveDlg?.classList.contains('kb-dialog')).toBe(true);
    expect(saveDlg?.classList.contains('kb-dialog--sm')).toBe(true);
    expect(delDlg?.classList.contains('kb-dialog')).toBe(true);
    expect(doc.querySelector('.smart-modal-window')).toBeNull();

    // Duplicate-text bug: data-i18n must appear ONCE on the inner span, NOT on the button itself
    const saveBtn = doc.getElementById('fan-preset-submit-btn');
    const delBtn = doc.getElementById('fan-delete-confirm-btn');
    expect(saveBtn?.hasAttribute('data-i18n')).toBe(false);
    expect(delBtn?.hasAttribute('data-i18n')).toBe(false);
    expect(saveBtn?.querySelectorAll('[data-i18n="fan.save_preset_btn"]').length).toBe(1);
    expect(delBtn?.querySelectorAll('[data-i18n="fan.delete_preset_btn"]').length).toBe(1);
    expect(saveBtn?.textContent.trim()).toBe('Save preset');
    expect(delBtn?.textContent.trim()).toBe('Delete preset');
  });

  it('rebuilds #mgmt-sec-ups with .sth-switch role="switch", .kb-note--warn, and zero emojis/legacy sliders', () => {
    const doc = new DOMParser().parseFromString(readHtml('windows/management-window.html'), 'text/html');
    const ups = doc.getElementById('mgmt-sec-ups');
    expect(ups).not.toBeNull();
    expect(ups.querySelector('.toggle-slider')).toBeNull();
    for (const sel of ['#ups-chk-docker', '#ups-chk-cutpower', 'input[name="ups-policy"][value="timer"]']) {
      const el = ups.querySelector(sel);
      expect(el?.classList.contains('sth-switch')).toBe(true);
      expect(el?.getAttribute('role')).toBe('switch');
    }
    expect(ups.querySelector('#ups-emergency-banner')?.classList.contains('kb-note--warn')).toBe(true);
    expect(ups.querySelector('#ups-permission-banner')?.classList.contains('kb-note--warn')).toBe(true);
    expect(ups.textContent).not.toMatch(/[⚠️⚡🖥️🔋🔄⚙️🔌]/);
  });

  it('renders power-schedule-card and heat-shutdown-card as Canvas cards with .sth-switch and no fieldset', async () => {
    const { renderPowerScheduleCard } = await import('../components/power-schedule-card.js');
    const { renderHeatShutdownCard } = await import('../components/heat-shutdown-card.js');
    document.body.innerHTML =
      '<section id="power-schedule-card" hidden></section><section id="heat-shutdown-card" hidden></section>';
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.includes('power-schedule'))
        return { enabled: false, off_at: '01:00', wake_at: '07:00', days: [0, 1], wake_possible: true };
      return { enabled: true, hdd_c: 60, nvme_c: 80, hold_min: 3, can_power_off: true, last: null };
    });

    await renderPowerScheduleCard();
    await renderHeatShutdownCard();

    const ps = document.getElementById('power-schedule-card');
    expect(ps.classList.contains('sth-card')).toBe(true);
    expect(ps.querySelector('fieldset')).toBeNull();
    const psToggle = /** @type {HTMLInputElement} */ (ps.querySelector('#ps-toggle'));
    expect(psToggle?.classList.contains('sth-switch')).toBe(true);
    expect(psToggle?.getAttribute('role')).toBe('switch');

    // API error on toggle reverts #ps-toggle.checked back to server state
    vi.spyOn(api, 'put').mockRejectedValueOnce(new Error('Write failed'));
    psToggle.checked = true;
    psToggle.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(ps.querySelector('#ps-error')?.textContent).toBe('Write failed'));
    expect(psToggle.checked).toBe(false);

    const hs = document.getElementById('heat-shutdown-card');
    expect(hs.classList.contains('sth-card')).toBe(true);
    expect(hs.querySelector('#heat-toggle')?.classList.contains('sth-switch')).toBe(true);
    expect(hs.querySelector('#heat-toggle')?.getAttribute('role')).toBe('switch');
  });

  it('replaces remote-access fieldset with borderless Canvas radio cards, upgrades #modal-wg-qr, #ts-details, and zero-vpn-dialog', async () => {
    const doc = new DOMParser().parseFromString(readHtml('windows/management-window.html'), 'text/html');
    const wgQr = doc.getElementById('modal-wg-qr');
    expect(wgQr?.tagName).toBe('DIALOG');
    expect(wgQr?.classList.contains('kb-dialog')).toBe(true);
    expect(wgQr?.classList.contains('kb-dialog--sm')).toBe(true);
    expect(wgQr?.querySelector('.smart-modal-window')).toBeNull();
    expect(wgQr?.textContent).not.toMatch(/[📱📋📥]/);

    const ts = doc.getElementById('ts-details');
    expect(ts?.querySelector('dl.ts-facts-dl')).not.toBeNull();
    expect(ts?.querySelector('#ts-subnet-router-toggle')?.classList.contains('sth-switch')).toBe(true);
    expect(ts?.querySelector('#ts-subnet-router-toggle')?.getAttribute('role')).toBe('switch');
    expect(ts?.querySelector('#ts-exit-node-toggle')?.classList.contains('sth-switch')).toBe(true);
    expect(ts?.querySelector('#ts-exit-node-toggle')?.getAttribute('role')).toBe('switch');

    // remote-access borderless radio cards (no <fieldset>)
    document.body.innerHTML = '<div id="remote-access-card"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ state: 'NeedsLogin', installed: true, available: true });
    const { renderRemoteAccess } = await import('../components/remote-access.js');
    await renderRemoteAccess(document.getElementById('remote-access-card'));
    const card = document.getElementById('remote-access-card');
    expect(card.querySelector('fieldset')).toBeNull();
    expect(card.querySelectorAll('.remote-choice input[type="radio"]').length).toBe(3);

    // zero-vpn-dialog uses .kb-dialog--lg
    vi.spyOn(api, 'get').mockResolvedValue({ providers: [], family_apps: [] });
    const { openZeroVpnDialog } = await import('../components/zero-vpn-dialog.js');
    const zvpn = await openZeroVpnDialog();
    expect(zvpn.classList.contains('kb-dialog')).toBe(true);
    expect(zvpn.classList.contains('kb-dialog--lg')).toBe(true);
    zvpn.querySelector('#zvpn-close')?.click();
    expect(document.getElementById('zero-vpn-wizard-dialog')).toBeNull();
  });

  it('gives net-trial.js alert chrome (.kb-dialog + data-dialog-chrome="alert") with zero maximize button, and migrates Network sheets & WoL', async () => {
    const { showNetTrial, closeNetTrial } = await import('../components/management/net-trial.js');
    const { upgradeDialog } = await import('../dialog-chrome.js');

    const dlg = showNetTrial({ canary_id: 'abc', timeout_sec: 30, url: '' });
    expect(dlg?.tagName).toBe('DIALOG');
    expect(dlg?.classList.contains('kb-dialog')).toBe(true);
    expect(dlg?.classList.contains('net-trial-dialog')).toBe(true);
    expect(dlg?.dataset.dialogChrome).toBe('alert');
    expect(dlg?.getAttribute('role')).toBe('alertdialog');
    // dialog-chrome must never inject a maximize dot on the lockout countdown
    expect(upgradeDialog(dlg)).toBe(false);
    expect(dlg?.querySelector('.max-btn')).toBeNull();
    closeNetTrial();

    // Wake-on-LAN uses .sth-switch
    document.body.innerHTML = '<section id="wake-on-lan-card" hidden></section>';
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.includes('capabilities')) return { can_change: { wol: true } };
      return {
        physical_interfaces: [{ name: 'eth0', wol_supported: true, wol_enabled: true, mac: 'aa:bb:cc:dd:ee:ff' }],
      };
    });
    const { renderWakeOnLanCard } = await import('../components/wake-on-lan-card.js');
    await renderWakeOnLanCard();
    const wolSw = document.querySelector('#wolc-eth0');
    expect(wolSw?.classList.contains('sth-switch')).toBe(true);
    expect(wolSw?.getAttribute('role')).toBe('switch');

    // Home Assistant dialog uses .kb-dialog
    vi.spyOn(api, 'get').mockResolvedValue({ enabled: false, url: '', token_set: false });
    const { openHaDialog } = await import('../components/management/home-assistant.js');
    const haDlg = await openHaDialog();
    expect(haDlg.classList.contains('kb-dialog')).toBe(true);
    haDlg.querySelector('[data-ha-close]')?.click();
    expect(document.getElementById('ha-dialog')).toBeNull();
  });

  it('migrates #modal-https-guide-overlay, ssh-admin-keys, outside-checks, firewall-card, login-chooser, and #sec-check', async () => {
    const doc = new DOMParser().parseFromString(readHtml('windows/management-window.html'), 'text/html');
    const httpsDlg = doc.getElementById('modal-https-guide-overlay');
    expect(httpsDlg?.tagName).toBe('DIALOG');
    expect(httpsDlg?.classList.contains('kb-dialog')).toBe(true);
    expect(httpsDlg?.classList.contains('kb-dialog--lg')).toBe(true);
    expect(httpsDlg?.textContent).not.toMatch(/[🔒📦🌐📋🔌]/);

    const secCheck = doc.getElementById('sec-check');
    expect(secCheck?.textContent).not.toMatch(/[⚠️🔒]/);

    document.body.append(document.importNode(httpsDlg, true));
    const { openHttpsGuideModal, closeHttpsGuideModal } = await import('../components/management/security.js');
    openHttpsGuideModal();
    const banner = document.getElementById('https-guide-status-banner');
    expect(banner?.classList.contains('kb-note--warn') || banner?.classList.contains('kb-note--ok')).toBe(true);
    expect(banner?.getAttribute('style')).toBeNull();
    closeHttpsGuideModal();

    // ssh-admin-keys opens as .kb-sheet.kb-sheet--side
    vi.spyOn(api, 'get').mockResolvedValue({ user: 'kibadmin', keys: [] });
    const { openSshKeysDialog } = await import('../components/management/ssh-admin-keys.js');
    const sshDlg = await openSshKeysDialog();
    expect(sshDlg?.classList.contains('kb-sheet')).toBe(true);
    expect(sshDlg?.classList.contains('kb-sheet--side')).toBe(true);
    expect(sshDlg?.querySelector('.oa-input')).not.toBeNull();
    sshDlg?.querySelector('[data-dialog-close]')?.click();
    expect(document.getElementById('ssh-keys-overlay')).toBeNull();

    // outside-checks & login-chooser use .sth-switch role="switch"
    const { outsideChecksNodes } = await import('../components/management/outside-checks.js');
    const nodes = outsideChecksNodes([{ name: 'leaked_passwords', enabled: true }]);
    const ocSw = nodes[0].querySelector('input');
    expect(ocSw?.classList.contains('sth-switch')).toBe(true);
    expect(ocSw?.getAttribute('role')).toBe('switch');

    document.body.innerHTML = '<div id="sec-signin"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ on: true });
    const { renderLoginChooser } = await import('../components/management/login-chooser.js');
    await renderLoginChooser();
    const lgcSw = document.querySelector('#sec-login-chooser input');
    expect(lgcSw?.classList.contains('sth-switch')).toBe(true);
    expect(lgcSw?.getAttribute('role')).toBe('switch');
  });

  it('migrates diagnostics-preview to .kb-sheet--side with sticky footer, cleans #updates-card, health-signal switches, and groups Restart setup buttons', async () => {
    const diagDoc = new DOMParser().parseFromString(readHtml('windows/diagnostics-preview.html'), 'text/html');
    const diagSheet = diagDoc.getElementById('diagnostics-preview-modal-overlay');
    expect(diagSheet?.tagName).toBe('DIALOG');
    expect(diagSheet?.classList.contains('kb-sheet')).toBe(true);
    expect(diagSheet?.classList.contains('kb-sheet--side')).toBe(true);
    expect(diagSheet?.querySelector('.kb-sheet-foot #btn-diag-preview-copy')).not.toBeNull();
    expect(diagSheet?.querySelector('.kb-sheet-foot #btn-diag-preview-download.is-primary')).not.toBeNull();
    expect(diagSheet?.textContent).not.toMatch(/[👁️📋]/);

    // #updates-card & #mgmt-pane-sys-power
    const mgmtDoc = new DOMParser().parseFromString(readHtml('windows/management-window.html'), 'text/html');
    const updCard = mgmtDoc.getElementById('updates-card');
    expect(updCard?.textContent).not.toMatch(/[🌟🧪⚡🔄⏳💡]/);
    const sysPower = mgmtDoc.getElementById('mgmt-pane-sys-power');
    const setupCard = sysPower?.querySelector('.sth-card.sys-setup-card');
    expect(setupCard).not.toBeNull();
    expect(setupCard?.querySelector('#btn-launch-setup-wizard')).not.toBeNull();
    expect(setupCard?.querySelector('#btn-open-getting-started')).not.toBeNull();

    // health-signal switches use .sth-switch role="switch"
    const { renderHealthSignal } = await import('../components/management/health-signal.js');
    const hsCard = document.createElement('div');
    renderHealthSignal(hsCard, { available: true, enabled: true, details: false, preview: {}, preview_details: {} });
    expect(hsCard.querySelector('#health-signal-switch')?.classList.contains('sth-switch')).toBe(true);
    expect(hsCard.querySelector('#health-signal-switch')?.getAttribute('role')).toBe('switch');
    expect(hsCard.querySelector('#health-signal-details')?.classList.contains('sth-switch')).toBe(true);
    expect(hsCard.querySelector('#health-signal-details')?.getAttribute('role')).toBe('switch');
  });

  it('opens diagnostics-preview side sheet with semantic banner classes (no emojis), download button, and net-dialog <dialog> support', async () => {
    const diagHtml = readHtml('windows/diagnostics-preview.html');
    document.body.innerHTML = diagHtml;
    const dlSpy = vi.spyOn(api, 'downloadBlob').mockResolvedValue('kiboto_diagnostics.zip');
    const { openDiagnosticsPreviewModal, closeDiagnosticsPreviewModal } =
      await import('../components/management/system.js');
    openDiagnosticsPreviewModal({
      executive_status: 'CRITICAL',
      platform: 'linux',
      support_markdown: '# Summary',
      alerts: [
        { level: 'critical', message: 'Disk fault' },
        { level: 'warn', message: 'High temp' },
      ],
      memory: { pct: 40, used_gb: 8, total_gb: 20 },
      storage: { pools_count: 1, disks_count: 4, standby_count: 2 },
      docker: { running: 3, total: 3, restarting: 0, dead: 0 },
      vms: { active_vm_count: 1, total_vm_count: 2 },
    });
    const sheet = /** @type {HTMLDialogElement} */ (document.getElementById('diagnostics-preview-modal-overlay'));
    expect(sheet.hasAttribute('open')).toBe(true);
    expect(sheet.querySelector('#diagnostics-preview-banner .kb-note--crit')).not.toBeNull();
    expect(sheet.querySelector('#diagnostics-preview-banner')?.textContent).not.toMatch(/[🟢🚨⚠️🔴🟡]/);

    // ATTENTION_REQUIRED state uses .kb-note--warn
    openDiagnosticsPreviewModal({ executive_status: 'ATTENTION_REQUIRED', support_markdown: '# Warn' });
    expect(sheet.querySelector('#diagnostics-preview-banner .kb-note--warn')).not.toBeNull();

    // HEALTHY state uses .kb-note--ok
    openDiagnosticsPreviewModal({ executive_status: 'HEALTHY', support_markdown: '# OK' });
    expect(sheet.querySelector('#diagnostics-preview-banner .kb-note--ok')).not.toBeNull();

    // Download button in sticky footer triggers diagnostics download
    sheet.querySelector('#btn-diag-preview-download')?.click();
    await vi.waitFor(() => expect(dlSpy).toHaveBeenCalled());
    closeDiagnosticsPreviewModal();
    expect(sheet.hasAttribute('open')).toBe(false);

    // net-dialog supports native <dialog class="kb-dialog">
    const { showNetDialog, hideNetDialog } = await import('../components/management/net-dialog.js');
    const netDlg = document.createElement('dialog');
    netDlg.className = 'kb-dialog';
    netDlg.innerHTML = '<button type="button" id="nd-focus">OK</button>';
    document.body.append(netDlg);
    showNetDialog(netDlg, () => hideNetDialog(netDlg));
    expect(netDlg.hasAttribute('open')).toBe(true);
    expect(netDlg.classList.contains('open')).toBe(true);
    hideNetDialog(netDlg);
    expect(netDlg.hasAttribute('open')).toBe(false);
    expect(netDlg.classList.contains('open')).toBe(false);

    // net-sockets-dialog renders as .kb-sheet.kb-sheet--side with .kb-datatable
    vi.spyOn(api, 'get').mockResolvedValue({
      available: true,
      sockets_used: 10,
      tcp_total: 8,
      udp_total: 2,
      states: { established: 5, listen: 3 },
    });
    const { openNetSocketsDialog } = await import('../components/management/net-sockets-dialog.js');
    const sockDlg = await openNetSocketsDialog();
    expect(sockDlg.classList.contains('kb-sheet--side')).toBe(true);
    expect(sockDlg.querySelector('table.kb-datatable')).not.toBeNull();
    sockDlg.querySelector('[data-nsock-close]')?.click();
    expect(document.getElementById('net-sockets-dialog')).toBeNull();
  });
});
