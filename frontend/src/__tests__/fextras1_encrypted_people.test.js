// fextras-1: an encrypted shared folder's lock strip in Files, a person's own password for it, and the list of who
// may open it (Settings › Shared folders), each asking the folder's password or recovery key where the owner said.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { encBar, encryptedFolders, forgetEncryptedFolders, holderOf } from '../components/fm-enc-bar.js';
import {
  fillEncBar,
  lockFolder,
  openOwnPassword,
  openPeopleEditor,
  openUnlock,
} from '../components/encshare-extras.js';
import { encryptedShareRow, onEncryptedButton } from '../components/encrypted-share.js';

const flush = () => new Promise((r) => setTimeout(r, 0));
const PATH = '/mnt/pool/Secret';
const folder = (over = {}) => ({
  name: 'Secret',
  path: PATH,
  engine: 'gocryptfs',
  unlocked: false,
  member: true,
  manage: false,
  own_passwords: true,
  own_password: false,
  ...over,
});

/** A Files pane with a list header, as paneStrip looks for it. */
function pane() {
  const box = document.createElement('div');
  const header = document.createElement('div');
  header.className = 'fm-header-row';
  const col = document.createElement('span');
  header.append(col);
  box.append(header);
  document.body.append(box);
  return { colMtime: col, loadPath: vi.fn(), box };
}

function fill(root, values) {
  for (const [name, value] of Object.entries(values)) {
    const input = /** @type {HTMLInputElement} */ (root.querySelector(`input[id$="-${name}"]`));
    input.value = value;
  }
}

const buttonNamed = (root, text) => [...root.querySelectorAll('button')].find((b) => b.textContent.trim() === text);

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  forgetEncryptedFolders();
});

describe('which folders are encrypted (fm-enc-bar.js)', () => {
  it('asks once in a while, and an older server or a refusal means none', async () => {
    api.get.mockResolvedValueOnce({ folders: [folder()] });
    expect(await encryptedFolders()).toHaveLength(1);
    expect(await encryptedFolders()).toHaveLength(1);
    expect(api.get).toHaveBeenCalledTimes(1);
    expect(api.get).toHaveBeenCalledWith('/api/storage/encrypted-shares');
    forgetEncryptedFolders();
    api.get.mockRejectedValueOnce(new Error('403'));
    expect(await encryptedFolders()).toEqual([]);
    forgetEncryptedFolders();
    api.get.mockResolvedValueOnce({});
    expect(await encryptedFolders()).toEqual([]);
  });

  it('finds the folder that is the path or holds it, and nothing beside it', () => {
    const list = [folder()];
    expect(holderOf(list, PATH)?.name).toBe('Secret');
    expect(holderOf(list, `${PATH}/photos/2024/`)?.name).toBe('Secret');
    expect(holderOf(list, '/mnt/pool/Secret2')).toBe(null);
    expect(holderOf(list, '')).toBe(null);
  });
});

