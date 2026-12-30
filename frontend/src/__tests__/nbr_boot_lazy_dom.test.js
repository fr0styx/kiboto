// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { state } from '../state.js';

describe('NBR lazy DOM injection, direct loaders & deferred boot modules', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('fan-control lazily injects fan-presets.html, saves/deletes presets, and closes via buttons/Escape/backdrop', async () => {
    document.body.innerHTML = `
      <select id="fan-preset-select"><option value="quiet">Quiet</option></select>
      <button id="btn-save-fan-preset"></button>
      <button id="btn-apply-fan-preset"></button>
      <button id="btn-delete-fan-preset"></button>
      <template id="fan-presets-slot"></template>
    `;
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({
      presets: {
        quiet: {
          curve_points: [
            [30, 20],
            [60, 80],
          ],
        },
      },
    });
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ ok: true });
    const delSpy = vi.spyOn(api, 'delete').mockResolvedValue({ ok: true });
    const prevCurve = state.curvePoints;
    state.curvePoints = [
      [30, 20],
      [60, 80],
    ];
    try {
      const { initFanControl } = await import('../components/fan-control.js');
      initFanControl();

      // Clicking Save Preset lazily injects #fan-preset-modal-overlay and opens it
      document.getElementById('btn-save-fan-preset').click();
      await vi.waitFor(() => {
        const modal = document.getElementById('fan-preset-modal-overlay');
        expect(modal).not.toBeNull();
        expect(modal.classList.contains('open')).toBe(true);
      });

      // Empty name sets tone=crit and does not POST
      const input = /** @type {HTMLInputElement} */ (document.getElementById('fan-preset-name-input'));
      input.value = '   ';
      document.getElementById('fan-preset-submit-btn').click();
      expect(input.dataset.tone).toBe('crit');
      expect(postSpy).not.toHaveBeenCalled();

      // Typing resets tone, Enter submits
      input.value = 'nightly';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      expect(input.dataset.tone).toBe('plain');
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
      await vi.waitFor(() =>
        expect(postSpy).toHaveBeenCalledWith('/api/fans/presets', expect.objectContaining({ name: 'nightly' }))
      );
      expect(document.getElementById('fan-preset-modal-overlay').classList.contains('open')).toBe(false);

      // Re-open, test Escape on input, backdrop click, and global Escape
      document.getElementById('btn-save-fan-preset').click();
      expect(document.getElementById('fan-preset-modal-overlay').classList.contains('open')).toBe(true);
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(document.getElementById('fan-preset-modal-overlay').classList.contains('open')).toBe(false);

      document.getElementById('btn-save-fan-preset').click();
      document.getElementById('fan-preset-modal-overlay').click();
      expect(document.getElementById('fan-preset-modal-overlay').classList.contains('open')).toBe(false);

      document.getElementById('btn-save-fan-preset').click();
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(document.getElementById('fan-preset-modal-overlay').classList.contains('open')).toBe(false);

      // Delete preset flow: open -> cancel -> open -> Escape -> open -> confirm
      const sel = /** @type {HTMLSelectElement} */ (document.getElementById('fan-preset-select'));
      sel.value = 'quiet';
      document.getElementById('btn-delete-fan-preset').click();
      await vi.waitFor(() =>
        expect(document.getElementById('fan-preset-delete-overlay').classList.contains('open')).toBe(true)
      );
      document.getElementById('fan-delete-cancel-btn').click();
      expect(document.getElementById('fan-preset-delete-overlay').classList.contains('open')).toBe(false);

      document.getElementById('btn-delete-fan-preset').click();
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(document.getElementById('fan-preset-delete-overlay').classList.contains('open')).toBe(false);

      document.getElementById('btn-delete-fan-preset').click();
      document.getElementById('fan-delete-confirm-btn').click();
      await vi.waitFor(() => expect(delSpy).toHaveBeenCalledWith('/api/fans/presets/quiet'));
      expect(getSpy).toHaveBeenCalled();
    } finally {
      state.curvePoints = prevCurve;
    }
  });

  it('management/system lazily injects diagnostics-preview.html, opens summary, copies, and closes', async () => {
    document.body.innerHTML = `
      <button id="btn-preview-diagnostics">Preview</button>
      <template id="diagnostics-preview-slot"></template>
    `;
    const sample = {
      executive_status: 'HEALTHY',
      alerts: [],
      support_markdown: '# Diagnostics OK',
      cards: [{ label: 'CPU', value: '42 C', status: 'ok' }],
    };
    vi.spyOn(api, 'get').mockResolvedValue(sample);
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
    document.execCommand = vi.fn(() => true);

    const sys = await import('../components/management/system.js');

    // First path: openDiagnosticsPreviewModal before DOM exists triggers ensureDiagnosticsPreviewDom()
    sys.openDiagnosticsPreviewModal(sample);
    await vi.waitFor(() => {
      const ov = document.getElementById('diagnostics-preview-modal-overlay');
      expect(ov).not.toBeNull();
      expect(ov.classList.contains('open')).toBe(true);
    });
    expect(document.getElementById('diagnostics-preview-md')?.textContent).toContain('Diagnostics OK');

    // Close via close button, reopen via previewDiagnosticsSummary(), click copy & backdrop
    document.getElementById('diagnostics-preview-close')?.click();
    expect(document.getElementById('diagnostics-preview-modal-overlay')?.classList.contains('open')).toBe(false);

    await sys.previewDiagnosticsSummary();
    expect(document.getElementById('diagnostics-preview-modal-overlay')?.classList.contains('open')).toBe(true);
    document.getElementById('btn-diag-preview-copy')?.click();
    document.getElementById('diagnostics-preview-modal-overlay')?.click();
    expect(document.getElementById('diagnostics-preview-modal-overlay')?.classList.contains('open')).toBe(false);
  });

  it('users.js lazily injects user-dialogs.html, scopes .modal-close-btn, returns Promise, and opens 2FA setup', async () => {
    document.body.innerHTML = `
      <div id="unrelated-modal" class="smart-modal-backdrop open">
        <button id="unrelated-close" class="modal-close-btn">X</button>
      </div>
      <template id="user-dialogs-slot"></template>
    `;
    const unrelatedSpy = vi.fn();
    document.getElementById('unrelated-close').onclick = unrelatedSpy;

    vi.spyOn(api, 'post').mockResolvedValue({
      secret: 'JBSWY3DPEHPK3PXP',
      qr_uri: 'otpauth://totp/Kiboto:alice?secret=JBSWY3DPEHPK3PXP',
    });

    const users = await import('../components/users.js');

    // showResetPasswordModal returns a Promise when injecting user-dialogs.html lazily
    const p = users.showResetPasswordModal('u1', 'alice');
    expect(typeof p?.then).toBe('function');
    await p;

    const resetModal = /** @type {HTMLDialogElement | null} */ (document.getElementById('modal-reset-password'));
    const isDialogOpen = (d) => Boolean(d && (d.open || d.hasAttribute('open')));
    expect(resetModal).not.toBeNull();
    expect(resetModal.tagName).toBe('DIALOG');
    expect(isDialogOpen(resetModal)).toBe(true);
    expect(document.getElementById('reset-pwd-username')?.textContent).toBe('@alice');

    // Unrelated modal close button handler must NOT have been overwritten
    document.getElementById('unrelated-close').click();
    expect(unrelatedSpy).toHaveBeenCalledTimes(1);

    // Scoped close button closes #modal-reset-password
    resetModal.querySelector('.modal-close-btn')?.click();
    expect(isDialogOpen(resetModal)).toBe(false);

    // Reopen and close via backdrop click (outside dialog box)
    users.showResetPasswordModal('u1', 'alice');
    expect(isDialogOpen(resetModal)).toBe(true);
    resetModal.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: -10, clientY: -10 }));
    expect(isDialogOpen(resetModal)).toBe(false);

    // Reopen and close via native dialog cancel (Escape)
    users.showResetPasswordModal('u1', 'alice');
    expect(isDialogOpen(resetModal)).toBe(true);
    resetModal.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(isDialogOpen(resetModal)).toBe(false);

    // 2FA setup also works cleanly on freshly cleared DOM (re-injecting from slot)
    document.getElementById('modal-reset-password')?.remove();
    document.getElementById('modal-setup-2fa')?.remove();
    await users.start2FASetup();
    const mfaModal = /** @type {HTMLDialogElement | null} */ (document.getElementById('modal-setup-2fa'));
    expect(mfaModal?.tagName).toBe('DIALOG');
    expect(isDialogOpen(mfaModal)).toBe(true);
  });

  it('chassis-visualizer lazily injects cloud-remote.html on openNewCloudRemoteModal', async () => {
    document.body.innerHTML = '<template id="cloud-remote-slot"></template>';
    vi.spyOn(api, 'get').mockResolvedValue({
      providers: [
        {
          type: 's3',
          name: 'S3',
          description: 'S3-compatible storage',
          fields: [{ name: 'access_key_id', label: 'Access Key', required: true }],
        },
      ],
    });
    const cv = await import('../components/chassis-visualizer.js');
    cv.resetRemoteProvidersForTesting();
    await cv.openNewCloudRemoteModal();
    const modal = document.getElementById('modal-new-cloud-remote');
    expect(modal).not.toBeNull();
    expect(modal.classList.contains('open')).toBe(true);
  });

  it('direct-loaders initFolderBrowserLazy and initModalsLazy forward globals, clicks, and events cleanly', async () => {
    document.body.innerHTML = `
      <input id="btn-copy-dst" value="/data/photos" />
      <button id="btn-browse-dst">Browse</button>
      <template id="folder-browser-slot"></template>
      <template id="smart-modal-slot"></template>
      <template id="event-detail-slot"></template>
    `;
    vi.spyOn(api, 'get').mockResolvedValue({ path: '/data/photos', parent: '/data', dirs: [] });
    const prevStats = state.latestStats;
    state.latestStats = {
      cpu: { temp: 44, util: 15, model: 'Test', cores: 4 },
      mem: { used_gb: 4, total_gb: 16, pct: 25 },
      storage: { used: '1 TB', total: '4 TB', pct: 25 },
      disks: [],
      fans: [],
      ip: '192.168.1.10',
      net: { tx: '0 B/s', rx: '0 B/s' },
    };
    try {
      const loaders = await import('../direct-loaders.js');
      loaders.initFolderBrowserLazy();
      loaders.initModalsLazy();

      // Trigger folder browser via #btn-browse-dst delegated click
      document.getElementById('btn-browse-dst').click();
      await vi.waitFor(() => {
        const fb = document.getElementById('folder-browser-modal');
        expect(fb).not.toBeNull();
        expect(fb.classList.contains('open')).toBe(true);
      });

      // Trigger window.openFolderBrowser wrapper
      await window.openFolderBrowser('/data/photos', null);
      expect(document.getElementById('folder-browser-modal')?.classList.contains('open')).toBe(true);

      // Trigger modals via event bus and window globals
      KibotoEventBus.emit('modal:metric:open', 'cpu');
      await vi.waitFor(() => {
        const sm = document.getElementById('smart-modal-overlay');
        expect(sm).not.toBeNull();
        expect(sm.classList.contains('open')).toBe(true);
      });
      window.closeSmartModal();
      await vi.waitFor(() =>
        expect(document.getElementById('smart-modal-overlay')?.classList.contains('open')).toBe(false)
      );

      KibotoEventBus.emit('modal:event-detail:open', {
        timestamp: '2026-01-01T00:00:00Z',
        severity: 'info',
        category: 'system',
        title: 'Booted',
        message: 'System started',
      });
      await vi.waitFor(() => {
        const ed = document.getElementById('event-detail-modal-overlay');
        expect(ed).not.toBeNull();
        expect(ed.classList.contains('open')).toBe(true);
      });
      window.closeEventDetailModal();
      await vi.waitFor(() =>
        expect(document.getElementById('event-detail-modal-overlay')?.classList.contains('open')).toBe(false)
      );

      await window.openEventDetailModal({
        timestamp: '2026-01-01T00:00:00Z',
        severity: 'warning',
        category: 'disk',
        title: 'Check',
        message: 'Detail',
      });
      expect(document.getElementById('event-detail-modal-overlay')?.classList.contains('open')).toBe(true);
    } finally {
      state.latestStats = prevStats;
    }
  });

  it('command-palette facade handles Cmd/Ctrl+K, VM RDP guard, openCommandPalette, and lazySpotlightIndex', async () => {
    document.body.innerHTML = '<div class="vm-rdp-screen"><input id="rdp-in" /></div><button id="other"></button>';
    const cp = await import('../components/command-palette.js');
    cp.initCommandPalette();

    // Key inside .vm-rdp-screen is NOT intercepted
    const rdpEv = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true });
    document.getElementById('rdp-in').dispatchEvent(rdpEv);
    expect(rdpEv.defaultPrevented).toBe(false);

    // Key outside .vm-rdp-screen IS intercepted and loads spotlight lazily
    const normEv = new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true, cancelable: true });
    document.getElementById('other').dispatchEvent(normEv);
    expect(normEv.defaultPrevented).toBe(true);

    // Explicit openCommandPalette loads and delegates cleanly
    await cp.openCommandPalette('fan');
    expect(typeof window.openSpotlight).toBe('function');
  });

  it('device.js registerPhoneShell/requestPhoneShell coordinates sync handoff regardless of script order', async () => {
    vi.resetModules();
    const devA = await import('../device.js');
    const spyA = vi.fn();
    devA.registerPhoneShell(spyA);
    expect(spyA).not.toHaveBeenCalled();
    expect(devA.requestPhoneShell()).toBe(true);
    expect(spyA).toHaveBeenCalledTimes(1);
    expect(devA.requestPhoneShell()).toBe(true);
    expect(spyA).toHaveBeenCalledTimes(1);

    vi.resetModules();
    const devB = await import('../device.js');
    const spyB = vi.fn();
    expect(devB.requestPhoneShell()).toBe(false);
    devB.registerPhoneShell(spyB);
    expect(spyB).toHaveBeenCalledTimes(1);
  });
});
