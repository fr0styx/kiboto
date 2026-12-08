// OS10-SEC-5: the first passkey gives the shared folders a password of their own, shown once with
// why mapped drives stop, and the Shared folders password button shows for passkey accounts.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', async (orig) => ({
  ApiError: (await orig()).ApiError,
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  apiFetch: vi.fn(),
  auth: { setToken: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((msg, ok) => ok()),
  showPromptToast: vi.fn((title, msg, def, ok) => ok('pw')),
}));
const toast = await import('../toast.js');
const { tellSmbPassword } = await import('../components/passkeys-card.js');
const { showSmbPasswordButton } = await import('../components/smb-password.js');

function securityCard() {
  document.body.innerHTML = `<div id="users-pane-2fa"><div id="mfa-status-card">
    <button id="btn-smb-password" hidden></button><p id="smb-password-why" hidden></p>
    <div id="smb-password-box" hidden></div></div></div>`;
}

describe('shared folders password after the first passkey', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    securityCard();
  });

  it('shows the new password once with why mapped drives stop, and the button to make another', async () => {
    await tellSmbPassword({ username: 'sam', password: 'abcde-fghjk-mnpqr-stuvw' });
    const box = document.getElementById('smb-password-box');
    expect(box.hidden).toBe(false);
    expect(box.querySelector('.smb-pw-value').textContent).toBe('abcde-fghjk-mnpqr-stuvw');
    expect(box.querySelector('[role="status"]').textContent).toContain('Mapped drives stop');
    expect(box.textContent).toContain('sam');
    expect(document.getElementById('btn-smb-password').hidden).toBe(false);
    expect(document.getElementById('smb-password-why').hidden).toBe(false);
  });

  it('says to make one when the server could not', async () => {
    await tellSmbPassword(null);
    expect(toast.showToast).toHaveBeenCalledWith(expect.stringContaining('Make a shared folders password'), 'warning');
    expect(document.getElementById('smb-password-box').hidden).toBe(true);
    expect(document.getElementById('btn-smb-password').hidden).toBe(false);
  });

  it('the button follows the account', () => {
    showSmbPasswordButton(true);
    expect(document.getElementById('btn-smb-password').hidden).toBe(false);
    showSmbPasswordButton(false);
    expect(document.getElementById('btn-smb-password').hidden).toBe(true);
    expect(document.getElementById('smb-password-why').hidden).toBe(true);
  });

  it('adding the first passkey shows it, a later one does not', async () => {
    const { api } = await import('../api.js');
    const { loadPasskeysCard } = await import('../components/passkeys-card.js');
    api.get.mockResolvedValue({ passkeys: [] });
    const win = {
      PublicKeyCredential: function PKC() {},
      isSecureContext: true,
      location: { hostname: 'nas.example.ts.net' },
      prompt: vi.fn(() => 'Phone'),
    };
    await loadPasskeysCard(win);
    Object.defineProperty(globalThis.navigator, 'credentials', {
      value: { create: async () => ({ toJSON: () => ({ id: 'c' }) }) },
      configurable: true,
    });
    const options = { ticket: 't', options: { publicKey: { challenge: 'AQID', user: { id: 'dTE' } } } };
    api.post
      .mockResolvedValueOnce(options)
      .mockResolvedValueOnce({ added: { id: 'p1' }, smb_password: { username: 'sam', password: 'q-w-e-r' } });
    document.querySelector('[data-pk-add]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(document.querySelector('#smb-password-box .smb-pw-value')?.textContent).toBe('q-w-e-r')
    );
    securityCard();
    await loadPasskeysCard(win);
    api.post.mockResolvedValueOnce(options).mockResolvedValueOnce({ added: { id: 'p2' } });
    document.querySelector('[data-pk-add]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(toast.showToast).toHaveBeenLastCalledWith(expect.stringContaining('Passkey added'), 'success')
    );
    expect(document.getElementById('smb-password-box').hidden).toBe(true);
  });
});
