import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiMock = {
  put: vi.fn(),
  post: vi.fn(),
};
vi.mock('../api.js', () => ({ api: apiMock }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

describe('Batch 3.2b (r570): Pool encryption Strict Secure Boot PCR 7 UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiMock.put.mockReset();
    apiMock.post.mockReset();
  });

  it('requires recovery key confirmation when Strict Secure Boot lock (PCR 7) is toggled on', async () => {
    apiMock.put.mockResolvedValueOnce({ auto_unlock: true, strict_pcr7: true });
    const { openPoolEncryptionDialog } = await import('../components/pool-encryption.js');
    const done = vi.fn();
    openPoolEncryptionDialog({ id: 'tank', name: 'tank', auto_unlock: false }, done);

    const dlg = document.querySelector('dialog');
    expect(dlg?.textContent).toContain('unencrypted OS disk');

    const pwd = /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-admin-pwd'));
    const rk = /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-enable-rk'));
    const pcr7 = /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-strict-pcr7'));
    const wrap = /** @type {HTMLElement} */ (dlg.querySelector('#pe-rk-confirm-wrap'));
    const confirm = /** @type {HTMLInputElement} */ (dlg.querySelector('#pe-rk-confirmed'));
    const toggleBtn = /** @type {HTMLButtonElement} */ (dlg.querySelector('#pe-toggle-auto'));

    pwd.value = 'secret-pass';
    rk.value = 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF';
    expect(wrap.hidden).toBe(true);

    pcr7.checked = true;
    pcr7.dispatchEvent(new Event('change'));
    expect(wrap.hidden).toBe(false);

    // Without confirmation checkbox, API must not be called
    toggleBtn.click();
    await Promise.resolve();
    expect(apiMock.put).not.toHaveBeenCalled();
    expect(dlg.querySelector('#pe-manage-error')?.textContent).toContain('PCR 7');

    // Confirm and submit
    confirm.checked = true;
    toggleBtn.click();
    await new Promise((r) => setTimeout(r, 10));

    expect(apiMock.put).toHaveBeenCalledWith('/api/storage/pools/tank/auto-unlock', {
      enabled: true,
      recovery_key: 'AAAA-BBBB-CCCC-DDDD-EEEE-FFFF',
      current_password: 'secret-pass',
      strict_pcr7: true,
      recovery_key_confirmed: true,
    });
    expect(done).toHaveBeenCalled();
    expect(dlg.textContent).toContain('Strict Secure Boot lock (TPM PCR 7)');
  });
});
