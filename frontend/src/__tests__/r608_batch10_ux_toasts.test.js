import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const apiMock = {
  get: vi.fn(),
  put: vi.fn(),
  post: vi.fn(),
};
vi.mock('../api.js', () => ({ api: apiMock }));

describe('Batch 10 (r608): top-layer toasts, bottom sheet focus restore, Setup Wizard Step 6, and edition badge', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiMock.get.mockReset();
    apiMock.put.mockReset();
    apiMock.post.mockReset();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('reparents #top-toast-container into an open modal <dialog> so toasts paint above backdrop', async () => {
    const dlg = document.createElement('dialog');
    dlg.setAttribute('open', '');
    dlg.matches = (sel) => sel === ':modal';
    document.body.append(dlg);

    const { showToast } = await import('../toast.js');
    showToast('Saved inside dialog', 'success');

    const container = document.getElementById('top-toast-container');
    expect(container).toBeTruthy();
    expect(dlg.contains(container)).toBe(true);
  });

  it('traps Tab focus and restores prior focus on showBottomSheet close', async () => {
    const trigger = document.createElement('button');
    trigger.textContent = 'Open';
    document.body.append(trigger);
    trigger.focus();

    const { showBottomSheet } = await import('../toast.js');
    showBottomSheet({
      title: 'Sheet',
      items: [{ label: 'Action 1', onClick: vi.fn() }],
    });

    const sheet = document.getElementById('mobile-bottom-sheet');
    expect(sheet).toBeTruthy();
    const cancelBtn = sheet.querySelector('#sheet-cancel-btn');
    cancelBtn.focus();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    // Escape closes and restores focus to trigger
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.activeElement).toBe(trigger);
  });

  it('does not inject placeholder alert URLs into #setup-notif-url on chip click and associates labels with inputs', async () => {
    document.body.innerHTML = `
      <div id="setup-alert-presets">
        <button type="button" data-alert-preset="tgram://bot_token/chat_id">Telegram</button>
      </div>
      <div id="setup-alert-structured" hidden></div>
      <input id="setup-notif-url" value="" />
    `;
    const { wireAlertPresets } = await import('../components/setup-wizard.js');
    wireAlertPresets();

    document.querySelector('[data-alert-preset]')?.click();
    const urlInput = /** @type {HTMLInputElement} */ (document.getElementById('setup-notif-url'));
    // Must stay blank until user types real credentials
    expect(urlInput.value).toBe('');

    const labels = [...document.querySelectorAll('#setup-alert-structured label')];
    const inputs = [...document.querySelectorAll('#setup-alert-structured input')];
    expect(labels.length).toBeGreaterThan(0);
    expect(labels[0].htmlFor).toBe(inputs[0].id);
  });

  it('un-hides #suite-brand-badge on Kiboto OS even for non-admin users', async () => {
    document.body.innerHTML = '<span id="suite-brand-badge" hidden>Beta</span>';
    apiMock.get.mockResolvedValueOnce({ edition: 'os' });
    const { detectServerZone, _resetForTests } = await import('../time-zone-prefs.js');
    _resetForTests();

    await detectServerZone({ username: 'family_member', scopes: ['files:read'] });
    await new Promise((r) => setTimeout(r, 10));
    expect(document.getElementById('suite-brand-badge')?.hidden).toBe(false);
  });
});
