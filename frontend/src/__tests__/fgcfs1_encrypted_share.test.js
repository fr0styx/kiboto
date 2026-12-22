import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import {
  encryptChoice,
  encryptedShareRow,
  lockShare,
  noNfsWhy,
  onEncryptedButton,
  openFolderKeyDialog,
  refreshEncryptedRow,
  wireEncryptChoice,
} from '../components/encrypted-share.js';

const flush = () => new Promise((r) => setTimeout(r, 0));
const KEY = 'ABCD-EFGH-JKLM-NPQR-STUV-WXYZ';

function card(s) {
  const el = document.createElement('div');
  el.innerHTML = String(encryptedShareRow(s));
  document.body.append(el);
  return el;
}

function submit(dlg, values) {
  for (const [name, value] of Object.entries(values)) dlg.querySelector(`[name="${name}"]`).value = value;
  dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
}

function form() {
  document.body.innerHTML = `
    <input type="checkbox" id="create-share-encrypt" />
    <div id="create-share-encrypt-opts" hidden>
      <input id="create-share-encrypt-pw" /><input id="create-share-encrypt-again" />
    </div>`;
  return {
    box: document.getElementById('create-share-encrypt'),
    opts: document.getElementById('create-share-encrypt-opts'),
    pw: document.getElementById('create-share-encrypt-pw'),
    again: document.getElementById('create-share-encrypt-again'),
  };
}

describe('a shared folder encrypted as a whole, on its card', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('says nothing for a plain shared folder', () => {
    expect(encryptedShareRow({ name: 'Films' })).toBe('');
    expect(noNfsWhy()).toMatch(/SMB only/);
  });

  it('offers Unlock while locked, with why it was locked', () => {
    const el = card({ name: 'Secret', encryption: { unlocked: false, reason: 'update' } });
    expect(el.querySelector('.share-enc').dataset.shareName).toBe('Secret');
    expect(el.textContent).toMatch(/Locked · after an update/);
    expect(el.querySelector('[data-enc="unlock"]')).not.toBe(null);
    expect(el.querySelector('[data-enc="lock"]')).toBe(null);
    const restarted = card({ name: 'Secret', encryption: { unlocked: false, reason: 'restart' } });
    expect(restarted.textContent).toMatch(/Locked · after a restart/);
  });

  it('offers Lock while open, and follows a refresh', () => {
    const el = card({ name: 'Secret', encryption: { unlocked: true } });
    expect(el.querySelector('[data-enc="lock"]')).not.toBe(null);
    expect(el.textContent).not.toMatch(/Locked after/);
    refreshEncryptedRow(el, { name: 'Secret', encryption: { unlocked: false } });
    expect(el.querySelector('[data-enc="unlock"]')).not.toBe(null);
    refreshEncryptedRow(el, { name: 'Secret' }); // no longer encrypted: left as it is
    expect(el.querySelector('.share-enc')).not.toBe(null);
  });

  it('unlocks with the password or key, and shows what went wrong', async () => {
    const el = card({ name: 'Den files', encryption: { unlocked: false } });
    const done = vi.fn();
    const dlg = onEncryptedButton(el.querySelector('[data-enc="unlock"]'), done);
    api.post.mockRejectedValueOnce(new Error('That password or recovery key is wrong.'));
    submit(dlg, { secret: 'wrong' });
    await flush();
    expect(dlg.querySelector('.fw-error').hidden).toBe(false);
    expect(done).not.toHaveBeenCalled();
    api.post.mockResolvedValueOnce({ unlocked: true });
    submit(dlg, { secret: 'correct horse battery staple' });
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/storage/shares/Den%20files/unlock', {
      secret: 'correct horse battery staple',
    });
    expect(done).toHaveBeenCalled();
    expect(document.getElementById('encshare-unlock')).toBe(null);
  });

  it('changes the password only when both new ones match', async () => {
    const el = card({ name: 'Secret', encryption: { unlocked: true } });
    const dlg = onEncryptedButton(el.querySelector('[data-enc="password"]'), () => {});
    submit(dlg, { secret: 'old one', next: 'a new passphrase', again: 'another' });
    await flush();
    expect(api.post).not.toHaveBeenCalled();
    expect(dlg.querySelector('.fw-error').textContent).toMatch(/not the same/);
    api.post.mockResolvedValueOnce({ changed: true });
    submit(dlg, { secret: 'old one', next: 'a new passphrase', again: 'a new passphrase' });
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/storage/shares/Secret/encryption-password', {
      secret: 'old one',
      new_password: 'a new passphrase',
    });
    dlg.remove();
  });

  it('locks, and says when something keeps it open', async () => {
    const el = card({ name: 'Secret', encryption: { unlocked: true } });
    api.post.mockResolvedValueOnce({ unlocked: false });
    const done = vi.fn();
    expect(await onEncryptedButton(el.querySelector('[data-enc="lock"]'), done)).toBe(true);
    expect(done).toHaveBeenCalled();
    api.post.mockRejectedValueOnce(new Error('Something still has a file open in it.'));
    expect(await lockShare('Secret')).toBe(false);
    expect(showToast).toHaveBeenLastCalledWith('Something still has a file open in it.', 'error');
  });

  it('can cancel a dialog', () => {
    const el = card({ name: 'Secret', encryption: { unlocked: false } });
    const dlg = onEncryptedButton(el.querySelector('[data-enc="unlock"]'), () => {});
    dlg.querySelector('[data-enc-close]').click();
    expect(document.getElementById('encshare-unlock')).toBe(null);
  });
});

