import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}));

vi.mock('../toast.js', async (importOriginal) => {
  const orig = /** @type {any} */ (await importOriginal());
  return { ...orig, showToast: vi.fn() };
});

import { api } from '../api.js';
import { encryptionBadgeHtml, encryptionButtonHtml } from '../components/chassis-visualizer.js';
import * as dialogs from '../components/pool-encryption.js';
import { showToast } from '../toast.js';

const SHOWN = ['AAAA', 'BBBB', 'CCCC', 'DDDD', 'EEEE', 'FFFF'].join('-');

/** @param {Element} dlg @param {string} value */
function typeBack(dlg, value) {
  /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-newkey-typed')).value = value;
  dlg.querySelector('#pe-newkey-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
}

describe('Recovery key rotation in two steps', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('shows the new key, then asks for it typed back before the old one goes', async () => {
    vi.mocked(api.post).mockResolvedValueOnce({ status: 'pending', recovery_key: SHOWN, expires_at: 0 });
    const done = vi.fn();
    const dlg = dialogs.openPoolEncryptionDialog({ id: 'vault', name: 'vault', auto_unlock: true }, done);
    /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-admin-pwd')).value = 'pw';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-rotate-key')).click();
    await vi.waitFor(() => expect(document.getElementById('pe-newkey-form')).not.toBeNull());
    const confirm = /** @type {HTMLElement} */ (document.getElementById('pool-recovery-key-dialog'));
    expect(confirm.querySelector('#pe-rk-value')?.textContent).toBe(SHOWN);

    vi.mocked(api.post).mockRejectedValueOnce(Object.assign(new Error('no'), { status: 400 }));
    typeBack(confirm, 'WRONG-SHOWN');
    await vi.waitFor(() => expect(confirm.querySelector('#pe-newkey-error')?.textContent).toContain('not the new key'));
    expect(document.getElementById('pool-recovery-key-dialog')).not.toBeNull();

    vi.mocked(api.post).mockResolvedValueOnce({ status: 'rotated', auto_unlock: true });
    typeBack(confirm, SHOWN);
    await vi.waitFor(() => expect(document.getElementById('pool-recovery-key-dialog')).toBeNull());
    expect(api.post).toHaveBeenLastCalledWith('/api/storage/pools/vault/rotate-key/confirm', { recovery_key: SHOWN });
    expect(vi.mocked(showToast).mock.calls.at(-1)?.[0]).toContain('The old key no longer works');
  });

  it('closing without confirming says the old key still works', () => {
    const dlg = dialogs.openConfirmKeyDialog('vault', 'vault', SHOWN);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-newkey-later')).click();
    expect(document.getElementById('pool-recovery-key-dialog')).toBeNull();
    expect(vi.mocked(showToast).mock.calls[0][0]).toContain('old key still works');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('a waiting key shows on the pool card and in the encryption dialog, and can be removed', async () => {
    const until = Date.now() / 1000 + 3600;
    const pool = { id: 'vault', name: 'vault', encrypted: true, locked: false, key_rotation_until: until };
    expect(encryptionBadgeHtml(pool)).toContain('New key not confirmed');
    expect(encryptionBadgeHtml({ ...pool, key_rotation_until: 0 })).not.toContain('New key');
    expect(encryptionButtonHtml(pool)).toContain(`data-key-rotation-until="${until}"`);

    vi.mocked(api.post).mockResolvedValueOnce({ status: 'cancelled' });
    const done = vi.fn();
    const dlg = dialogs.openPoolEncryptionDialog(pool, done);
    expect(dlg.querySelector('#pe-newkey-pending')?.textContent).toContain('old key still works');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-newkey-cancel')).click();
    await vi.waitFor(() => expect(done).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/storage/pools/vault/rotate-key/cancel', {});

    const again = dialogs.openPoolEncryptionDialog(pool);
    /** @type {HTMLButtonElement} */ (again.querySelector('#pe-newkey-open')).click();
    const confirm = /** @type {HTMLElement} */ (document.getElementById('pool-recovery-key-dialog'));
    expect(confirm.querySelector('#pe-rk-value')).toBeNull(); // the key is never shown a second time
    vi.mocked(api.post).mockRejectedValueOnce(Object.assign(new Error('gone'), { status: 410 }));
    typeBack(confirm, SHOWN);
    await vi.waitFor(() => expect(confirm.querySelector('#pe-newkey-error')?.textContent).toContain('No new key'));
  });
});
