// fconv-1: encrypting a shared folder that has files, by copying (share-encrypt.js), and Open at start
// on an encrypted folder's card (encrypted-share.js).
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import {
  addEncryptButtons,
  buttonText,
  openEncryptDialog,
  openStartDialog,
  stepHtml,
} from '../components/share-encrypt.js';
import { encryptedShareRow, onEncryptedButton } from '../components/encrypted-share.js';

const PASSWORD = 'correct horse battery';

function grid(names) {
  const g = document.createElement('div');
  for (const n of names) {
    const c = document.createElement('div');
    c.setAttribute('data-share', n);
    c.innerHTML = '<div class="share-card-actions"></div>';
    g.append(c);
  }
  document.body.append(g);
  return g;
}

const click = (root, what) => /** @type {HTMLButtonElement} */ (root.querySelector(`[data-encconv="${what}"]`)).click();

describe('the Encrypt button on share cards', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('is on the cards the server gives a conversion for, and says where it stands', () => {
    const g = grid(['Family', 'Films', 'Vault']);
    const shares = [
      { name: 'Family', conversion: { state: '' } },
      { name: 'Films' }, // not an administrator's row: no button
      { name: 'Vault', conversion: { state: '' }, encryption: { engine: 'zfs' } }, // encrypted already
    ];
    expect(addEncryptButtons(g, shares, () => {}, null)).toBe(1);
    expect(g.querySelector('[data-share="Family"] [data-encconv-open]')?.textContent).toBe('Encrypt…');
    expect(g.querySelector('[data-share="Films"] [data-encconv-open]')).toBeNull();
    expect(g.querySelector('[data-share="Vault"] [data-encconv-open]')).toBeNull();
    shares[0].conversion = { state: 'copying', percent: 42 };
    addEncryptButtons(g, shares, () => {}, null);
    expect(g.querySelectorAll('[data-encconv-open]').length).toBe(1);
    expect(g.querySelector('[data-encconv-open]')?.textContent).toBe('Copying: 42%');
    expect(addEncryptButtons(null, shares, () => {}, null)).toBe(0);
  });

  it('goes before the card’s More menu', () => {
    const g = grid(['Family']);
    g.querySelector('.share-card-actions').innerHTML =
      '<button class="btn-share-reveal"></button><div class="share-more"></div>';
    addEncryptButtons(g, [{ name: 'Family', conversion: { state: '' } }], () => {}, null);
    const order = [...g.querySelector('.share-card-actions').children].map((el) => el.className || 'enc');
    expect(order).toEqual(['btn-share-reveal', 'btn-pill-toggle is-small', 'share-more']);
  });

  it('names every step', () => {
    const states = ['measuring', 'copying', 'switching', 'copied', 'done', 'stopped', 'failed', 'measured', 'no_room'];
    const words = states.map((state) => buttonText({ state }));
    expect(new Set(words).size).toBe(words.length - 2); // stopped = failed, measured = no_room
    expect(buttonText({ state: 'copying' })).toBe('Copying…');
    expect(buttonText(null)).toBe('Encrypt…');
  });
});