describe("Files' strip for an encrypted shared folder", () => {
  it('says a locked folder is locked, with Unlock, and unlocks it with what was typed', async () => {
    api.get.mockResolvedValue({ folders: [folder()] });
    api.post.mockResolvedValue({ unlocked: true });
    const fm = pane();
    const bar = await encBar(fm, `${PATH}/docs`);
    expect(bar?.classList.contains('fm-enc-bar')).toBe(true);
    expect(bar?.dataset.encState).toBe('locked');
    expect(bar?.getAttribute('role')).toBe('status');
    expect(bar?.textContent).toMatch(/locked: unlock it/);
    expect(buttonNamed(bar, 'Lock')).toBe(undefined);
    buttonNamed(bar, 'Unlock').click();
    const dlg = document.getElementById('encx-unlock');
    expect(dlg?.getAttribute('role')).toBe(null); // the backdrop; the box inside is the dialog
    expect(dlg?.querySelector('[role="dialog"]')).not.toBe(null);
    fill(dlg, { secret: 'correct horse battery staple' });
    buttonNamed(dlg, 'Unlock').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/storage/shares/Secret/unlock', {
      secret: 'correct horse battery staple',
    });
    expect(showToast).toHaveBeenCalledWith('Secret is unlocked.', 'success');
    expect(fm.loadPath).toHaveBeenCalledWith(`${PATH}/docs`);
    expect(document.getElementById('encx-unlock')).toBe(null);
  });

  it('says an open folder is open, with Lock and My password; hides itself elsewhere', async () => {
    api.get.mockResolvedValue({ folders: [folder({ unlocked: true })] });
    api.post.mockResolvedValue({ unlocked: false });
    const fm = pane();
    const bar = await encBar(fm, PATH);
    expect(bar?.dataset.encState).toBe('open');
    expect(buttonNamed(bar, 'My password')).not.toBe(undefined);
    buttonNamed(bar, 'Lock').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/storage/shares/Secret/lock', {});
    expect(fm.loadPath).toHaveBeenCalledWith(PATH);
    expect(await encBar(fm, '/mnt/pool/Films')).toBe(null);
    expect(/** @type {HTMLElement} */ (fm.box.querySelector('.fm-enc-bar')).hidden).toBe(true);
  });

  it('draws nothing for a folder left before its answer came, or when anything fails', async () => {
    let answer;
    api.get.mockImplementation(() => new Promise((r) => (answer = r)));
    const fm = pane();
    const late = encBar(fm, PATH);
    fm._encPath = '/mnt/pool/Films'; // another folder was opened meanwhile
    answer({ folders: [folder()] });
    expect(await late).toBe(null);
    expect(fm.box.querySelector('.fm-enc-bar')).toBe(null);
    expect(await encBar({}, PATH)).toBe(null); // no list header: no strip, no error
  });

  it('offers only what the person may do', () => {
    const bar = document.createElement('div');
    fillEncBar(bar, folder({ member: false, manage: true }), () => {});
    expect(buttonNamed(bar, 'Unlock')).not.toBe(undefined);
    expect(buttonNamed(bar, 'My password')).toBe(undefined); // an administrator not on the list
    fillEncBar(bar, folder({ member: false, manage: false }), () => {});
    expect(bar.querySelectorAll('button')).toHaveLength(0);
    fillEncBar(bar, folder({ engine: 'zfs', unlocked: true }), () => {}); // own passwords on ZFS too (zfsown-1)
    expect([...bar.querySelectorAll('button')].map((b) => b.textContent)).toEqual(['Lock', 'My password']);
  });

  it('says why a lock or an unlock was refused', async () => {
    api.post.mockRejectedValueOnce(new Error('Something still has a file open in it.'));
    expect(await lockFolder(folder({ unlocked: true }))).toBe(false);
    expect(showToast).toHaveBeenCalledWith('Something still has a file open in it.', 'error');
    api.post.mockRejectedValueOnce(new Error('That password or recovery key is wrong.'));
    const done = vi.fn();
    const dlg = openUnlock(folder({ own_password: true }), done);
    expect(dlg.host.textContent).toMatch(/your own password/);
    buttonNamed(dlg.host, 'Unlock').click(); // nothing typed: nothing sent
    expect(api.post).toHaveBeenCalledTimes(1);
    fill(dlg.host, { secret: 'wrong' });
    buttonNamed(dlg.host, 'Unlock').click();
    await flush();
    expect(dlg.host.querySelector('[role="alert"]')?.textContent).toBe('That password or recovery key is wrong.');
    expect(done).not.toHaveBeenCalled();
    expect(dlg.isOpen()).toBe(true);
  });
});

describe('a person’s own password for the folder', () => {
  it('is added with the folder’s password or recovery key once', async () => {
    api.put.mockResolvedValue({ own_password: true });
    const done = vi.fn();
    const dlg = openOwnPassword(folder(), done);
    expect(dlg.host.textContent).toMatch(/Folder password or recovery key/);
    expect(buttonNamed(dlg.host, 'Remove my password')).toBe(undefined);
    fill(dlg.host, { secret: 'the folder password', next: 'my own words here', again: 'my own words there' });
    buttonNamed(dlg.host, 'Save').click();
    await flush();
    expect(dlg.host.querySelector('[role="alert"]')?.textContent).toBe('The two passwords are not the same.');
    expect(api.put).not.toHaveBeenCalled();
    fill(dlg.host, { again: 'my own words here' });
    buttonNamed(dlg.host, 'Save').click();
    await flush();
    expect(api.put).toHaveBeenCalledWith('/api/storage/shares/Secret/own-password', {
      secret: 'the folder password',
      new_password: 'my own words here',
    });
    expect(showToast).toHaveBeenCalledWith('Your own password for Secret is saved.', 'success');
    expect(done).toHaveBeenCalled();
  });

  it('is changed with itself, or removed', async () => {
    api.delete.mockResolvedValueOnce({ own_password: false });
    const done = vi.fn();
    const dlg = openOwnPassword(folder({ own_password: true }), done);
    expect(dlg.host.textContent).toMatch(/Your password now/);
    buttonNamed(dlg.host, 'Remove my password').click();
    await flush();
    expect(api.delete).toHaveBeenCalledWith('/api/storage/shares/Secret/own-password');
    expect(done).toHaveBeenCalled();
    expect(dlg.isOpen()).toBe(false);
    api.delete.mockRejectedValueOnce(new Error('You have no password of your own for this folder.'));
    const again = openOwnPassword(folder({ own_password: true }));
    buttonNamed(again.host, 'Remove my password').click();
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('You have no password of your own for this folder.', 'error');
  });
});

