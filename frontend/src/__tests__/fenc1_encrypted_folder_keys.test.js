import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import {
  encryptedFoldersBody,
  keyForm,
  passwordForm,
  renderEncryptedFolders,
} from '../components/encrypted-folders.js';

const flush = () => new Promise((r) => setTimeout(r, 0));
const KEY = Array(8).fill('0123abcd').join('-');

function rowFor(name) {
  const mount = document.createElement('div');
  const row = document.createElement('div');
  row.className = 'ef-row';
  row.dataset.name = name;
  const actions = document.createElement('div');
  actions.className = 'ef-actions';
  row.append(actions);
  mount.append(row);
  return { mount, row };
}

const info = (folder) => ({ available: true, can_manage: true, shares: ['Family'], folders: [folder] });

describe('opening an encrypted folder with its recovery key, and a new password', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue(info({ name: 'Taxes', share: 'Family', unlocked: false, people: null }));
  });

  it('offers both to people who manage shares, the key only while it is locked', () => {
    const locked = encryptedFoldersBody(info({ name: 'Taxes', share: 'Family', unlocked: false, people: null }));
    expect(locked.querySelector('[data-ef="key"]').textContent).toBe('Open with recovery key');
    expect(locked.querySelector('[data-ef="password"]').textContent).toBe('Change password');
    const open = encryptedFoldersBody(info({ name: 'Taxes', share: 'Family', unlocked: true, people: null }));
    expect(open.querySelector('[data-ef="key"]')).toBe(null);
    expect(open.querySelector('[data-ef="password"]')).not.toBe(null);
    const person = encryptedFoldersBody({
      ...info({ name: 'T', share: 'Family', unlocked: false }),
      can_manage: false,
    });
    expect(person.querySelector('[data-ef="key"], [data-ef="password"]')).toBe(null);
  });

  it('opens it with the key as typed', async () => {
    api.post.mockResolvedValue({ unlocked: true });
    const { mount, row } = rowFor('Taxes');
    const form = keyForm(mount, row);
    expect(row.querySelector('.ef-actions .is-primary').textContent).toBe('Open it');
    form.querySelector('[name="key"]').value = KEY;
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/encrypted-folders/Taxes/unlock-with-key', { recovery_key: KEY });
    expect(showToast).toHaveBeenCalledWith(
      'The folder is open. Give it a new password with Change password.',
      'success'
    );
  });

  it('changes the password with the current one or the key', async () => {
    api.put.mockResolvedValue({ changed: true });
    const { mount, row } = rowFor('Taxes');
    const form = passwordForm(mount, row);
    const set = (n, v) => (form.querySelector(`[name="${n}"]`).value = v);
    set('current', 'correct horse battery');
    set('new', 'a brand new password');
    set('again', 'a different one');
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    expect(api.put).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith('The two passwords are not the same.', 'error');
    set('again', 'a brand new password');
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(api.put).toHaveBeenLastCalledWith('/api/encrypted-folders/Taxes/password', {
      secret: 'correct horse battery',
      new_password: 'a brand new password',
      with_key: false,
    });
    const useKey = form.querySelector('[name="with_key"]');
    useKey.checked = true;
    useKey.dispatchEvent(new Event('change'));
    const current = form.querySelector('[name="current"]');
    expect(current.type).toBe('text');
    expect(current.closest('label').textContent).toContain('Recovery key');
    set('current', KEY);
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(api.put).toHaveBeenLastCalledWith('/api/encrypted-folders/Taxes/password', {
      secret: KEY,
      new_password: 'a brand new password',
      with_key: true,
    });
    useKey.checked = false;
    useKey.dispatchEvent(new Event('change'));
    expect(current.type).toBe('password');
  });

  it('opens the forms from the row and Cancel puts the actions back', async () => {
    const mount = document.createElement('div');
    await renderEncryptedFolders(mount);
    mount.querySelector('[data-ef="key"]').click();
    expect(mount.querySelector('[data-ef-form="key"]')).not.toBe(null);
    const cancel = [...mount.querySelectorAll('button')].find((b) => b.textContent === 'Cancel');
    cancel.click();
    await flush();
    expect(mount.querySelector('[data-ef-form="key"]')).toBe(null);
    mount.querySelector('[data-ef="password"]').click();
    expect(mount.querySelector('[data-ef-form="password"]')).not.toBe(null);
  });

  it('shows an open folder in Files at the path the server gives', async () => {
    api.get.mockResolvedValue(info({ name: 'Taxes', share: 'Family', unlocked: true, path: '/mnt/encrypted/Taxes' }));
    const open = vi.fn();
    window.openFileManager = open;
    const mount = document.createElement('div');
    await renderEncryptedFolders(mount);
    mount.querySelector('[data-ef="files"]').click();
    expect(open).toHaveBeenCalledWith('/mnt/encrypted/Taxes');
    delete window.openFileManager;
  });
});