describe('the steps of its window', () => {
  it('says first that the old folder, snapshots and backups keep the files unencrypted', () => {
    const first = String(stepHtml('Family', { state: '' }));
    expect(first).toMatch(/old folder is kept/);
    expect(first).toMatch(/still hold the files unencrypted/);
    expect(first).toContain('data-encconv="check"');
  });

  it('asks the password once the folder fits, and says when it does not', () => {
    const st = { state: 'measured', counted: { files: 3, dirs: 1, bytes: 2048, problems: ['x: Permission denied'] } };
    const measured = String(stepHtml('Family', { ...st, need: 4096, free: 1 << 30 }));
    expect(measured).toContain('id="encconv-pw"');
    expect(measured).toContain('3 files in 1 folder,');
    expect(measured).toContain('x: Permission denied');
    expect(String(stepHtml('Family', { state: 'no_room', need: 1 << 30, free: 10 }))).toMatch(/only .* free/);
  });

  it('warns at the password step that the old folder and old copies stay unencrypted, with one way out', () => {
    const st = { state: 'measured', counted: { files: 3, dirs: 1, bytes: 2048 }, need: 4096, free: 1 << 30 };
    document.body.innerHTML = String(stepHtml('Family', st));
    const warn = document.querySelector('.encconv-warn');
    expect(warn?.textContent).toMatch(/old folder is kept, shared no more, until you delete it/);
    expect(warn?.textContent).toMatch(/still hold the files unencrypted/);
    // Close puts the check away; there is no separate Put away button any more
    const buttons = [...document.querySelectorAll('[data-encconv]')].map((b) => [
      b.getAttribute('data-encconv'),
      b.textContent.trim(),
    ]);
    expect(buttons).toEqual([
      ['dismiss', 'Close'],
      ['start', 'Encrypt a copy'],
    ]);
    for (const other of [{ state: 'no_room', need: 2, free: 1 }, { state: 'failed' }]) {
      document.body.innerHTML = String(stepHtml('Family', other));
      expect(document.querySelector('[data-encconv="close"]')).toBeNull();
      expect(document.querySelector('[data-encconv="dismiss"]')?.textContent.trim()).toBe('Close');
    }
  });

  it('offers to go on, asking the copy’s password only while it is locked', () => {
    const locked = String(stepHtml('Family', { state: 'stopped', dest: '/p/x', dest_open: false, error: 'No space' }));
    expect(locked).toContain('id="encconv-secret"') && expect(locked).toContain('No space');
    expect(String(stepHtml('Family', { state: 'failed', dest: '/p/x', dest_open: true }))).not.toContain(
      'encconv-secret'
    );
    expect(String(stepHtml('Family', { state: 'failed' }))).toContain('data-encconv="check"');
  });

  it('lets a copy with problems be copied again, and a whole one be switched to', () => {
    const bad = String(stepHtml('Family', { state: 'copied', copied: { problems_n: 2, problems: ['a: denied'] } }));
    expect(bad).toContain('data-encconv="continue"') && expect(bad).not.toContain('data-encconv="switch"');
    const good = String(stepHtml('Family', { state: 'copied', copied: { problems_n: 0 } }));
    expect(good).toContain('data-encconv="switch"') && expect(good).toContain('data-encconv="keep"');
    expect(String(stepHtml('Family', { state: 'switching' }))).toMatch(/not shared for a moment/);
    expect(String(stepHtml('Family', { state: 'copying', percent: 10, copied_files: 4 }))).toContain('10%');
  });

  it('says where the old folder is when it is done', () => {
    const done = String(stepHtml('Family', { state: 'done', old: '/srv/pool/Family' }));
    expect(done).toContain('/srv/pool/Family') && expect(done).toMatch(/unencrypted/);
  });
});

