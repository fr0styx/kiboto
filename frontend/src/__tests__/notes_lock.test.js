/**
 * Locked notebooks in Notes (later-notes): the passphrase field of a notebook locked here, the lock and
 * remove forms, the locked notes' own addresses, and the 15 minutes after which it locks again.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const downloadBlob = vi.fn(() => Promise.resolve());
const showToast = vi.fn();
const showDangerConfirm = vi.fn((_title, _msg, onConfirm) => onConfirm?.());

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete, downloadBlob },
}));
vi.mock('../signed-url.js', () => ({ SHORT_URL_SECS: 600, signedUrl: (u) => `${u}?kv=sig` }));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap: vi.fn(),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../route-access.js', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    currentUser: () => ({ user_id: 'u-alice', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] }),
  };
});

const fail = (status, message = 'no') => Object.assign(new Error(message), { status });
const nowSecs = () => Date.now() / 1000;

function overview() {
  return {
    notebooks: [
      { id: 'nb-p1', scope: 'personal', name: 'General', note_count: 1, can_edit: true, mirror_enabled: false },
      { id: 'nb-lk', scope: 'personal', name: 'Diary', note_count: 2, can_edit: true, locked: true },
      { id: 'nb-h1', scope: 'household', name: 'Household', note_count: 0, can_edit: true, mirror_enabled: false },
    ],
    notes: [
      {
        id: 'n-1',
        notebook_id: 'nb-p1',
        notebook_name: 'General',
        scope: 'personal',
        title: 'Shopping',
        body: 'milk',
        excerpt: 'milk',
        tags: [],
        pinned: false,
        etag: '"e1"',
        checklist_done: 0,
        checklist_total: 0,
        can_edit: true,
        updated_at: 1765000000,
      },
    ],
    tags: [],
    counts: { all: 1, pinned: 0, deleted: 0 },
    me: { kind: 'adult', admin: false, can_edit_household: true },
  };
}

const lockedNote = {
  id: 'ln-1',
  notebook_id: 'nb-lk',
  notebook_name: 'Diary',
  scope: 'personal',
  title: 'Secret plans',
  body: '- [ ] Surprise party',
  excerpt: 'Surprise party',
  tags: [],
  pinned: false,
  etag: '"l1"',
  checklist_done: 0,
  checklist_total: 1,
  can_edit: true,
  locked: true,
  backlink_count: 0,
  updated_at: 1765000100,
};

const click = (el) => el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
const submit = (el) => el.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

describe('locked notebooks in Notes', () => {
  let app;
  let lk;
  let openHere;

  beforeEach(async () => {
    document.body.innerHTML = '';
    for (const fn of [apiGet, apiPost, apiPut, apiDelete, downloadBlob, showToast, showDangerConfirm]) fn.mockClear();
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    /** @type {any} */ (window).DockManager = { windows: {}, register: vi.fn(), unregister: vi.fn() };
    openHere = false;
    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/locked/nb-lk/notes') {
        return openHere
          ? Promise.resolve({ notes: [lockedNote], open_until: nowSecs() + 900 })
          : Promise.reject(fail(423, 'locked'));
      }
      return Promise.resolve(overview());
    });
    app = await import('../components/notes-app/notes-app.js');
    lk = await import('../components/notes-app/notes-lock.js');
  });

  afterEach(() => {
    app.closeNotesApp();
    delete (/** @type {any} */ (window).DockManager);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  async function openDiary() {
    await app.openNotesApp();
    const win = document.getElementById(app.WIN_ID);
    click(win.querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-lk"]'));
    return win;
  }

  it('asks for the passphrase of a notebook locked here, says a wrong one, and opens with the right one', async () => {
    const win = await openDiary();
    await vi.waitFor(() => expect(win.querySelector('[data-ntl-open-form="nb-lk"]')).toBeTruthy());
    expect(win.textContent).toContain('“Diary” is locked');
    expect(win.textContent).not.toContain('Secret plans');
    // nothing to export, import or mirror while it is locked; new notes can't go in
    for (const act of ['export-nb-zip', 'import-nb', 'open-mirror', 'ntl-start-lock', 'ntl-lock-now']) {
      expect(win.querySelector(`[data-nt-act="${act}"]`), act).toBeNull();
    }
    expect(win.querySelector('.nt-lock-state')?.textContent).toContain('Locked');
    expect((await axe.run(win)).violations).toEqual([]);

    const pass = () => /** @type {HTMLInputElement} */ (win.querySelector('#ntl-open-pass'));
    apiPost.mockImplementation((url, body) =>
      body.passphrase === 'right horse battery'
        ? ((openHere = true), Promise.resolve({ open: true, open_until: nowSecs() + 900 }))
        : Promise.reject(fail(403, 'wrong'))
    );
    pass().value = 'not it at all';
    submit(win.querySelector('[data-ntl-open-form]'));
    await vi.waitFor(() => expect(win.querySelector('#ntl-open-err')?.textContent).toBe('That passphrase is wrong.'));
    expect(pass().value).toBe('');
    expect(pass().getAttribute('aria-invalid')).toBe('true');
    expect(win.innerHTML).not.toContain('not it at all');

    apiPost.mockRejectedValueOnce(fail(429, 'slow down'));
    pass().value = 'again wrong';
    submit(win.querySelector('[data-ntl-open-form]'));
    await vi.waitFor(() => expect(win.querySelector('#ntl-open-err')?.textContent).toContain('Too many wrong'));

    pass().value = 'right horse battery';
    submit(win.querySelector('[data-ntl-open-form]'));
    await vi.waitFor(() => expect(win.textContent).toContain('Secret plans'));
    expect(apiPost).toHaveBeenCalledWith('/api/notes/locked/nb-lk/open', { passphrase: 'right horse battery' });
    expect(win.querySelector('.nt-lock-state.is-open')?.textContent).toContain('locks again at');
    expect(win.querySelector('[data-nt-act="ntl-lock-now"]')).toBeTruthy();
    expect(win.querySelector('[data-nt-act="ntl-start-remove"]')).toBeTruthy();
    expect(win.querySelector('[data-nt-act="import-nb"]')).toBeNull();
    expect(win.querySelector('[data-nt-act="open-mirror"]')).toBeNull();
    expect(win.querySelector('[data-nt-nb="nb-lk"] .nt-nav-ic')).toBeTruthy();
    expect(lk.isOpenHere('nb-lk')).toBe(true);
  });

  it('reads and writes an open locked note at its notebook’s own address, with no links, history or copies', async () => {
    openHere = true;
    const win = await openDiary();
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ (win.querySelector('#nt-title-input'))?.value).toBe('Secret plans')
    );
    for (const act of ['toggle-links', 'toggle-history', 'duplicate-note']) {
      expect(win.querySelector(`[data-nt-act="${act}"]`), act).toBeNull();
    }
    expect(win.querySelector('#nt-more-menu')).toBeNull();
    expect(/** @type {HTMLSelectElement} */ (win.querySelector('#nt-nb-select')).disabled).toBe(true);

    apiPut.mockResolvedValue({ note: { ...lockedNote, title: 'Plans' } });
    const title = /** @type {HTMLInputElement} */ (win.querySelector('#nt-title-input'));
    title.value = 'Plans';
    title.dispatchEvent(new Event('input', { bubbles: true }));
    title.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith(
        '/api/notes/locked/nb-lk/notes/ln-1',
        expect.objectContaining({ title: 'Plans' })
      )
    );

    await apiPut.mock.results[0].value;
    await new Promise((r) => setTimeout(r, 0));
    apiPost.mockResolvedValue({ note: { ...lockedNote, body: '- [x] Surprise party', checklist_done: 1 } });
    const box = /** @type {HTMLInputElement} */ (win.querySelector('[data-nt-check-line="0"]'));
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/notes/locked/nb-lk/notes/ln-1/checklist', {
        line_index: 0,
        checked: true,
      })
    );

    click(win.querySelector('[data-nt-act="export-md"]'));
    expect(downloadBlob).toHaveBeenCalledWith('/api/notes/locked/nb-lk/notes/ln-1/export.md', 'note.md');
    click(win.querySelector('[data-nt-act="export-nb-zip"]'));
    expect(downloadBlob).toHaveBeenCalledWith('/api/notes/locked/nb-lk/export.zip', 'kiboto-notes-locked.zip');

    apiPost.mockResolvedValue({ note: { ...lockedNote, id: 'ln-2', title: '' } });
    click(win.querySelector('[data-nt-act="new-note"]'));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/notes/locked/nb-lk/notes',
        expect.objectContaining({ notebook_id: 'nb-lk' })
      )
    );

    // deleting is for good: it asks first, in plain words, and calls the locked address
    await apiPost.mock.results.at(-1)?.value;
    await vi.waitFor(() =>
      expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-nt-act="delete-note"]'))?.disabled).toBe(false)
    );
    await new Promise((r) => setTimeout(r, 0));
    apiDelete.mockResolvedValue({ deleted: true });
    click(win.querySelector('[data-nt-act="delete-note"]'));
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalled());
    expect(showDangerConfirm).toHaveBeenCalledWith(
      'Delete this note for good?',
      expect.stringContaining('do not go to Recently Deleted'),
      expect.any(Function),
      null,
      { okText: 'Delete', allowHtml: false }
    );
    expect(apiDelete.mock.calls[0][0]).toMatch(/^\/api\/notes\/locked\/nb-lk\/notes\//);
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Note deleted', 'success'));
  });

  it('locks again on Lock now and by itself before the 15 minutes are up, saving first', async () => {
    openHere = true;
    let until = nowSecs() + 30;
    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/locked/nb-lk/notes') {
        return openHere
          ? Promise.resolve({ notes: [lockedNote], open_until: until })
          : Promise.reject(fail(423, 'locked'));
      }
      return Promise.resolve(overview());
    });
    apiPost.mockImplementation((url) => {
      if (url === '/api/notes/locked/nb-lk/close') openHere = false;
      return Promise.resolve({ closed: true });
    });
    const win = await openDiary();
    await vi.waitFor(() => expect(win.querySelector('[data-nt-act="ntl-lock-now"]')).toBeTruthy());
    click(win.querySelector('[data-nt-act="ntl-lock-now"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-ntl-open-form="nb-lk"]')).toBeTruthy());
    expect(apiPost).toHaveBeenCalledWith('/api/notes/locked/nb-lk/close', {});
    expect(lk.isOpenHere('nb-lk')).toBe(false);

    // opened again with 6 seconds left: the timer locks it a few seconds early
    openHere = true;
    until = nowSecs() + 6;
    apiPost.mockClear();
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    click(win.querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-p1"]'));
    await vi.waitFor(() => expect(win.textContent).toContain('Shopping'));
    click(win.querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-lk"]'));
    await vi.waitFor(() => expect(win.textContent).toContain('Secret plans'));
    apiPost.mockImplementation((url) => {
      if (url === '/api/notes/locked/nb-lk/close') openHere = false;
      return Promise.resolve({ closed: true });
    });
    await vi.advanceTimersByTimeAsync(1500);
    vi.useRealTimers();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/notes/locked/nb-lk/close', {}));
    await vi.waitFor(() => expect(win.querySelector('[data-ntl-open-form="nb-lk"]')).toBeTruthy());
  });

  it('locks a notebook only after the warning is ticked, with a copy to download first', async () => {
    await app.openNotesApp();
    const win = document.getElementById(app.WIN_ID);
    click(win.querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-p1"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-act="ntl-start-lock"]')).toBeTruthy());
    // a household notebook has no Lock
    click(win.querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-h1"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-act="delete-nb"]')).toBeTruthy());
    expect(win.querySelector('[data-nt-act="ntl-start-lock"]')).toBeNull();
    click(win.querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-p1"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-act="ntl-start-lock"]')).toBeTruthy());

    click(win.querySelector('[data-nt-act="ntl-start-lock"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-ntl-form="nb-p1"]')).toBeTruthy());
    const form = win.querySelector('[data-ntl-form="nb-p1"]');
    expect(win.querySelector('.nt-lock-warn')?.textContent).toContain('A lost passphrase means lost notes');
    const go = /** @type {HTMLButtonElement} */ (form.querySelector('button[type="submit"]'));
    expect(go.disabled).toBe(true);
    expect((await axe.run(win)).violations).toEqual([]);

    click(win.querySelector('[data-nt-act="ntl-export-first"]'));
    expect(downloadBlob).toHaveBeenCalledWith('/api/notes/notebooks/nb-p1/export.zip', 'kiboto-notes.zip');

    const tick = /** @type {HTMLInputElement} */ (win.querySelector('#ntl-understood'));
    tick.checked = true;
    tick.dispatchEvent(new Event('change', { bubbles: true }));
    expect(go.disabled).toBe(false);

    const set = (a, b) => {
      /** @type {HTMLInputElement} */ (win.querySelector('#ntl-pass')).value = a;
      /** @type {HTMLInputElement} */ (win.querySelector('#ntl-pass2')).value = b;
      submit(win.querySelector('[data-ntl-form="nb-p1"]'));
    };
    set('short', 'short');
    await vi.waitFor(() => expect(win.querySelector('.nt-drawer [role="alert"]')?.textContent).toContain('at least 8'));
    set('long enough one', 'long enough two');
    await vi.waitFor(() =>
      expect(win.querySelector('.nt-drawer [role="alert"]')?.textContent).toContain('not the same')
    );
    expect(apiPost).not.toHaveBeenCalled();

    apiPost.mockRejectedValueOnce(fail(409, 'Keep one notebook under Mine unlocked.'));
    set('long enough one', 'long enough one');
    await vi.waitFor(() => expect(win.querySelector('.nt-drawer [role="alert"]')?.textContent).toContain('Keep one'));

    apiPost.mockResolvedValueOnce({ locked: true, notes: 1, open_until: nowSecs() + 900 });
    set('long enough one', 'long enough one');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Notebook locked', 'success'));
    expect(apiPost).toHaveBeenLastCalledWith('/api/notes/locked/nb-p1/lock', { passphrase: 'long enough one' });
    expect(win.querySelector('[data-ntl-form]')).toBeNull();
    expect(win.innerHTML).not.toContain('long enough one');
  });

  it('takes the lock off with the passphrase, and the cancel button leaves everything as it was', async () => {
    openHere = true;
    const win = await openDiary();
    await vi.waitFor(() => expect(win.querySelector('[data-nt-act="ntl-start-remove"]')).toBeTruthy());
    click(win.querySelector('[data-nt-act="ntl-start-remove"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-ntl-form="nb-lk"]')).toBeTruthy());
    click(win.querySelector('.nt-drawer [data-nt-act="ntl-cancel"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-ntl-form]')).toBeNull());

    click(win.querySelector('[data-nt-act="ntl-start-remove"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-ntl-form="nb-lk"]')).toBeTruthy());
    expect(win.querySelector('#ntl-pass2')).toBeNull();
    apiPost.mockRejectedValueOnce(fail(403, 'wrong'));
    /** @type {HTMLInputElement} */ (win.querySelector('#ntl-pass')).value = 'nope nope';
    submit(win.querySelector('[data-ntl-form="nb-lk"]'));
    await vi.waitFor(() => expect(win.querySelector('.nt-drawer [role="alert"]')?.textContent).toContain('wrong'));

    apiPost.mockResolvedValueOnce({ removed: true, notes: 1 });
    apiGet.mockImplementation(() => {
      const ov = overview();
      ov.notebooks[1].locked = false; // the notes are plain notes again
      return Promise.resolve({ ...ov, notes: [...ov.notes, { ...lockedNote, locked: false }] });
    });
    /** @type {HTMLInputElement} */ (win.querySelector('#ntl-pass')).value = 'right horse battery';
    submit(win.querySelector('[data-ntl-form="nb-lk"]'));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Lock removed', 'success'));
    expect(apiPost).toHaveBeenLastCalledWith('/api/notes/locked/nb-lk/remove', { passphrase: 'right horse battery' });
    expect(lk.isOpenHere('nb-lk')).toBe(false);
  });

  it('keeps new notes out of a notebook locked here and gives plain addresses to plain notes', async () => {
    expect(lk.noteUrl({ id: 'n 1' })).toBe('/api/notes/n%201');
    expect(lk.noteUrl({ id: 'x', locked: true, notebook_id: 'nb lk' })).toBe('/api/notes/locked/nb%20lk/notes/x');
    expect(lk.createUrl({ id: 'nb-p1' })).toBe('/api/notes');
    expect(lk.createUrl({ id: 'nb-lk', locked: true })).toBe('/api/notes/locked/nb-lk/notes');
    expect(lk.canWriteInto({ id: 'nb-lk', locked: true, can_edit: true })).toBe(false);
    expect(lk.canWriteInto({ id: 'nb-p1', can_edit: true })).toBe(true);
    expect(lk.barButtons({ id: 'nb-h1', scope: 'household', can_edit: true }, false)).toBe('');
    expect(lk.openLine({ id: 'nb-p1' })).toBe('');

    const win = await openDiary();
    await vi.waitFor(() => expect(win.querySelector('[data-ntl-open-form="nb-lk"]')).toBeTruthy());
    const newBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-nt-act="new-note"]'));
    expect(newBtn?.disabled ?? true).toBe(true);
    // the delete-notebook confirm says the notes go for good
    showDangerConfirm.mockImplementationOnce(() => {});
    click(win.querySelector('[data-nt-act="delete-nb"]'));
    expect(showDangerConfirm.mock.calls.at(-1)?.[1]).toContain('deleted for good');
  });

  it('filters decrypted notes client-side inside an open locked notebook and wipes memory/DOM on auth:session-locked', async () => {
    let unlocked = true;
    const notes = [
      {
        id: 'ln-1',
        notebook_id: 'nb-lk',
        notebook_name: 'Diary',
        scope: 'personal',
        locked: true,
        title: 'Alpha Secret',
        body: 'First sealed body',
        excerpt: 'First sealed body',
        tags: ['finance'],
        pinned: false,
        can_edit: true,
        etag: 'e1',
        updated_at: 200,
      },
      {
        id: 'ln-2',
        notebook_id: 'nb-lk',
        notebook_name: 'Diary',
        scope: 'personal',
        locked: true,
        title: 'Beta Secret',
        body: 'Second sealed body',
        excerpt: 'Second sealed body',
        tags: ['health'],
        pinned: false,
        can_edit: true,
        etag: 'e2',
        updated_at: 199,
      },
    ];
    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/locked/nb-lk/notes') {
        if (!unlocked) return Promise.reject(fail(423));
        return Promise.resolve({ notes, open_until: nowSecs() + 900 });
      }
      return Promise.resolve(overview());
    });

    const win = await openDiary();
    await vi.waitFor(() => expect(win.querySelectorAll('[data-nt-select]').length).toBe(2));

    // Client-side search filters open locked notes without losing results
    const searchIn = /** @type {HTMLInputElement} */ (document.getElementById('nt-search-input'));
    searchIn.value = 'Beta';
    searchIn.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelectorAll('[data-nt-select]').length).toBe(1));
    expect(win.querySelector('[data-nt-select="ln-2"]')).not.toBeNull();

    // auth:session-locked wipes decrypted DOM/memory and cancels relock timers immediately
    unlocked = false;
    KibotoEventBus.emit('auth:session-locked');
    expect(lk.isOpenHere('nb-lk')).toBe(false);
    expect(document.getElementById('nt-body-input')).toBeNull();
    expect(win.querySelector('[data-ntl-open-form="nb-lk"]')).not.toBeNull();
  });

  it('hydrates locked inline images via same-origin fetch and revokes blob URLs on note switch, relock, and session lock', async () => {
    const assetId = 'a1b2c3d4e5f60718293a4b5c';
    const lockedImgUrl = `/api/notes/locked/nb-lk/images/${assetId}`;
    const noteWithImg = {
      ...lockedNote,
      body: `Secret chart\n![Chart](${lockedImgUrl})`,
      asset_count: 1,
    };
    const secondNote = {
      ...lockedNote,
      id: 'ln-2',
      title: 'Other note',
      body: 'No pictures here',
      asset_count: 0,
    };

    const createdUrls = [];
    const revokedUrls = [];
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => {
      const u = `blob:locked-${createdUrls.length + 1}`;
      createdUrls.push(u);
      return u;
    });
    URL.revokeObjectURL = vi.fn((u) => {
      revokedUrls.push(u);
    });
    const origFetch = globalThis.fetch;
    const fetchMock = vi.fn(async () => ({
      ok: true,
      blob: async () => new Blob([new Uint8Array([82, 73, 70, 70])], { type: 'image/webp' }),
    }));
    globalThis.fetch = /** @type {any} */ (fetchMock);

    try {
      let unlocked = true;
      apiGet.mockImplementation((url) => {
        if (url === '/api/notes/locked/nb-lk/notes') {
          if (!unlocked) return Promise.reject(fail(423));
          return Promise.resolve({ notes: [noteWithImg, secondNote], open_until: nowSecs() + 900 });
        }
        if (url === '/api/notes/locked/nb-lk/notes/ln-1/images') {
          return Promise.resolve({
            assets: [{ id: assetId, url: lockedImgUrl, size_bytes: 512, locked: true }],
          });
        }
        return Promise.resolve(overview());
      });
      apiPost.mockResolvedValue({ status: 'ok' });

      const win = await openDiary();
      await vi.waitFor(() =>
        expect(fetchMock).toHaveBeenCalledWith(lockedImgUrl, expect.objectContaining({ credentials: 'same-origin' }))
      );
      await vi.waitFor(() => {
        const img = /** @type {HTMLImageElement | null} */ (
          win.querySelector(`img[data-nt-locked-img="${lockedImgUrl}"]`)
        );
        expect(img?.getAttribute('src')).toBe('blob:locked-1');
      });

      // 1. Switching to another note immediately revokes the locked blob URL
      win.querySelector('[data-nt-select="ln-2"]').click();
      await vi.waitFor(() => expect(revokedUrls).toContain('blob:locked-1'));

      // 2. Switching back re-hydrates, and auth:locked revokes immediately
      win.querySelector('[data-nt-select="ln-1"]').click();
      await vi.waitFor(() => expect(createdUrls.length).toBe(2));
      unlocked = false;
      KibotoEventBus.emit('auth:locked');
      expect(revokedUrls).toContain('blob:locked-2');

      // 3. Re-open, upload a locked image, and verify manual relock revokes immediately
      unlocked = true;
      apiPost.mockResolvedValueOnce({ open_until: nowSecs() + 900 });
      const passInput = /** @type {HTMLInputElement} */ (document.getElementById('ntl-open-pass'));
      passInput.value = 'correct horse battery';
      submit(win.querySelector('[data-ntl-open-form="nb-lk"]'));
      await vi.waitFor(() => expect(createdUrls.length).toBe(3));

      const uploadedId = 'ffeeddccbbaa998877665544';
      const uploadedUrl = `/api/notes/locked/nb-lk/images/${uploadedId}`;
      apiPost.mockResolvedValueOnce({
        asset: {
          id: uploadedId,
          url: uploadedUrl,
          markdown: `![new](${uploadedUrl})`,
          locked: true,
        },
      });
      const imgInput = /** @type {HTMLInputElement} */ (document.getElementById('nt-image-input'));
      const pngFile = new File([new Uint8Array([137, 80, 78, 71])], 'new.png', { type: 'image/png' });
      Object.defineProperty(imgInput, 'files', { value: [pngFile], configurable: true });
      imgInput.dispatchEvent(new Event('change', { bubbles: true }));
      await vi.waitFor(() =>
        expect(apiPost).toHaveBeenCalledWith('/api/notes/locked/nb-lk/notes/ln-1/images', expect.any(FormData))
      );

      // Manual relock via Lock now revokes all locked blob URLs immediately
      unlocked = false;
      apiPost.mockResolvedValueOnce({ status: 'ok' });
      click(win.querySelector('[data-nt-act="ntl-lock-now"]'));
      await vi.waitFor(() => expect(revokedUrls).toContain('blob:locked-3'));
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
      globalThis.fetch = origFetch;
    }
  });
});
