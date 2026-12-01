import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { api } from '../api.js';
import { keyLines, openSshKeysDialog } from '../components/management/ssh-admin-keys.js';

describe('SSH keys for the administrator account (A9)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('lists the keys by fingerprint, or says there are none', () => {
    expect(keyLines({ keys: [] })[0]).toContain('No keys yet');
    expect(keyLines({ keys: [{ type: 'ssh-ed25519', fingerprint: 'SHA256:abc', comment: 'me' }] })[0]).toBe(
      'ssh-ed25519 SHA256:abc (me)'
    );
  });

  it('sends the keys with the password and the code', async () => {
    api.get.mockResolvedValue({ user: 'kibadmin', account: false, keys: [] });
    api.put.mockResolvedValue({ keys: [] });
    const overlay = await openSshKeysDialog();
    overlay.querySelector('#ssh-keys-text').value = 'ssh-ed25519 AAAA one\n\nssh-ed25519 BBBB two';
    overlay.querySelector('#ssh-keys-password').value = 'secret-pass';
    overlay.querySelector('#ssh-keys-code').value = ' 123456 ';
    await overlay.querySelector('#ssh-keys-save').onclick();
    expect(api.put).toHaveBeenCalledWith('/api/system/machine/ssh-admin', {
      keys: ['ssh-ed25519 AAAA one', 'ssh-ed25519 BBBB two'],
      current_password: 'secret-pass',
      mfa_code: '123456',
    });
    expect(document.getElementById('ssh-keys-overlay')).toBeNull();
  });
});