describe('who may open the folder (Settings)', () => {
  const users = [
    { username: 'sam', display_name: 'Sam' },
    { username: 'Den', display_name: 'Den' },
    { username: 'kid' },
  ];
  const listed = {
    folders: [folder({ manage: true, people: ['sam', 'Den'], people_with_passwords: ['Den'], unlocked: true })],
  };

  function answers() {
    api.get.mockImplementation((url) => Promise.resolve(url === '/api/users' ? users : listed));
  }

  it('ticks the people on the list, offers to remove their own passwords, and asks the folder’s secret', async () => {
    answers();
    api.put.mockResolvedValue({ people: ['sam', 'kid'] });
    const done = vi.fn();
    const heard = vi.fn();
    KibotoEventBus.on('encx:people', heard); // Files' "Who can open" reads it again (t3fix-1)
    const dlg = await openPeopleEditor('Secret', done);
    const ticks = [...dlg.querySelectorAll('input[name="person"]')].map((i) => [i.value, i.checked]);
    expect(ticks).toEqual([
      ['sam', true],
      ['Den', true],
      ['kid', false],
    ]);
    expect([...dlg.querySelectorAll('input[name="forget"]')].map((i) => i.value)).toEqual(['Den']);
    expect(dlg.textContent).toMatch(/Being an administrator is not enough/);
    dlg.querySelector('input[value="Den"][name="person"]').checked = false;
    dlg.querySelector('input[value="kid"]').checked = true;
    dlg.querySelector('input[name="forget"]').checked = true;
    dlg.querySelector('#encx-people-secret').value = 'the folder password';
    dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(api.put).toHaveBeenCalledWith('/api/storage/shares/Secret/encryption-people', {
      people: ['sam', 'kid'],
      secret: 'the folder password',
      forget_passwords: ['Den'],
    });
    expect(showToast).toHaveBeenCalledWith('Saved: who may open Secret.', 'success');
    expect(heard).toHaveBeenCalledTimes(1);
    KibotoEventBus.off('encx:people', heard);
    expect(done).toHaveBeenCalled();
    expect(document.getElementById('encx-people')).toBe(null);
  });

  it('wants at least one person, and shows a refusal in the dialog', async () => {
    answers();
    const dlg = await openPeopleEditor('Secret');
    for (const box of dlg.querySelectorAll('input[name="person"]')) box.checked = false;
    dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(dlg.querySelector('.fw-error').textContent).toBe('Tick at least one person.');
    expect(api.put).not.toHaveBeenCalled();
    dlg.querySelector('input[value="sam"]').checked = true;
    api.put.mockRejectedValueOnce(new Error('That is not this folder’s password or recovery key.'));
    dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(dlg.querySelector('.fw-error').textContent).toMatch(/not this folder’s password/);
    expect(dlg.querySelector('.fw-error').hidden).toBe(false);
    dlg.querySelector('[data-encx-close]').click();
    expect(document.getElementById('encx-people')).toBe(null);
  });

  it('opens from the folder’s card, and says why it can’t', async () => {
    const card = document.createElement('div');
    card.innerHTML = String(encryptedShareRow({ name: 'Secret', encryption: { unlocked: true } }));
    document.body.append(card);
    const btn = card.querySelector('[data-enc="people"]');
    expect(btn?.textContent.trim()).toBe('Who may open it');
    answers();
    await onEncryptedButton(btn, () => {});
    expect(document.getElementById('encx-people')).not.toBe(null);
    api.get.mockRejectedValueOnce(new Error('offline'));
    expect(await openPeopleEditor('Secret')).toBe(null);
    expect(showToast).toHaveBeenLastCalledWith('offline', 'error');
    answers();
    expect(await openPeopleEditor('Other')).toBe(null);
  });
});