describe('the window', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('checks, takes the password, shows the recovery key once and follows the copy', async () => {
    let state = { state: '' };
    api.get.mockImplementation(async () => state);
    api.post.mockImplementation(async (url) => {
      if (url.endsWith('/check'))
        state = { state: 'measured', counted: { files: 1, dirs: 0, bytes: 1 }, need: 2, free: 3 };
      if (url.endsWith('/start')) {
        state = { state: 'copied', copied: { problems_n: 0 } };
        return { recovery_key: 'ABCD-EFGH', unlocked: true };
      }
      return {};
    });
    const showKey = vi.fn(async () => true);
    const reload = vi.fn();
    const dlg = await openEncryptDialog('Family', reload, showKey);
    click(dlg, 'check');
    await vi.waitFor(() => expect(dlg.querySelector('#encconv-pw')).not.toBeNull());
    /** @type {HTMLInputElement} */ (dlg.querySelector('#encconv-pw')).value = PASSWORD;
    /** @type {HTMLInputElement} */ (dlg.querySelector('#encconv-again')).value = 'something else!';
    click(dlg, 'start');
    await vi.waitFor(() => expect(dlg.querySelector('.fw-error')?.hidden).toBe(false));
    expect(dlg.querySelector('.fw-error')?.textContent).toMatch(/not the same/);
    /** @type {HTMLInputElement} */ (dlg.querySelector('#encconv-again')).value = 'short';
    /** @type {HTMLInputElement} */ (dlg.querySelector('#encconv-pw')).value = 'short';
    click(dlg, 'start');
    await vi.waitFor(() => expect(dlg.querySelector('.fw-error')?.textContent).toMatch(/12 characters/));
    /** @type {HTMLInputElement} */ (dlg.querySelector('#encconv-pw')).value = PASSWORD;
    /** @type {HTMLInputElement} */ (dlg.querySelector('#encconv-again')).value = PASSWORD;
    click(dlg, 'start');
    await vi.waitFor(() => expect(dlg.querySelector('[data-encconv="switch"]')).not.toBeNull());
    expect(api.post).toHaveBeenCalledWith('/api/storage/shares/Family/encrypt-copy/start', { password: PASSWORD });
    expect(showKey).toHaveBeenCalledWith('Family', 'ABCD-EFGH', true);
    click(dlg, 'close');
    expect(document.getElementById('encconv-dialog')).toBeNull();
    expect(reload).toHaveBeenCalled();
  });

  it('follows a running step until it ends', async () => {
    vi.useFakeTimers();
    try {
      const answers = [
        { state: 'copying', percent: 5 },
        { state: 'copied', copied: { problems_n: 0 } },
      ];
      api.get.mockImplementation(async () => answers.shift() || { state: 'copied', copied: { problems_n: 0 } });
      const dlg = await openEncryptDialog('Family');
      expect(dlg.textContent).toContain('5%');
      await vi.advanceTimersByTimeAsync(2100);
      expect(dlg.querySelector('[data-encconv="switch"]')).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('shows a refusal, keeps a copy apart and puts a finished one away', async () => {
    let state = { state: 'copied', copied: { problems_n: 0 } };
    api.get.mockImplementation(async () => state);
    api.post.mockImplementation(async (url) => {
      if (url.endsWith('/switch')) throw new Error('Apps use this folder');
      if (url.endsWith('/keep')) {
        state = { state: '' };
        return { kept_as: 'Family-encrypted' };
      }
      return {};
    });
    api.delete.mockResolvedValue({ dismissed: true });
    const dlg = await openEncryptDialog('Family');
    click(dlg, 'switch');
    await vi.waitFor(() => expect(dlg.querySelector('.fw-error')?.textContent).toBe('Apps use this folder'));
    click(dlg, 'keep');
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Family-encrypted'), 'success')
    );
    state = { state: 'done', old: '/p/Family' };
    const done = await openEncryptDialog('Family');
    click(done, 'dismiss');
    await vi.waitFor(() => expect(document.getElementById('encconv-dialog')).toBeNull());
    expect(api.delete).toHaveBeenCalledWith('/api/storage/shares/Family/encrypt-copy');
  });

  it('goes on with the copy’s password when the copy is locked', async () => {
    api.get.mockResolvedValue({ state: 'stopped', dest: '/p/x', dest_open: false });
    api.post.mockResolvedValue({});
    const dlg = await openEncryptDialog('Family');
    /** @type {HTMLInputElement} */ (dlg.querySelector('#encconv-secret')).value = 'the copy pw';
    click(dlg, 'continue');
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/storage/shares/Family/encrypt-copy/continue', {
        secret: 'the copy pw',
      })
    );
    api.get.mockRejectedValue(new Error('offline'));
    api.post.mockResolvedValue({});
    click(dlg, 'continue');
    await vi.waitFor(() => expect(dlg.textContent).toContain('offline')); // what went wrong, on the same step
  });
});

describe('Open at start', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('is on an encrypted folder’s card for administrators where it is offered', () => {
    const row = (enc) => String(encryptedShareRow({ name: 'Vault', encryption: { unlocked: true, ...enc } }));
    expect(row({})).not.toContain('data-enc="start"');
    expect(row({ manage: true })).not.toContain('data-enc="start"');
    const on = row({ manage: true, seal_offered: true, open_at_start: true });
    expect(on).toContain('data-enc="start"') && expect(on).toContain('aria-pressed="true"');
  });

  it('turns on with the password and off without one', async () => {
    api.post.mockResolvedValue({ open_at_start: true });
    const done = vi.fn();
    const dlg = openStartDialog('Vault', false, done);
    expect(dlg.textContent).toMatch(/security chip \(TPM\)/);
    /** @type {HTMLInputElement} */ (dlg.querySelector('#encconv-start-secret')).value = PASSWORD;
    click(dlg, 'seal');
    await vi.waitFor(() => expect(done).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/storage/shares/Vault/open-at-start', { on: true, secret: PASSWORD });
    const off = openStartDialog('Vault', true);
    expect(off.querySelector('#encconv-start-secret')).toBeNull();
    click(off, 'seal');
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/storage/shares/Vault/open-at-start', { on: false, secret: '' })
    );
    api.post.mockRejectedValueOnce(new Error('This server has no TPM 2.0'));
    const again = openStartDialog('Vault', false);
    click(again, 'seal');
    await vi.waitFor(() => expect(again.querySelector('.fw-error')?.textContent).toMatch(/TPM/));
    click(again, 'close');
    expect(document.getElementById('encconv-start')).toBeNull();
  });

  it('opens from the card’s button', async () => {
    document.body.innerHTML = String(
      encryptedShareRow({ name: 'Vault', encryption: { unlocked: true, manage: true, seal_offered: true } })
    );
    onEncryptedButton(/** @type {HTMLElement} */ (document.querySelector('[data-enc="start"]')), () => {});
    await vi.waitFor(() => expect(document.getElementById('encconv-start')).not.toBeNull());
  });
});
