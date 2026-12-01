// E11: the SFTP dialog sets SFTP's port and the ways to sign in (POST /api/sftp/config had no caller);
// the line under the status shows the real port, not the 2222 the page was written with.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import fs from 'fs';
import path from 'path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { installSftpSettings, portLine } = await import('../components/sftp-settings.js');

const HTML = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');

function dialog() {
  document.body.innerHTML = `<div id="modal-sftp-users"><div class="smart-modal-body">
    <div class="sftp-row-box"></div><div class="sftp-row-xs-box"></div></div></div>`;
  return document.getElementById('modal-sftp-users');
}

async function open(fold) {
  fold.open = true;
  fold.dispatchEvent(new Event('toggle'));
  await vi.waitFor(() => expect(document.getElementById('sftp-set-port').value).not.toBe(''));
}

describe('SFTP port and sign-in', () => {
  beforeEach(() => vi.clearAllMocks());

  it('sits once under the status and shows the saved settings when opened', async () => {
    const modal = dialog();
    const fold = installSftpSettings(modal, null);
    expect(installSftpSettings(modal, null)).toBeNull(); // opening the dialog again adds no second one
    expect(modal.querySelector('.sftp-row-box').nextElementSibling).toBe(fold);
    expect(api.get).not.toHaveBeenCalled();
    api.get.mockResolvedValue({ port: 2300, allow_password_auth: false, allow_pubkey_auth: true });
    await open(fold);
    expect(document.getElementById('sftp-set-port').value).toBe('2300');
    expect(document.getElementById('sftp-set-password').checked).toBe(false);
    expect(document.getElementById('sftp-set-key').checked).toBe(true);
  });

  it('saves, says when SFTP started again, and refreshes the dialog', async () => {
    const onSaved = vi.fn();
    const fold = installSftpSettings(dialog(), onSaved);
    api.get.mockResolvedValue({ port: 2222, allow_password_auth: true, allow_pubkey_auth: true });
    await open(fold);
    document.getElementById('sftp-set-port').value = '2300';
    document.getElementById('sftp-set-password').checked = false;
    api.post.mockResolvedValue({ status: 'ok', restarted: true });
    fold.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/sftp/config', {
      port: 2300,
      allow_password_auth: false,
      allow_pubkey_auth: true,
    });
    expect(showToast).toHaveBeenCalledWith('Saved. SFTP started again on port 2300.', 'success');
  });

  it('keeps at least one way to sign in and a port in range, before asking the server', async () => {
    const fold = installSftpSettings(dialog(), null);
    api.get.mockResolvedValue({ port: 2222, allow_password_auth: true, allow_pubkey_auth: true });
    await open(fold);
    const form = fold.querySelector('form');
    const err = fold.querySelector('.fw-error');
    document.getElementById('sftp-set-password').checked = false;
    document.getElementById('sftp-set-key').checked = false;
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    expect(err.hidden).toBe(false);
    expect(err.textContent).toContain('nobody could sign in');
    document.getElementById('sftp-set-key').checked = true;
    document.getElementById('sftp-set-port').value = '80';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    expect(err.textContent).toBe('Choose a port from 1024 to 65535.');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('says so when the settings cannot be read or saved', async () => {
    const fold = installSftpSettings(dialog(), null);
    api.get.mockRejectedValue(new Error('500'));
    fold.open = true;
    fold.dispatchEvent(new Event('toggle'));
    const err = fold.querySelector('.fw-error');
    await vi.waitFor(() => expect(err.hidden).toBe(false));
    expect(err.textContent).toBe("Couldn't read the SFTP settings.");
    document.getElementById('sftp-set-port').value = '2222';
    document.getElementById('sftp-set-password').checked = true;
    api.post.mockRejectedValue(new Error('Keep passwords or keys on'));
    fold.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(err.textContent).toBe('Keep passwords or keys on'));
  });

  it('the line under the status names the real port', () => {
    expect(portLine(2300)).toBe('Port 2300 · each account sees only its own folders');
    expect(HTML).toContain('id="sftp-port-line"');
    expect(HTML).not.toContain('Port: 2222');
  });
});
