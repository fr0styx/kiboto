// fed-5: the friend backup code and restoring from a friend's box under the Away page's columns
// (friends-restore.js): making the code once with a password, printing it, "I wrote it down", a restore
// invite for a friend whose box was lost, and on a new box pairing, typing the code and bringing back.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));
vi.mock('../components/restore-box.js', () => ({ openRestoreBox: vi.fn() }));

import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { openRestoreBox } from '../components/restore-box.js';
import {
  codeHtml,
  foldersHtml,
  hostHtml,
  inviteHtml,
  madeHtml,
  pickValues,
  printSheet,
  renderRestore,
  restoreHtml,
  sheetHtml,
} from '../components/friends-restore.js';

const JO = 'cccccccccccccccc';
const SAM = 'dddddddddddddddd';
const CODE = '0123-4567-89AB-CDEF-GHJK-MNPQ-RSTV-WXYZ-0A1B';
const MADE = {
  code: CODE,
  made_at: 1_800_000_000,
  box: "Den's Kiboto",
  fingerprint: 'kb-AAAA-BBBB-CCCC-DDDD-EEEE',
  friends: [{ name: "Jo's Kiboto", fingerprint: 'kb-JJJJ-KKKK-LLLL-MMMM-NNNN' }],
};
const GOT = {
  peer: JO,
  name: "Jo's Kiboto",
  repo: 'friend-cccccccc',
  versions: [
    {
      id: 'abcdef12',
      full_id: 'abcdef12' + '0'.repeat(56),
      time: '2026-12-20T02:00:00Z',
      paths: ['/mnt/user/Family', '/mnt/user/Photos'],
    },
    { id: 'bcdef123', full_id: 'bcdef123' + '0'.repeat(56), time: '2026-12-19T02:00:00Z', paths: ['/mnt/user/Old'] },
  ],
  settings: [],
  shares: [{ name: 'Restores', path: '/mnt/user/Restores' }],
};
const ST = {
  on: true,
  code: {
    made: true,
    made_at: 1_800_000_000,
    written: false,
    can_make: true,
    friends: [
      { peer: JO, name: "Jo's Kiboto", ready: true },
      { peer: SAM, name: "Sam's Kiboto", ready: false },
    ],
  },
  given: { [SAM]: { name: "Sam's Kiboto", code: true, code_at: 1 }, [JO]: { name: "Jo's Kiboto", code: false } },
  waiting: [{ peer: JO, name: "Jo's Kiboto", fingerprint: 'kb-J', both: false }],
  found: [{ peer: JO, name: "Jo's Kiboto", repo: 'friend-cccccccc' }],
};

function mount() {
  const m = document.createElement('div');
  m.innerHTML = '<div id="friends-restore" hidden></div>';
  document.body.append(m);
  return m;
}

const settle = () => new Promise((r) => setTimeout(r, 0));
const click = (m, sel) => /** @type {HTMLElement} */ (m.querySelector(sel)).click();
const div = (body) => Object.assign(document.createElement('div'), { innerHTML: body });