describe('the recovery key of a folder just made', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('closes only once it is marked as saved', async () => {
    const closed = openFolderKeyDialog('Secret', KEY, false);
    const dlg = document.getElementById('encshare-key');
    expect(dlg.textContent).toContain(KEY);
    expect(dlg.textContent).toMatch(/did not open/);
    const done = dlg.querySelector('[data-enc-done]');
    expect(done.disabled).toBe(true);
    const cancel = new Event('cancel', { cancelable: true });
    dlg.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBe(true); // Escape doesn't lose the key
    const saved = dlg.querySelector('[data-enc-saved]');
    saved.checked = true;
    saved.dispatchEvent(new Event('change'));
    expect(done.disabled).toBe(false);
    done.click();
    expect(await closed).toBe(true);
    expect(document.getElementById('encshare-key')).toBe(null);
  });

  it('copies the key, or says to copy it by hand', async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('no'));
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    openFolderKeyDialog('Secret', KEY);
    const copy = document.querySelector('[data-enc-copy]');
    copy.click();
    await flush();
    expect(writeText).toHaveBeenCalledWith(KEY);
    expect(showToast.mock.calls.at(-1)[1]).toBe('success');
    copy.click();
    await flush();
    expect(showToast.mock.calls.at(-1)[1]).toBe('error');
    expect(document.getElementById('encshare-key').textContent).not.toMatch(/did not open/);
  });
});

describe('Encrypt this folder, in the new shared folder form', () => {
  it('is off each time the form opens, and shows its passwords when chosen', () => {
    const f = form();
    f.box.checked = true;
    f.pw.value = 'left over';
    wireEncryptChoice();
    expect(f.box.checked).toBe(false);
    expect(f.pw.value).toBe('');
    expect(f.opts.hidden).toBe(true);
    f.box.checked = true;
    f.box.onchange();
    expect(f.opts.hidden).toBe(false);
    document.body.innerHTML = '';
    expect(wireEncryptChoice()).toBe(undefined); // a page without the form
  });

  it('asks for the same long password twice, and no Time Machine (the server refuses NFS where it must)', () => {
    const f = form();
    expect(encryptChoice(false, false)).toEqual({});
    f.box.checked = true;
    f.pw.value = 'correct horse battery staple';
    f.again.value = 'something else';
    expect(encryptChoice(false, false).error).toMatch(/not the same/);
    f.pw.value = f.again.value = 'short';
    expect(encryptChoice(false, false).error).toMatch(/12 characters/);
    f.pw.value = f.again.value = 'correct horse battery staple';
    expect(encryptChoice(true, false).error).toBe(undefined); // on a ZFS pool NFS works
    expect(encryptChoice(false, true).error).toMatch(/Time Machine/);
    expect(encryptChoice(false, false)).toEqual({
      body: { encrypt: true, encrypt_password: 'correct horse battery staple' },
    });
  });
});
