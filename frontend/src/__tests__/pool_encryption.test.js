import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
  },
}));

vi.mock('../toast.js', async (importOriginal) => {
  const orig = /** @type {any} */ (await importOriginal());
  return { ...orig, showToast: vi.fn() };
});

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { encryptionBadgeHtml, encryptionButtonHtml } from '../components/chassis-visualizer.js';
import {
  openPoolEncryptionDialog,
  openRecoveryKeyDialog,
  openUnlockPoolDialog,
} from '../components/pool-encryption.js';

describe('Pool encryption UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('renders encryption badges and action buttons appropriately', () => {
    expect(encryptionBadgeHtml({ id: 'plain', encrypted: false })).toBe('');
    expect(encryptionButtonHtml({ id: 'plain', encrypted: false }, false)).toBe('');

    const unlocked = { id: 'vault', name: 'vault', encrypted: true, locked: false, auto_unlock: true };
    expect(encryptionBadgeHtml(unlocked)).toContain('Encrypted');
    expect(encryptionButtonHtml(unlocked, false)).toContain('btn-pool-encryption');
    expect(encryptionButtonHtml(unlocked, true)).toBe('');

    const locked = { id: 'vault', name: 'vault', encrypted: true, locked: true, auto_unlock: false };
    expect(encryptionBadgeHtml(locked)).toContain('Locked');
    expect(encryptionButtonHtml(locked, false)).toContain('btn-pool-unlock');
  });

  it('requires confirming recovery key backup before closing recovery dialog', () => {
    const dlg = openRecoveryKeyDialog('vault', 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF', {
      autoUnlock: true,
      sealedTo: 'chip',
    });
    expect(dlg.querySelector('#pe-rk-value')?.textContent).toBe('AAAA-BBBB-CCCC-DDDD-EEEE-FFFF');
    const doneBtn = /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-rk-done'));
    const check = /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-rk-confirm'));
    expect(doneBtn.disabled).toBe(true);
    check.checked = true;
    check.dispatchEvent(new Event('change'));
    expect(doneBtn.disabled).toBe(false);
    doneBtn.click();
    expect(document.getElementById('pool-recovery-key-dialog')).toBeNull();
  });

  it('unlocks a locked pool via saved key or recovery key', async () => {
    vi.mocked(api.post).mockResolvedValue({ status: 'unlocked' });
    const done = vi.fn();
    const dlg = openUnlockPoolDialog('vault', 'vault', { autoUnlock: true }, done);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-unlock-saved')).click();
    await vi.waitFor(() => expect(done).toHaveBeenCalledTimes(1));
    expect(api.post).toHaveBeenCalledWith('/api/storage/pools/vault/unlock', { use_saved: true });

    const done2 = vi.fn();
    const dlg2 = openUnlockPoolDialog('vault', 'vault', { autoUnlock: false }, done2);
    /** @type {HTMLInputElement} */ (dlg2.querySelector('#pe-unlock-key')).value = 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF';
    /** @type {HTMLInputElement} */ (dlg2.querySelector('#pe-unlock-remember')).checked = true;
    dlg2.querySelector('#pe-unlock-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(done2).toHaveBeenCalledTimes(1));
    expect(api.post).toHaveBeenCalledWith('/api/storage/pools/vault/unlock', {
      recovery_key: 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF',
      remember: true,
      use_saved: false,
    });
  });

  it('says why a locked pool did not open by itself when the stored keys were not found', async () => {
    const pool = { id: 'vault', name: 'vault', encrypted: true, locked: true, auto_unlock: false };
    expect(encryptionBadgeHtml(pool)).not.toContain('Stored keys not found');
    const unseen = { ...pool, keys_unseen: true };
    expect(encryptionBadgeHtml(unseen)).toContain('Stored keys not found');
    expect(encryptionBadgeHtml(unseen)).toContain('did not mount at this start');
    expect(encryptionButtonHtml(unseen, false)).toContain('data-store-missing="1"');
    expect(encryptionButtonHtml(pool, false)).not.toContain('data-store-missing');

    vi.mocked(api.post).mockResolvedValue({ status: 'unlocked' });
    const done = vi.fn();
    const dlg = openUnlockPoolDialog('vault', 'vault', { autoUnlock: false, storeMissing: true }, done);
    expect(dlg.querySelector('#pe-keys-unseen')?.textContent).toContain('restart the machine');
    expect(dlg.querySelector('#pe-unlock-remember')).toBeNull(); // a key stored now would be hidden again
    /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-unlock-key')).value = 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF';
    dlg.querySelector('#pe-unlock-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(done).toHaveBeenCalledTimes(1));
    expect(api.post).toHaveBeenCalledWith('/api/storage/pools/vault/unlock', {
      recovery_key: 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF',
      remember: false,
      use_saved: false,
    });
  });

  it('says when the machine recovery key could not be kept on the pool after an unlock', async () => {
    vi.mocked(api.post).mockResolvedValue({ status: 'unlocked', box_failed: true });
    const done = vi.fn();
    const dlg = openUnlockPoolDialog('vault', 'vault', { autoUnlock: true }, done);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-unlock-saved')).click();
    await vi.waitFor(() => expect(done).toHaveBeenCalledTimes(1));
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('only the pool’s own recovery key'), 'error');
  });

  it('toggles auto-unlock, rotates key, and locks an unlocked encrypted pool', async () => {
    vi.mocked(api.put).mockResolvedValue({ pool_id: 'vault', auto_unlock: false });
    vi.mocked(api.post).mockResolvedValue({
      status: 'rotated',
      recovery_key: '1111-2222-3333-4444-5555-6666',
      auto_unlock: false,
    });
    const done = vi.fn();
    const dlg = openPoolEncryptionDialog({ id: 'vault', name: 'vault', auto_unlock: true }, done);
    /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-admin-pwd')).value = 'secret';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-toggle-auto')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledWith('/api/storage/pools/vault/auto-unlock', {
      enabled: false,
      recovery_key: '',
      current_password: 'secret',
    });

    /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-admin-pwd')).value = 'secret';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-rotate-key')).click();
    await vi.waitFor(() => expect(document.getElementById('pool-recovery-key-dialog')).not.toBeNull());
    expect(api.post).toHaveBeenCalledWith(
      '/api/storage/pools/vault/rotate-key',
      { current_password: 'secret' },
      { confirmed: true }
    );

    vi.mocked(api.post).mockResolvedValue({ status: 'locked' });
    const doneLock = vi.fn();
    const dlg2 = openPoolEncryptionDialog({ id: 'vault', name: 'vault', auto_unlock: true }, doneLock);
    /** @type {HTMLButtonElement} */ (dlg2.querySelector('#pe-lock-pool')).click();
    await vi.waitFor(() => expect(doneLock).toHaveBeenCalledTimes(1));
    expect(api.post).toHaveBeenCalledWith('/api/storage/pools/vault/lock', {}, { confirmed: true });
  });

  it('says when automatic unlock could not be set up, and the key is still shown', () => {
    const dlg = openRecoveryKeyDialog('vault', 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF', {
      autoFailed: true,
      autoUnlock: false,
    });
    expect(dlg.querySelector('#pe-rk-value')?.textContent).toBe('AAAA-BBBB-CCCC-DDDD-EEEE-FFFF');
    expect(dlg.textContent).toContain('could not be set up');
  });

  it('handles copy button, empty inputs, enabling auto-unlock, and API errors', async () => {
    Object.assign(navigator, {
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    const dlg = openRecoveryKeyDialog('vault', 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF', {
      autoUnlock: false,
      rotated: true,
    });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-rk-copy')).click();
    await vi.waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('AAAA-BBBB-CCCC-DDDD-EEEE-FFFF'));
    const cancelEv = new Event('cancel', { cancelable: true });
    dlg.dispatchEvent(cancelEv);
    expect(cancelEv.defaultPrevented).toBe(true);

    // Unlock validation + API failure
    const udlg = openUnlockPoolDialog('vault', 'vault', { autoUnlock: false });
    udlg.querySelector('#pe-unlock-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(/** @type {HTMLElement} */ (udlg.querySelector('#pe-unlock-error')).hidden).toBe(false);
    vi.mocked(api.post).mockRejectedValueOnce(new Error('wrong key'));
    /** @type {HTMLInputElement} */ (udlg.querySelector('#pe-unlock-key')).value = 'BAD-KEY';
    udlg.querySelector('#pe-unlock-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(udlg.querySelector('#pe-unlock-error')?.textContent).toContain('wrong key'));
    /** @type {HTMLButtonElement} */ (udlg.querySelector('[data-pe-close]')).click();

    // Manage dialog: missing password, missing key when enabling auto-unlock, then succeed
    const mdlg = openPoolEncryptionDialog({ id: 'vault', name: 'vault', auto_unlock: false });
    /** @type {HTMLButtonElement} */ (mdlg.querySelector('#pe-toggle-auto')).click();
    expect(/** @type {HTMLElement} */ (mdlg.querySelector('#pe-manage-error')).hidden).toBe(false);
    /** @type {HTMLInputElement} */ (mdlg.querySelector('#pe-admin-pwd')).value = 'secret';
    /** @type {HTMLButtonElement} */ (mdlg.querySelector('#pe-toggle-auto')).click();
    expect(/** @type {HTMLElement} */ (mdlg.querySelector('#pe-manage-error')).hidden).toBe(false);
    vi.mocked(api.put).mockResolvedValueOnce({ pool_id: 'vault', auto_unlock: true });
    /** @type {HTMLInputElement} */ (mdlg.querySelector('#pe-enable-rk')).value = 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF';
    /** @type {HTMLButtonElement} */ (mdlg.querySelector('#pe-toggle-auto')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    /** @type {HTMLButtonElement} */ (mdlg.querySelector('[data-pe-close]')).click();
  });

  it('sends the current recovery key when rotating the key of a pool that does not unlock by itself', async () => {
    vi.mocked(api.post).mockResolvedValue({ status: 'rotated', recovery_key: '1111-2222-3333-4444-5555-6666' });
    const dlg = openPoolEncryptionDialog({ id: 'vault', name: 'vault', auto_unlock: false }, vi.fn());
    /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-admin-pwd')).value = 'secret';
    /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-enable-rk')).value = ' AAAA-BBBB-CCCC-DDDD-EEEE-FFFF ';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-rotate-key')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith(
      '/api/storage/pools/vault/rotate-key',
      { current_password: 'secret', current_key: 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF' },
      { confirmed: true }
    );
  });
});