describe('The friend backup code and restoring from a friend', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vi.mocked(api.get).mockImplementation(async (url) => (url === '/api/federation/restore' ? ST : GOT));
    vi.mocked(api.post).mockImplementation(async (url) => {
      if (url === '/api/federation/code') return MADE;
      if (url.includes('/restore/invites/'))
        return { invite: 'kbinv1:secret', id: 'i1', expires: 1_800_000_000, for: "Sam's Kiboto" };
      return {};
    });
    vi.mocked(showDangerConfirm).mockImplementation((_t, _m, ok) => ok());
  });

  it('offers the code only when there is a backup on a friend’s box, and says whether it is written down', () => {
    expect(codeHtml(null)).toBe('');
    expect(codeHtml({ made: false, can_make: false })).toBe('');
    const first = div(codeHtml({ made: false, can_make: true }));
    expect(first.querySelector('[data-fedcode-make]')).not.toBeNull();
    const made = div(codeHtml(ST.code));
    expect(made.querySelector('.fedbk-warn')?.textContent).toContain('not written down yet');
    expect(made.textContent).toContain("Set up at Jo's Kiboto.");
    expect(made.textContent).toContain("Not set up at Sam's Kiboto yet");
    expect(made.querySelector('[data-fedcode-renew]')).not.toBeNull();
    const written = div(codeHtml({ ...ST.code, written: true, friends: [] }));
    expect(written.querySelector('.fedbk-warn')).toBeNull();
    expect(written.textContent).toContain('and written down');
  });

  it('shows the code once with the sheet’s lines, and prints a sheet that escapes what it shows', () => {
    const shown = div(madeHtml(MADE));
    expect(shown.querySelector('[data-fedcode-text]')?.textContent).toBe(CODE);
    expect(shown.textContent).toContain("Kept on Jo's Kiboto (kb-JJJJ-KKKK-LLLL-MMMM-NNNN)");
    expect(shown.textContent).toContain('not shown again');
    const sheet = sheetHtml({ ...MADE, box: '<b>x</b>' });
    expect(sheet).toContain(CODE);
    expect(sheet).toContain('&lt;b&gt;x&lt;/b&gt;');
    expect(sheet).not.toContain('<b>x</b>');
    const frame = printSheet(MADE);
    expect(frame.srcdoc).toContain(CODE);
    const print = vi.fn();
    Object.defineProperty(frame, 'contentWindow', { value: { print } });
    frame.dispatchEvent(new Event('load'));
    expect(print).toHaveBeenCalled();
  });

  it('offers a restore invite only for a friend whose code is set up here', () => {
    expect(hostHtml({})).toBe('');
    const host = div(hostHtml(ST.given));
    expect(host.querySelector(`[data-fedcode-invite="${SAM}"]`)).not.toBeNull();
    expect(host.querySelector(`[data-fedcode-invite="${JO}"]`)).toBeNull();
    expect(host.textContent).toContain("Jo's Kiboto has no friend backup code here yet.");
    const inv = div(inviteHtml({ invite: 'kbinv1:x', expires: 1_800_000_000, for: "Sam's Kiboto" }));
    expect(inv.querySelector('textarea')?.value).toBe('kbinv1:x');
    expect(inv.textContent).toContain("Send it to Sam's Kiboto's owner privately");
  });

  it('asks for the code on a restore pairing and offers what was found', () => {
    const r = div(restoreHtml(ST));
    expect(r.textContent).toContain('Waiting for');
    expect(r.querySelector(`[data-fedcode-code="${JO}"]`)?.getAttribute('autocomplete')).toBe('off');
    expect(r.querySelector(`[data-fedcode-whole="friend-cccccccc"]`)).not.toBeNull();
    const both = div(restoreHtml({ waiting: [{ ...ST.waiting[0], both: true }], found: [] }));
    expect(both.textContent).not.toContain('Waiting for');
    expect(both.querySelector('#fedcode-paste')).not.toBeNull();
  });

  it('picks a version, its folders and a new folder by default', () => {
    expect(div(foldersHtml({ versions: [] })).textContent).toContain('no versions yet');
    const f = div(foldersHtml(GOT));
    expect(f.querySelectorAll('[data-fedcode-path]').length).toBe(2);
    expect(/** @type {HTMLInputElement} */ (f.querySelector('input[value="new"]')).checked).toBe(true);
    /** @type {HTMLInputElement} */ (f.querySelector('[data-fedcode-path="/mnt/user/Photos"]')).checked = false;
    expect(pickValues(f, GOT)).toEqual({
      snapshot: GOT.versions[0].full_id,
      folders: ['/mnt/user/Family'],
      place: 'new',
      into: '/mnt/user/Restores',
    });
    const old = div(foldersHtml({ ...GOT, shares: [] }, 1));
    expect(old.textContent).toContain('Make a shared folder first');
    expect(pickValues(old, GOT).folders).toEqual(['/mnt/user/Old']);
  });

  it('stays hidden while off or when the server does not answer', async () => {
    const m = mount();
    vi.mocked(api.get).mockResolvedValueOnce({ on: false });
    await renderRestore(m);
    expect(/** @type {HTMLElement} */ (m.querySelector('#friends-restore')).hidden).toBe(true);
    vi.mocked(api.get).mockRejectedValueOnce(new Error('no'));
    expect(await renderRestore(m)).toBeNull();
    expect(await renderRestore(document.createElement('div'))).toBeNull();
  });

  it('draws two cards when there is a code, one on a new box, and says its own errors', async () => {
    const m = mount();
    await renderRestore(m);
    const box = /** @type {HTMLElement} */ (m.querySelector('#friends-restore'));
    expect(box.classList.contains('is-two')).toBe(true);
    expect(box.querySelectorAll(':scope > .fedcode-card')).toHaveLength(2);
    expect(box.querySelector('.fedcode-card [data-fedcode-renew]')).not.toBeNull();
    vi.mocked(api.get).mockResolvedValueOnce({ ...ST, code: { made: false, can_make: false, friends: [] } });
    await renderRestore(m);
    expect(box.classList.contains('is-two')).toBe(false);
    expect(box.querySelectorAll(':scope > .fedcode-card')).toHaveLength(1);
    const err = /** @type {HTMLElement} */ (box.querySelector('[data-fedcode-error]'));
    expect(err.hidden).toBe(true);
    vi.mocked(api.get).mockRejectedValueOnce(new Error('Jo’s Kiboto cannot be reached'));
    click(m, `[data-fedcode-folders="${JO}"]`);
    await settle();
    expect(err.hidden).toBe(false);
    expect(err.textContent).toBe('Jo’s Kiboto cannot be reached');
    expect(err.getAttribute('role')).toBe('alert');
  });

  it('makes the code with the password, shows it once, and says it was written down', async () => {
    const m = mount();
    const ask = vi.fn(async () => 'pw');
    await renderRestore(m, { ask });
    click(m, '[data-fedcode-renew]');
    await settle();
    await settle();
    expect(showDangerConfirm).toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith('/api/federation/code', { current_password: 'pw' });
    expect(m.querySelector('[data-fedcode-text]')?.textContent).toBe(CODE);
    click(m, '[data-fedcode-written]');
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/federation/code/written', {});
    expect(showToast).toHaveBeenCalledWith('Thank you. Keep it safe.', 'success');
    await settle();
    expect(m.querySelector('[data-fedcode-text]')).toBeNull(); // drawn again: the code is gone
    ask.mockResolvedValueOnce(null);
    vi.mocked(api.post).mockClear();
    click(m, '[data-fedcode-renew]');
    await settle();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('makes a restore invite with the password and copies it', async () => {
    const m = mount();
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    await renderRestore(m, { ask: async () => 'pw' });
    click(m, `[data-fedcode-invite="${SAM}"]`);
    await settle();
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/restore/invites/${SAM}`, { current_password: 'pw' });
    click(m, '[data-fedcode-copy]');
    await settle();
    expect(writeText).toHaveBeenCalledWith('kbinv1:secret');
  });

  it('pairs with a restore invite and opens the backup with the code, drawing the card again', async () => {
    const m = mount();
    const redraw = vi.fn(async () => {});
    await renderRestore(m, { redraw });
    /** @type {HTMLTextAreaElement} */ (m.querySelector('#fedcode-paste')).value = ' kbinv1:abc ';
    click(m, '[data-fedcode-join]');
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/federation/restore/join', { invite: 'kbinv1:abc' });
    expect(redraw).toHaveBeenCalledTimes(1);
    /** @type {HTMLInputElement} */ (m.querySelector(`[data-fedcode-code="${JO}"]`)).value = ` ${CODE} `;
    click(m, `[data-fedcode-claim="${JO}"]`);
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/restore/${JO}/claim`, { code: CODE });
    expect(redraw).toHaveBeenCalledTimes(2);
    const fail = vi.fn();
    vi.mocked(api.post).mockRejectedValueOnce(new Error('That code does not open a backup'));
    await renderRestore(m, { fail, redraw });
    /** @type {HTMLInputElement} */ (m.querySelector(`[data-fedcode-code="${JO}"]`)).value = 'x';
    click(m, `[data-fedcode-claim="${JO}"]`);
    await settle();
    expect(fail).toHaveBeenCalled();
  });

  it('brings back the whole box with the whole-box restore, or folders into a new folder or back', async () => {
    const m = mount();
    await renderRestore(m);
    click(m, '[data-fedcode-whole]');
    await settle();
    await settle();
    expect(openRestoreBox).toHaveBeenCalledWith('friend-cccccccc');
    click(m, `[data-fedcode-folders="${JO}"]`);
    await settle();
    expect(api.get).toHaveBeenCalledWith(`/api/federation/restore/${JO}`);
    const snap = /** @type {HTMLSelectElement} */ (m.querySelector('[data-fedcode-field="snap"]'));
    snap.value = '1';
    snap.dispatchEvent(new Event('change'));
    expect(m.querySelectorAll('[data-fedcode-path]').length).toBe(1);
    click(m, '[data-fedcode-go]');
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/restore/${JO}/files`, {
      snapshot: GOT.versions[1].full_id,
      folders: ['/mnt/user/Old'],
      place: 'new',
      into: '/mnt/user/Restores',
    });
    expect(showDangerConfirm).not.toHaveBeenCalled();
    await settle();
    click(m, `[data-fedcode-folders="${JO}"]`);
    await settle();
    /** @type {HTMLInputElement} */ (m.querySelector('input[value="back"]')).checked = true;
    click(m, '[data-fedcode-go]');
    await settle();
    expect(showDangerConfirm).toHaveBeenCalled();
    expect(vi.mocked(api.post).mock.calls.at(-1)?.[1]).toMatchObject({ place: 'back' });
    const fail = vi.fn();
    await renderRestore(m, { fail });
    vi.mocked(api.get).mockRejectedValueOnce(new Error('away'));
    click(m, `[data-fedcode-folders="${JO}"]`);
    await settle();
    expect(fail).toHaveBeenCalled();
  });
});
