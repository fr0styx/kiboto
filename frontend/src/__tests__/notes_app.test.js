/**
 * Unit + accessibility tests for the Wave 2 native Notes app.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const showToast = vi.fn();
const showDangerConfirm = vi.fn((_title, _msg, onConfirm) => onConfirm?.());
const signedUrl = vi.fn((u) => `${u}?kv=sig`);
const applyWindowSnap = vi.fn((win) => {
  win.dataset.snapped = 'maximize';
});
const restoreWindowSnap = vi.fn((win) => {
  delete win.dataset.snapped;
});
const bringToFront = vi.fn();
const makeDraggable = vi.fn();
let _mockUser = { user_id: 'u-alice', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete },
}));
vi.mock('../signed-url.js', () => ({
  SHORT_URL_SECS: 600,
  signedUrl,
}));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap,
  bringToFront,
  makeDraggable,
  restoreWindowSnap,
}));
vi.mock('../route-access.js', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    currentUser: () => _mockUser,
  };
});

function sampleOverview(overrides = {}) {
  return {
    notebooks: [
      {
        id: 'nb-p1',
        scope: 'personal',
        name: 'General',
        note_count: 1,
        can_edit: true,
        mirror_enabled: false,
        mirror_path: '',
      },
      {
        id: 'nb-p2',
        scope: 'personal',
        name: 'Recipes',
        note_count: 0,
        can_edit: true,
        mirror_enabled: true,
        mirror_path: '/mnt/user/Documents/Notes',
      },
      {
        id: 'nb-h1',
        scope: 'household',
        name: 'Household',
        note_count: 1,
        can_edit: true,
        mirror_enabled: false,
        mirror_path: '',
      },
    ],
    notes: [
      {
        id: 'n-1',
        notebook_id: 'nb-p1',
        notebook_name: 'General',
        scope: 'personal',
        title: 'Packing List',
        body: '# Trip\n- [ ] Tent\n- [x] Map\n[Safe](https://example.org) [Bad](javascript:alert(1))\n<script>alert(1)</script>',
        excerpt: 'Trip Tent Map',
        tags: ['travel'],
        pinned: true,
        etag: '"e1"',
        checklist_done: 1,
        checklist_total: 2,
        can_edit: true,
        updated_at: 1765000000,
      },
      {
        id: 'n-2',
        notebook_id: 'nb-h1',
        notebook_name: 'Household',
        scope: 'household',
        title: 'WiFi Info',
        body: 'Guest network details',
        excerpt: 'Guest network details',
        tags: ['home'],
        pinned: false,
        etag: '"e2"',
        checklist_done: 0,
        checklist_total: 0,
        can_edit: true,
        updated_at: 1764900000,
      },
    ],
    tags: [
      { name: 'travel', count: 1 },
      { name: 'home', count: 1 },
    ],
    counts: { all: 2, pinned: 1, deleted: 1 },
    me: { kind: 'adult', admin: false, can_edit_household: true },
    ...overrides,
  };
}

describe('notes-app', () => {
  let openNotesApp;
  let closeNotesApp;
  let WIN_ID;
  let dockMock;

  beforeEach(async () => {
    document.body.innerHTML = '';
    _mockUser = { user_id: 'u-alice', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    showToast.mockReset();
    showDangerConfirm.mockClear();
    signedUrl.mockClear();
    applyWindowSnap.mockClear();
    restoreWindowSnap.mockClear();
    dockMock = {
      windows: {},
      register: vi.fn((id) => {
        dockMock.windows[id] = {};
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn((id) => {
        delete dockMock.windows[id];
      }),
    };
    /** @type {any} */ (window).DockManager = dockMock;
    vi.spyOn(window, 'open').mockImplementation(() => null);
    const mod = await import('../components/notes-app/notes-app.js');
    openNotesApp = mod.openNotesApp;
    closeNotesApp = mod.closeNotesApp;
    WIN_ID = mod.WIN_ID;
  });

  afterEach(() => {
    closeNotesApp?.();
    delete (/** @type {any} */ (window).DockManager);
    vi.restoreAllMocks();
  });

  it('renders 3-pane UI, sanitizes Markdown, toggles checklists, signs .md exports, and passes axe-core', async () => {
    const ov = sampleOverview();
    apiGet.mockResolvedValue(ov);
    apiPost.mockImplementation((url) => {
      if (url === '/api/notes/n-1/checklist') {
        const updated = {
          ...ov.notes[0],
          body: ov.notes[0].body.replace('- [ ] Tent', '- [x] Tent'),
          checklist_done: 2,
        };
        ov.notes[0] = updated;
        return Promise.resolve({ note: updated });
      }
      return Promise.resolve({});
    });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    expect(win).toBeTruthy();
    expect(dockMock.register).toHaveBeenCalledWith('notes', win, '#i-notes', 'Notes', false);
    expect(dockMock.windows.notes.onClose).toBe(closeNotesApp);

    // XSS & link sanitization in preview
    const preview = document.getElementById('nt-preview-pane');
    expect(preview.querySelector('script')).toBeNull();
    const links = [...preview.querySelectorAll('a')];
    expect(links.length).toBe(1);
    expect(links[0].getAttribute('href')).toBe('https://example.org');

    // Interactive checklist toggle calls backend and updates textarea
    const box = /** @type {HTMLInputElement} */ (preview.querySelector('[data-nt-check-line="1"]'));
    expect(box.checked).toBe(false);
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/notes/n-1/checklist', { line_index: 1, checked: true })
    );

    // Export .md uses signedUrl
    win.querySelector('[data-nt-act="export-md"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(signedUrl).toHaveBeenCalledWith('/api/notes/n-1/export.md', 600);
    expect(window.open).toHaveBeenCalledWith('/api/notes/n-1/export.md?kv=sig', '_blank', 'noopener');

    // Window maximize toggle and minimize
    const maxBtn = win.querySelector('[data-ntw="max"]');
    maxBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(applyWindowSnap).toHaveBeenCalledWith(win, 'maximize', 'notes');
    maxBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(restoreWindowSnap).toHaveBeenCalledWith(win, 'notes');

    // Axe accessibility audit: 0 violations
    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('supports revision history restore, notebook mirror config, and 30-day Recently Deleted', async () => {
    const ov = sampleOverview();
    const revisions = [
      { id: 42, note_id: 'n-1', title: 'Old Packing', body: '- [ ] Boots', excerpt: 'Boots', saved_at: 1764800000 },
    ];
    let deletedItems = [{ id: 'n-del', title: 'Trashed Idea', notebook_name: 'General', deleted_at: 1764990000 }];

    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/n-1/revisions') return Promise.resolve({ revisions });
      if (url === '/api/notes/deleted') return Promise.resolve({ items: deletedItems });
      return Promise.resolve(ov);
    });
    apiPost.mockImplementation((url) => {
      if (url === '/api/notes/n-1/revisions/42/restore') {
        return Promise.resolve({ note: { ...ov.notes[0], title: 'Old Packing', body: '- [ ] Boots' } });
      }
      if (url === '/api/notes/deleted/n-del/restore') {
        deletedItems = [];
        return Promise.resolve({ note: { id: 'n-del', title: 'Trashed Idea' } });
      }
      if (url === '/api/notes/notebooks/nb-p1/mirror/sync') return Promise.resolve({ synced: 1 });
      return Promise.resolve({});
    });
    apiPut.mockImplementation((url) => {
      if (url === '/api/notes/notebooks/nb-p1/mirror') {
        ov.notebooks[0].mirror_enabled = true;
        ov.notebooks[0].mirror_path = '/mnt/user/Documents/Notes';
        return Promise.resolve({ notebook: { ...ov.notebooks[0], synced: 1 } });
      }
      return Promise.resolve({ note: ov.notes[0] });
    });
    apiDelete.mockImplementation(() => {
      deletedItems = [];
      return Promise.resolve({ status: 'ok', removed: 1 });
    });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);

    // Open history drawer & restore revision 42
    win.querySelector('[data-nt-act="toggle-history"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-restore-rev="42"]')).toBeTruthy());
    win.querySelector('[data-nt-restore-rev="42"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Revision restored', 'success'));

    // Open notebook .md mirror drawer, enable & save, then sync
    win.querySelector('[data-nt-act="open-note-mirror"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const chk = /** @type {HTMLInputElement} */ (document.getElementById('nt-mirror-enabled'));
    const pathInput = /** @type {HTMLInputElement} */ (document.getElementById('nt-mirror-path'));
    chk.checked = true;
    chk.dispatchEvent(new Event('change', { bubbles: true }));
    pathInput.value = '/mnt/user/Documents/Notes';
    pathInput.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('[data-nt-act="save-mirror"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/notes/notebooks/nb-p1/mirror', {
        enabled: true,
        folder_path: '/mnt/user/Documents/Notes',
      })
    );
    await vi.waitFor(() => {
      const syncBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-nt-act="sync-mirror"]'));
      expect(syncBtn && !syncBtn.disabled).toBe(true);
    });
    win.querySelector('[data-nt-act="sync-mirror"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/notes/notebooks/nb-p1/mirror/sync', {}));

    // Switch to Recently Deleted, purge with showDangerConfirm
    win.querySelector('[data-nt-nav="deleted"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-purge-del="n-del"]')).toBeTruthy());
    win.querySelector('[data-nt-purge-del="n-del"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(showDangerConfirm).toHaveBeenCalled();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/notes/deleted/n-del'));
  });

  it('blocks guests from opening and locks read-only Household notes for kids', async () => {
    _mockUser = { user_id: 'u-guest', role_id: 'guest', scopes: ['shares:read'] };
    await openNotesApp();
    expect(document.getElementById(WIN_ID)).toBeNull();

    _mockUser = { user_id: 'u-kid', role_id: 'kid', scopes: ['shares:read', 'shares:user_write'] };
    const kidOv = sampleOverview({
      notebooks: [
        {
          id: 'nb-h1',
          scope: 'household',
          name: 'Household',
          note_count: 1,
          can_edit: false,
          mirror_enabled: false,
          mirror_path: '',
        },
      ],
      notes: [
        {
          id: 'n-h1',
          notebook_id: 'nb-h1',
          notebook_name: 'Household',
          scope: 'household',
          title: 'House Rules',
          body: '- [ ] Tidy room',
          excerpt: 'Tidy room',
          tags: [],
          pinned: false,
          etag: '"eh1"',
          checklist_done: 0,
          checklist_total: 1,
          can_edit: false,
          updated_at: 1765000000,
        },
      ],
      me: { kind: 'kid', admin: false, can_edit_household: false },
    });
    apiGet.mockResolvedValue(kidOv);

    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    expect(win).toBeTruthy();
    expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-nt-new-nb="household"]')).disabled).toBe(true);
    expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-nt-act="delete-note"]')).disabled).toBe(true);
    expect(/** @type {HTMLInputElement} */ (win.querySelector('[data-nt-check-line="0"]')).disabled).toBe(true);
  });

  it('blocks null user, re-registers pinned dock on reopen without unconditional restoreWindowSnap, and preserves inline code/links', async () => {
    _mockUser = null;
    await openNotesApp();
    expect(document.getElementById(WIN_ID)).toBeNull();

    _mockUser = { user_id: 'u-alice', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };
    const ov = sampleOverview();
    ov.notes[0].body =
      'Code `a*b*c~~d~~` and [link](https://example.org/x*y*z~~w~~)\n   ```\n- [ ] Not a checkbox\n   ```\n- [ ] Real box';
    apiGet.mockResolvedValue(ov);

    // Simulate a pinned dock entry that remains registered across close + reopen
    dockMock.windows.notes = { el: null, pinned: true };
    await openNotesApp();
    const win1 = document.getElementById(WIN_ID);
    expect(dockMock.register).toHaveBeenCalledWith('notes', win1, '#i-notes', 'Notes', false);
    expect(restoreWindowSnap).not.toHaveBeenCalled();

    // Preview keeps inline code & URL asterisks/tildes intact and ignores indented fenced checkboxes
    const preview = document.getElementById('nt-preview-pane');
    expect(preview.querySelector('code')?.textContent).toBe('a*b*c~~d~~');
    expect(preview.querySelector('a')?.getAttribute('href')).toBe('https://example.org/x*y*z~~w~~');
    const boxes = preview.querySelectorAll('[data-nt-check-line]');
    expect(boxes.length).toBe(1);
    expect(boxes[0].getAttribute('data-nt-check-line')).toBe('4');

    // Close (pinned entry kept) and reopen -> register called again with the new DOM element
    dockMock.unregister.mockImplementationOnce(() => {
      // pinned dock keeps entry alive
    });
    closeNotesApp();
    await openNotesApp();
    const win2 = document.getElementById(WIN_ID);
    expect(win2).not.toBe(win1);
    expect(dockMock.register).toHaveBeenLastCalledWith('notes', win2, '#i-notes', 'Notes', false);
  });

  it('preserves focus & concurrent edits during autosave, checklist toggle in-flight, search debounce, and uses okText/allowHtml', async () => {
    vi.useFakeTimers();
    try {
      const ov = sampleOverview();
      apiGet.mockResolvedValue(ov);
      /** @type {Array<(v: any) => void>} */
      const putResolvers = [];
      apiPut.mockImplementation(
        (_url, body) =>
          new Promise((resolve) => {
            putResolvers.push(() => {
              ov.notes[0] = { ...ov.notes[0], title: body.title, body: body.body, etag: `"e-${putResolvers.length}"` };
              resolve({ note: ov.notes[0] });
            });
          })
      );

      await openNotesApp();
      const win = document.getElementById(WIN_ID);

      // Search input keeps exact DOM node & focus across debounced search
      const searchEl = /** @type {HTMLInputElement} */ (document.getElementById('nt-search-input'));
      searchEl.focus();
      searchEl.value = 'Pack';
      searchEl.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(260);
      expect(document.getElementById('nt-search-input')).toBe(searchEl);
      expect(document.activeElement).toBe(searchEl);

      // Focus textarea, type -> triggers autosave; type MORE + click checklist while PUT #1 is in flight
      const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
      ta.focus();
      ta.value = '# Trip\n- [ ] Tent\n- [x] Map\nFirst edit';
      ta.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(700);
      expect(apiPut).toHaveBeenCalledTimes(1);

      // While PUT #1 is still pending, user clicks checklist checkbox!
      const chk = /** @type {HTMLInputElement} */ (win.querySelector('[data-nt-check-line="1"]'));
      chk.checked = true;
      chk.dispatchEvent(new Event('change', { bubbles: true }));

      // Resolve PUT #1 -> must keep focus on textarea AND automatically flush PUT #2 with checked item!
      putResolvers[0](null);
      await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(2));
      expect(apiPut.mock.calls[1][1].body).toContain('- [x] Tent');
      expect(document.getElementById('nt-body-input')).toBe(ta);
      expect(document.activeElement).toBe(ta);
      putResolvers[1](null);

      // Notebook delete confirm uses okText & allowHtml: false
      win
        .querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-p1"]')
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(win.querySelector('[data-nt-act="delete-nb"]')).toBeTruthy());
      apiDelete.mockResolvedValue({ status: 'ok', trashed_notes: 1 });
      win.querySelector('[data-nt-act="delete-nb"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(showDangerConfirm).toHaveBeenCalledWith(
        expect.any(String),
        expect.any(String),
        expect.any(Function),
        null,
        { okText: 'Delete', allowHtml: false }
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('supports revamped studio filters, sort, segmented modes, formatting strip, side sheets, and passes axe-core', async () => {
    const ov = sampleOverview();
    const revisions = [
      { id: 7, note_id: 'n-1', title: 'Draft', body: 'Older text', excerpt: 'Older text', saved_at: 1764700000 },
    ];
    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/n-1/revisions') return Promise.resolve({ revisions });
      return Promise.resolve(ov);
    });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    expect(win).toBeTruthy();

    // Sidebar primary CTA, privacy subtitles, and zero-wake reassurance
    const sidebar = document.getElementById('nt-sidebar');
    expect(sidebar.querySelector('#nt-new-note-btn')).toBeTruthy();
    expect(sidebar.textContent).toContain('Only you');
    expect(sidebar.textContent).toContain('Everyone at home');
    expect(sidebar.textContent).toContain('never wakes sleeping disks');

    // Middle rail filters (All / Pinned / Checklists) & sort toggle
    expect(win.querySelectorAll('[data-nt-select]').length).toBe(2);
    win.querySelector('[data-nt-filter="checklists"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelectorAll('[data-nt-select]').length).toBe(1);
    expect(win.querySelector('.nt-check-pill')?.textContent).toContain('1/2 done');
    win.querySelector('[data-nt-filter="all"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelectorAll('[data-nt-select]').length).toBe(2);

    win.querySelector('[data-nt-act="toggle-sort"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const titles = [...win.querySelectorAll('.nt-card-title')].map((el) => el.textContent);
    expect(titles).toEqual(['Packing List', 'WiFi Info']);

    // Segmented Write | Preview | Split switcher
    win.querySelector('[data-nt-view="edit"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('nt-body-input')).toBeTruthy();
    expect(document.getElementById('nt-preview-pane')).toBeNull();
    expect(win.querySelector('[data-nt-view="edit"]').getAttribute('aria-pressed')).toBe('true');

    // Formatting strip mutates textarea in place without destroying DOM node
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
    ta.focus();
    ta.selectionStart = ta.selectionEnd = ta.value.length;
    win.querySelector('[data-nt-fmt="bold"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('nt-body-input')).toBe(ta);
    expect(ta.value).toContain('**Bold**');
    win.querySelector('[data-nt-act="add-check"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(ta.value).toContain('- [ ] ');

    // Preview mode renders without editor textarea
    win.querySelector('[data-nt-view="preview"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('nt-body-input')).toBeNull();
    expect(document.getElementById('nt-preview-pane')).toBeTruthy();

    // History side sheet passes axe-core
    win.querySelector('[data-nt-act="toggle-history"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-restore-rev="7"]')).toBeTruthy());
    expect((await axe.run(win)).violations).toEqual([]);

    // Mirror side sheet passes axe-core
    win.querySelector('[data-nt-act="open-note-mirror"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(document.getElementById('nt-mirror-enabled')).toBeTruthy());
    expect((await axe.run(win)).violations).toEqual([]);
  });

  it('supports 3-step phone navigation (Notebooks -> Notes list -> Note editor with Back) and passes axe-core', async () => {
    document.body.classList.add('phone-shell');
    try {
      const ov = sampleOverview();
      apiGet.mockResolvedValue(ov);
      await openNotesApp();
      const win = document.getElementById(WIN_ID);
      const shell = document.getElementById('nt-shell');
      expect(shell?.dataset.ntStep).toBe('nav');

      // Step 1 -> Step 2 (tap notebook)
      win
        .querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-p1"]')
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(shell?.dataset.ntStep).toBe('list'));

      // Step 2 -> Step 3 (tap note)
      win.querySelector('[data-nt-select="n-1"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(shell?.dataset.ntStep).toBe('detail');

      // Axe audit on phone editor step
      expect((await axe.run(win)).violations).toEqual([]);

      // Back: detail -> list -> nav
      win
        .querySelector('#nt-detail-pane [data-nt-step-to="list"]')
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(shell?.dataset.ntStep).toBe('list');
      win
        .querySelector('#nt-list-pane [data-nt-step-to="nav"]')
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(shell?.dataset.ntStep).toBe('nav');
    } finally {
      document.body.classList.remove('phone-shell');
    }
  });

  it('focuses title after creating a note, keeps textarea focus when History refreshes during autosave, and cleans up draggable on close', async () => {
    vi.useFakeTimers();
    try {
      const ov = sampleOverview();
      let revCalls = 0;
      apiGet.mockImplementation((url) => {
        if (url === '/api/notes/n-1/revisions') {
          revCalls += 1;
          return Promise.resolve({
            revisions: [
              {
                id: 100 + revCalls,
                note_id: 'n-1',
                title: 'Packing List',
                body: `Rev ${revCalls}`,
                excerpt: `Rev ${revCalls}`,
                saved_at: 1765000000 + revCalls,
              },
            ],
          });
        }
        return Promise.resolve(ov);
      });
      apiPut.mockImplementation((_url, body) => {
        ov.notes[0] = { ...ov.notes[0], title: body.title, body: body.body, etag: '"e-hist"' };
        return Promise.resolve({ note: ov.notes[0] });
      });
      apiPost.mockImplementation((url) => {
        if (url === '/api/notes') {
          const created = {
            id: 'n-new',
            notebook_id: 'nb-p1',
            notebook_name: 'General',
            scope: 'personal',
            title: '',
            body: '',
            excerpt: '',
            tags: [],
            pinned: false,
            etag: '"e-new"',
            checklist_done: 0,
            checklist_total: 0,
            can_edit: true,
            updated_at: 1765000500,
          };
          ov.notes = [created, ...ov.notes];
          return Promise.resolve({ note: created });
        }
        return Promise.resolve({});
      });

      await openNotesApp();
      const win = document.getElementById(WIN_ID);
      const cleanupSpy = vi.fn();
      /** @type {any} */ (win)._cleanupDraggable = cleanupSpy;

      // Open History side sheet, then focus textarea and trigger autosave -> drawer updates without stealing focus
      win.querySelector('[data-nt-act="toggle-history"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(win.querySelector('[data-nt-restore-rev="101"]')).toBeTruthy());

      const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
      ta.focus();
      ta.value = `${ta.value}
More lines`;
      ta.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(700);
      await vi.waitFor(() => expect(win.querySelector('[data-nt-restore-rev="102"]')).toBeTruthy());
      expect(document.getElementById('nt-body-input')).toBe(ta);
      expect(document.activeElement).toBe(ta);

      // Creating a new note focuses #nt-title-input AFTER the final renderAll()
      win.querySelector('#nt-new-note-btn').dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/notes', expect.any(Object)));
      await vi.waitFor(() => expect(document.activeElement).toBe(document.getElementById('nt-title-input')));

      // Closing cleans up makeDraggable ResizeObserver before removing window
      closeNotesApp();
      expect(cleanupSpy).toHaveBeenCalledTimes(1);
      expect(document.getElementById(WIN_ID)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
